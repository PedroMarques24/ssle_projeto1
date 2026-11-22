import asyncio
import logging
import os
import random
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI

from .config import settings_from_env
from .metrics import SENSOR_READINGS_SENT
from .observability import install_observability, install_service_registration

logger = logging.getLogger(__name__)
settings = settings_from_env("sensor")
app = FastAPI(title="SSLE Temperature Sensor")
install_observability(app, settings.service_name)
install_service_registration(
    app,
    settings.service_name,
    settings.service_url,
    settings.registry_url,
    settings.registry_ttl_seconds,
)

sensor_task: asyncio.Task[None] | None = None
_sensor_state = {
    "device_id": os.environ.get("SENSOR_DEVICE_ID", "sensor-001"),
    "enabled": True,
    "last_temperature": None,
    "last_sent_at": None,
    "send_failures": 0,
}


@app.get("/sensor")
async def sensor_state():
    return dict(_sensor_state)


@app.post("/sensor/enable")
async def enable_sensor():
    _sensor_state["enabled"] = True
    return {"enabled": True}


@app.post("/sensor/disable")
async def disable_sensor():
    _sensor_state["enabled"] = False
    return {"enabled": False}


async def generate_readings() -> None:
    ingestion_url = os.environ.get("INGESTION_URL", "")
    interval = float(os.environ.get("SENSOR_INTERVAL_SECONDS", "5"))
    minimum = float(os.environ.get("SENSOR_MIN_TEMPERATURE", "20"))
    maximum = float(os.environ.get("SENSOR_MAX_TEMPERATURE", "30"))

    if not ingestion_url:
        logger.error("Sensor disabled: INGESTION_URL is not configured")
        _sensor_state["enabled"] = False
        return

    async with httpx.AsyncClient(timeout=5) as client:
        while True:
            if _sensor_state["enabled"]:
                temperature = round(random.uniform(minimum, maximum), 2)
                payload = {
                    "device_id": _sensor_state["device_id"],
                    "temperature": temperature,
                }
                try:
                    response = await client.post(
                        f"{ingestion_url.rstrip('/')}/ingest",
                        json=payload,
                    )
                    response.raise_for_status()
                    _sensor_state["last_temperature"] = temperature
                    _sensor_state["last_sent_at"] = datetime.now(timezone.utc).isoformat()
                    SENSOR_READINGS_SENT.labels(device_id=_sensor_state["device_id"]).inc()
                except httpx.HTTPError:
                    _sensor_state["send_failures"] += 1
                    logger.exception("Could not send temperature reading")
            await asyncio.sleep(interval)


@app.on_event("startup")
async def start_sensor() -> None:
    global sensor_task
    sensor_task = asyncio.create_task(generate_readings())


@app.on_event("shutdown")
async def stop_sensor() -> None:
    if sensor_task is None:
        return
    sensor_task.cancel()
    try:
        await sensor_task
    except asyncio.CancelledError:
        pass
