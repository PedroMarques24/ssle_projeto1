import httpx
from fastapi import FastAPI, HTTPException

from .config import settings_from_env
from .observability import install_observability, install_service_registration

settings = settings_from_env("analytics")
app = FastAPI(title="SSLE Analytics Service")
install_observability(app, settings.service_name)
install_service_registration(
    app,
    settings.service_name,
    settings.service_url,
    settings.registry_url,
    settings.registry_ttl_seconds,
)


@app.get("/average")
async def average():
    if not settings.storage_url:
        raise HTTPException(status_code=503, detail="storage service is not configured")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(f"{settings.storage_url.rstrip('/')}/average")
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="storage service unavailable") from error
    return response.json()
