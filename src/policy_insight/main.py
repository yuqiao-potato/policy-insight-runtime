from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from policy_insight import __version__
from policy_insight.api.router import api_router
from policy_insight.core.config import get_settings
from policy_insight.core.logging import configure_logging, get_logger
from policy_insight.core.metrics import record_http_request

settings = get_settings()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    logger.info("application.starting", env=settings.app_env)
    yield
    logger.info("application.stopping")


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    openapi_url="/openapi.json" if settings.docs_enabled else None,
    lifespan=lifespan,
)


@app.middleware("http")
async def capture_http_metrics(request: Request, call_next):
    started_at = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        record_http_request(
            method=request.method,
            path=route_path,
            status_code=status_code,
            duration_seconds=time.perf_counter() - started_at,
        )


app.include_router(api_router)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "env": settings.app_env,
        "docs": "/docs" if settings.docs_enabled else "disabled",
    }
