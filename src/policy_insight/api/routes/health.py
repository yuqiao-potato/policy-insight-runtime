from __future__ import annotations

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Response, status

from policy_insight.api.deps import SessionDep
from policy_insight.core.build_info import get_build_info
from policy_insight.core.logging import get_logger
from policy_insight.core.metrics import (
    CONTENT_TYPE_LATEST,
    record_metrics_refresh_failure,
    refresh_operational_metrics,
    render_metrics,
)
from policy_insight.schemas.health import HealthResponse, VersionResponse

router = APIRouter()
logger = get_logger(__name__)


@router.get("/health/live", response_model=HealthResponse)
def live() -> HealthResponse:
    return HealthResponse(status="ok", checks={"application": True})


@router.get("/health/ready", response_model=HealthResponse)
def ready(session: SessionDep) -> HealthResponse:
    try:
        session.execute(sa.text("SELECT 1"))
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database readiness check failed",
        ) from exc
    return HealthResponse(status="ok", checks={"database": True})


@router.get("/version", response_model=VersionResponse)
def version() -> VersionResponse:
    return VersionResponse(**get_build_info().to_dict())


@router.get("/metrics", include_in_schema=False)
def metrics(session: SessionDep) -> Response:
    try:
        refresh_operational_metrics(session)
    except Exception as exc:  # pragma: no cover
        record_metrics_refresh_failure()
        logger.warning("metrics.refresh_failed", error=str(exc))
    return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)
