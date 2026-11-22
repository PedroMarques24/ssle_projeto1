import logging
from time import monotonic

import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import settings_from_env
from .metrics import INGESTED_READINGS, SECURITY_EVENTS, SENSOR_REPUTATION_SCORE
from .observability import install_observability, install_service_registration

logger = logging.getLogger(__name__)

settings = settings_from_env("ingestion")
app = FastAPI(title="SSLE Ingestion Service")
install_observability(app, settings.service_name)
install_service_registration(
    app,
    settings.service_name,
    settings.service_url,
    settings.registry_url,
    settings.registry_ttl_seconds,
)


class TemperatureReading(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    temperature: float = Field(ge=-100, le=200)
    timestamp: str | None = None


# Heuristic scoring threshold (Guide 6 / SpamAssassin style)
REQUIRED_FRAUD_SCORE = 5.0

# Sensor state tracking: device_id -> {"last_temp": float, "last_time": float, "reputation": float}
_device_history: dict[str, dict] = {}


def evaluate_telemetry(device_id: str, temperature: float, now: float) -> tuple[float, list[str]]:
    """
    Evaluates telemetry using composite heuristic scoring inspired by SpamAssassin (Guide 6).
    Returns (score, matched_rules).
    """
    score = 0.0
    matched_rules: list[str] = []

    # Rule 1: Trusted vs Untrusted device identifier prefix
    if device_id.startswith("sensor-"):
        # ALL_TRUSTED: matches approved sensor naming convention
        score -= 1.0
        matched_rules.append("ALL_TRUSTED (-1.0)")
    else:
        score += 3.0
        matched_rules.append("UNTRUSTED_DEVICE (+3.0)")

    # Rule 2: Out of realistic operational temperature bounds [-20C, 60C]
    if temperature < -20.0 or temperature > 60.0:
        score += 3.0
        matched_rules.append(f"TEMP_OUT_OF_BOUNDS (+3.0, val={temperature})")

    # Rule 3 & 4: Anomaly against history (gradient jump & burst cadence)
    history = _device_history.get(device_id)
    if history:
        time_delta = now - history["last_time"]
        temp_delta = abs(temperature - history["last_temp"])

        # Physical impossibility: temperature changing >= 15°C within a short time window
        if temp_delta >= 15.0:
            score += 2.5
            matched_rules.append(f"ABNORMAL_GRADIENT (+2.5, delta={temp_delta:.1f}C)")

        # Rapid succession / burst spam (faster than 0.5 seconds)
        if time_delta < 0.5:
            score += 1.5
            matched_rules.append(f"CADENCE_BURST (+1.5, dt={time_delta:.2f}s)")

    return round(score, 1), matched_rules


@app.post("/ingest", status_code=201)
async def ingest(reading: TemperatureReading, request: Request):
    now = monotonic()
    source_ip = request.client.host if request.client else "unknown"

    score, matched_rules = evaluate_telemetry(reading.device_id, reading.temperature, now)

    # Calculate reputation (0 - 100)
    current_rep = _device_history.get(reading.device_id, {}).get("reputation", 100.0)
    if score >= REQUIRED_FRAUD_SCORE:
        new_rep = max(0.0, current_rep - (score * 10))
    else:
        new_rep = min(100.0, current_rep + 2.0)

    SENSOR_REPUTATION_SCORE.labels(device_id=reading.device_id).set(new_rep)

    if score >= REQUIRED_FRAUD_SCORE:
        SECURITY_EVENTS.labels(
            service=settings.service_name,
            threat="telemetry_fraud",
            source_ip=source_ip,
        ).inc()
        logger.warning(
            "SSLE_SECURITY_ALERT Telemetry fraud detected device_id=%s score=%.1f rules=%s source_ip=%s temperature=%.2f",
            reading.device_id,
            score,
            ";".join(matched_rules),
            source_ip,
            reading.temperature,
        )
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Unprocessable Entity: telemetry rejected by reputation scoring",
                "device_id": reading.device_id,
                "score": score,
                "required_score": REQUIRED_FRAUD_SCORE,
                "rules": matched_rules,
                "reputation": new_rep,
            },
            headers={
                "X-Spam-Flag": "YES",
                "X-Fraud-Score": f"{score:.1f}",
                "X-Fraud-Required-Score": f"{REQUIRED_FRAUD_SCORE:.1f}",
            },
        )

    if not settings.storage_url:
        raise HTTPException(status_code=503, detail="storage service is not configured")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.post(
                f"{settings.storage_url.rstrip('/')}/readings",
                json=reading.model_dump(exclude_none=True),
            )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="storage service unavailable") from error

    # Valid reading accepted: record in history
    _device_history[reading.device_id] = {
        "last_temp": reading.temperature,
        "last_time": now,
        "reputation": new_rep,
    }

    INGESTED_READINGS.labels(service=settings.service_name).inc()
    return JSONResponse(
        status_code=201,
        content={"stored": True, "reading": response.json(), "reputation": new_rep},
        headers={
            "X-Spam-Flag": "NO",
            "X-Fraud-Score": f"{score:.1f}",
        },
    )
