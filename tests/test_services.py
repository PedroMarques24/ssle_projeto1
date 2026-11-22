from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.registry import app as registry_app
from app.registry import purge_stale_services
from app.registry import _services
from app.observability import PerSourceRateLimiter


def test_registry_registers_and_discovers_service():
    client = TestClient(registry_app)
    response = client.post(
        "/register",
        json={"name": "storage", "url": "http://storage:5002", "location": "lab-a"},
    )

    assert response.status_code == 201
    discovered = client.get("/services/storage")
    assert discovered.status_code == 200
    assert discovered.json()["url"] == "http://storage:5002"
    assert discovered.json()["location"] == "lab-a"


def test_registry_returns_not_found_for_unknown_service():
    client = TestClient(registry_app)
    response = client.get("/services/unknown-service")

    assert response.status_code == 404


def test_registry_removes_stale_services():
    _services["expired"] = {
        "name": "expired",
        "url": "http://expired:5000",
        "location": "lab-a",
        "last_seen": datetime.now(timezone.utc) - timedelta(hours=1),
    }

    removed = purge_stale_services()

    assert "expired" in removed
    assert "expired" not in _services


def test_per_source_rate_limiter_blocks_excess_requests():
    limiter = PerSourceRateLimiter(limit=2, window_seconds=10)

    assert limiter.allow("10.0.0.20") is True
    assert limiter.allow("10.0.0.20") is True
    assert limiter.allow("10.0.0.20") is False
    assert limiter.allow("10.0.0.21") is True


def test_analytics_http_middleware_returns_429():
    from app.analytics import app

    client = TestClient(app)
    statuses = [client.get("/healthz").status_code for _ in range(25)]

    assert statuses.count(200) == 20
    assert statuses.count(429) == 5


def test_analytics_blocks_shellshock_in_user_agent_header():
    from app.analytics import app

    client = TestClient(app)
    response = client.get(
        "/healthz",
        headers={"User-Agent": "() { :; }; /bin/cat /etc/passwd"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden: malicious payload detected"}


def test_analytics_blocks_shellshock_in_arbitrary_header():
    from app.analytics import app

    client = TestClient(app)
    response = client.get(
        "/healthz",
        headers={"X-Custom-Header": "() { echo vulnerable; };"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden: malicious payload detected"}


def test_evaluate_telemetry_reputation_scoring():
    from app.ingestion import evaluate_telemetry, REQUIRED_FRAUD_SCORE

    # Normal trusted sensor reading
    score, rules = evaluate_telemetry("sensor-001", 22.5, now=100.0)
    assert score == -1.0
    assert "ALL_TRUSTED (-1.0)" in rules
    assert score < REQUIRED_FRAUD_SCORE

    # Untrusted device + temperature out of bounds
    score, rules = evaluate_telemetry("attacker-node", 95.0, now=101.0)
    assert score >= REQUIRED_FRAUD_SCORE
    assert any("UNTRUSTED_DEVICE" in r for r in rules)
    assert any("TEMP_OUT_OF_BOUNDS" in r for r in rules)


def test_ingestion_rejects_fraudulent_telemetry_with_422():
    from app.ingestion import app as ingestion_app

    client = TestClient(ingestion_app)
    response = client.post(
        "/ingest",
        json={"device_id": "malicious-bot-123", "temperature": 150.0},
    )

    assert response.status_code == 422
    assert response.headers["X-Spam-Flag"] == "YES"
    assert float(response.headers["X-Fraud-Score"]) >= 5.0
    data = response.json()
    assert "telemetry rejected by reputation scoring" in data["detail"]
    assert data["score"] >= 5.0

