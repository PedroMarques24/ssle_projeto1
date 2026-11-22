import sqlite3
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .config import settings_from_env
from .observability import install_observability, install_service_registration
from .metrics import TEMPERATURE_AVERAGE_CELSIUS

settings = settings_from_env("storage")
app = FastAPI(title="SSLE Storage Service")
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
    timestamp: datetime | None = None


def _connect() -> sqlite3.Connection:
    database_path = Path(settings.database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with closing(_connect()) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS temperatures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                temperature REAL NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )
        connection.commit()


init_db()


with closing(_connect()) as connection:
    initial_average = connection.execute(
        "SELECT AVG(temperature) AS average_temperature FROM temperatures"
    ).fetchone()["average_temperature"]
TEMPERATURE_AVERAGE_CELSIUS.labels(service=settings.service_name).set(initial_average or 0)


@app.post("/readings", status_code=201)
def store(reading: TemperatureReading):
    timestamp = reading.timestamp or datetime.now(timezone.utc)
    with closing(_connect()) as connection:
        cursor = connection.execute(
            "INSERT INTO temperatures (device_id, temperature, timestamp) VALUES (?, ?, ?)",
            (reading.device_id, reading.temperature, timestamp.isoformat()),
        )
        connection.commit()
        average = connection.execute(
            "SELECT AVG(temperature) AS average_temperature FROM temperatures"
        ).fetchone()["average_temperature"]
    TEMPERATURE_AVERAGE_CELSIUS.labels(service=settings.service_name).set(average or 0)
    return {"id": cursor.lastrowid, **reading.model_dump(), "timestamp": timestamp}


@app.get("/readings")
def readings(limit: int = 100):
    bounded_limit = min(max(limit, 1), 1000)
    with closing(_connect()) as connection:
        rows = connection.execute(
            "SELECT id, device_id, temperature, timestamp "
            "FROM temperatures ORDER BY id DESC LIMIT ?",
            (bounded_limit,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/average")
def average():
    with closing(_connect()) as connection:
        value = connection.execute(
            "SELECT AVG(temperature) AS average_temperature FROM temperatures"
        ).fetchone()["average_temperature"]
    TEMPERATURE_AVERAGE_CELSIUS.labels(service=settings.service_name).set(value or 0)
    return {"average_temperature": value}
