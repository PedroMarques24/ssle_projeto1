import asyncio
from datetime import datetime, timedelta, timezone
from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, HttpUrl

from .config import settings_from_env
from .observability import install_observability

settings = settings_from_env("registry")
app = FastAPI(title="SSLE Service Registry")
install_observability(app, settings.service_name)

_lock = Lock()
_services: dict[str, dict[str, object]] = {}
_cleanup_task: asyncio.Task[None] | None = None


class ServiceRegistration(BaseModel):
    name: str
    url: HttpUrl
    location: str = "local"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@app.post("/register", status_code=201)
def register(registration: ServiceRegistration):
    with _lock:
        _services[registration.name] = {
            "name": registration.name,
            "url": str(registration.url).rstrip("/"),
            "location": registration.location,
            "last_seen": _now(),
        }
    return {"message": "registered", "name": registration.name}


@app.post("/heartbeat/{name}")
def heartbeat(name: str):
    with _lock:
        service = _services.get(name)
        if service is None:
            raise HTTPException(status_code=404, detail="service not found")
        service["last_seen"] = _now()
    return {"message": "updated", "name": name}


@app.delete("/unregister/{name}", status_code=204)
def unregister(name: str):
    with _lock:
        _services.pop(name, None)


@app.get("/services")
def services():
    with _lock:
        return [_public_service(service) for service in _services.values()]


@app.get("/services/{name}")
def service(name: str):
    with _lock:
        registered = _services.get(name)
        if registered is None:
            raise HTTPException(status_code=404, detail="service not found")
        return _public_service(registered)


def _public_service(service: dict[str, object]) -> dict[str, object]:
    result = dict(service)
    result["last_seen"] = result["last_seen"].isoformat()
    return result


def purge_stale_services() -> list[str]:
    cutoff = _now() - timedelta(seconds=settings.registry_ttl_seconds)
    removed: list[str] = []
    with _lock:
        for name, service in list(_services.items()):
            if service["last_seen"] < cutoff:
                del _services[name]
                removed.append(name)
    return removed


async def maintain_ttl() -> None:
    interval = max(1, settings.registry_ttl_seconds // 2)
    while True:
        await asyncio.sleep(interval)
        purge_stale_services()


@app.on_event("startup")
async def start_ttl_cleanup() -> None:
    global _cleanup_task
    _cleanup_task = asyncio.create_task(maintain_ttl())


@app.on_event("shutdown")
async def stop_ttl_cleanup() -> None:
    if _cleanup_task is None:
        return
    _cleanup_task.cancel()
    try:
        await _cleanup_task
    except asyncio.CancelledError:
        pass
