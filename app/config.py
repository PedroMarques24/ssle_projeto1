from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    service_name: str
    service_url: str
    registry_url: str = ""
    storage_url: str = ""
    database_path: str = "/data/temperatures.db"
    registry_ttl_seconds: int = 30


def settings_from_env(service_name: str) -> Settings:
    return Settings(
        service_name=os.environ.get("SERVICE_NAME", service_name),
        service_url=os.environ.get("SERVICE_URL", ""),
        registry_url=os.environ.get("REGISTRY_URL", ""),
        storage_url=os.environ.get("STORAGE_URL", ""),
        database_path=os.environ.get("DATABASE_PATH", "/data/temperatures.db"),
        registry_ttl_seconds=int(os.environ.get("REGISTRY_TTL_SECONDS", "30")),
    )
