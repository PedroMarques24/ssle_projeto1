import asyncio
import logging
import os
import re
from collections import defaultdict, deque
from contextlib import suppress
from time import monotonic, perf_counter

import httpx
from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import JSONResponse, Response

from .metrics import (
    REQUESTS,
    REQUEST_LATENCY,
    RATE_LIMITED_REQUESTS,
    SECURITY_EVENTS,
    SERVICE_HEALTH,
)

logger = logging.getLogger(__name__)

SHELLSHOCK_PATTERN = re.compile(r"\(\)\s*\{")


class PerSourceRateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.requests: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, source_ip: str) -> bool:
        now = monotonic()
        timestamps = self.requests[source_ip]
        cutoff = now - self.window_seconds
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        if len(timestamps) >= self.limit:
            return False
        timestamps.append(now)
        return True


def install_observability(app: FastAPI, service_name: str) -> None:
    SERVICE_HEALTH.labels(service=service_name).set(1)
    limit = max(1, int(os.environ.get("SSLE_RATE_LIMIT_REQUESTS", "20")))
    window_seconds = max(0.1, float(os.environ.get("SSLE_RATE_LIMIT_WINDOW_SECONDS", "10")))
    limiter = PerSourceRateLimiter(limit, window_seconds)

    @app.middleware("http")
    async def record_request(request: Request, call_next):
        started = perf_counter()
        source_ip = request.client.host if request.client else "unknown"

        # Check for Shellshock exploit patterns in incoming HTTP headers
        shellshock_header = None
        for header_name, header_val in request.headers.items():
            if SHELLSHOCK_PATTERN.search(header_val):
                shellshock_header = header_name
                break

        if shellshock_header:
            SECURITY_EVENTS.labels(
                service=service_name,
                threat="shellshock",
                source_ip=source_ip,
            ).inc()
            logger.warning(
                "SSLE_SECURITY_ALERT Shellshock attack detected source_ip=%s path=%s header=%s",
                source_ip,
                request.url.path,
                shellshock_header,
            )
            response = JSONResponse(
                status_code=403,
                content={"detail": "Forbidden: malicious payload detected"},
            )
        elif not limiter.allow(source_ip):
            RATE_LIMITED_REQUESTS.labels(service=service_name, source_ip=source_ip).inc()
            logger.warning(
                "SSLE_RATE_LIMIT source_ip=%s path=%s limit=%d/%ss",
                source_ip,
                request.url.path,
                limit,
                window_seconds,
            )
            response = JSONResponse(
                status_code=429,
                content={
                    "detail": "Too many requests",
                    "retry_after_seconds": window_seconds,
                },
                headers={"Retry-After": str(max(1, int(window_seconds)))},
            )
        else:
            response = await call_next(request)
        route = request.scope.get("route")
        route_name = getattr(route, "path", request.url.path)
        REQUESTS.labels(
            service=service_name,
            method=request.method,
            route=route_name,
            status=response.status_code,
        ).inc()
        REQUEST_LATENCY.labels(
            service=service_name,
            method=request.method,
            route=route_name,
        ).observe(perf_counter() - started)
        return response

    @app.get("/healthz", tags=["health"])
    async def healthz():
        return {"status": "ok", "service": service_name}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def install_service_registration(app: FastAPI, service_name: str, service_url: str,
                                 registry_url: str, ttl_seconds: int) -> None:
    if not registry_url or not service_url:
        logger.warning(
            "Service registration disabled for %s: SERVICE_URL and REGISTRY_URL are required",
            service_name,
        )
        return

    heartbeat_task: asyncio.Task[None] | None = None
    registered = False

    async def register(client: httpx.AsyncClient) -> None:
        response = await client.post(
            f"{registry_url.rstrip('/')}/register",
            json={
                "name": service_name,
                "url": service_url,
                "location": os.environ.get("LOCATION", "local"),
            },
        )
        response.raise_for_status()

    async def unregister(client: httpx.AsyncClient) -> None:
        response = await client.delete(
            f"{registry_url.rstrip('/')}/unregister/{service_name}"
        )
        response.raise_for_status()

    async def maintain_registration() -> None:
        nonlocal registered
        interval = max(1, ttl_seconds // 2)
        async with httpx.AsyncClient(timeout=5) as client:
            while True:
                try:
                    if registered:
                        await client.post(
                            f"{registry_url.rstrip('/')}/heartbeat/{service_name}"
                        )
                    else:
                        await register(client)
                        registered = True
                    await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    raise
                except httpx.HTTPError:
                    registered = False
                    logger.exception(
                        "Could not register or heartbeat service %s with registry",
                        service_name,
                    )
                    await asyncio.sleep(interval)

    @app.on_event("startup")
    async def start_registration() -> None:
        nonlocal heartbeat_task
        heartbeat_task = asyncio.create_task(maintain_registration())

    @app.on_event("shutdown")
    async def stop_registration() -> None:
        nonlocal registered
        if heartbeat_task is None:
            return
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await unregister(client)
        except httpx.HTTPError:
            logger.exception("Could not unregister service %s from registry", service_name)
        finally:
            registered = False
