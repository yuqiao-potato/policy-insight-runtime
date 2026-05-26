from collections.abc import Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from policy_runtime.infrastructure.build_info import get_build_info
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.session import SessionLocal
from policy_runtime.infrastructure.lark.long_connection import diagnostic_long_connection_status
from policy_runtime.infrastructure.logging import get_logger
from policy_runtime.infrastructure.metrics import render_metrics_text
from policy_runtime.domains.ops_status.service import summarize_public_runtime_status


router = APIRouter(tags=["health"])
logger = get_logger(__name__)


def get_session_factory() -> Callable[[], object]:
    return SessionLocal


def _readiness_payload(summary: dict[str, object]) -> dict[str, object]:
    settings = RuntimeSettings.from_env()
    long_connection = diagnostic_long_connection_status(settings)
    long_connection_configured = bool(long_connection.get("configured", False))
    return {
        "runtime_ok": bool(summary.get("runtime_ok", False)),
        "database_ready": bool(summary.get("database_ready", False)),
        "lark_configured": bool(summary.get("lark_configured", False)),
        "router_llm_configured": bool(summary.get("router_llm_configured", False)),
        "scheduler_observable": bool(summary.get("scheduler_observable", False)),
        "supported_ingress": ["lark-long"],
        "lark_long_enabled": long_connection_configured,
        "lark_long_configured": long_connection_configured,
        "bitable_configured": bool(settings.lark_bitable_app_token.strip()),
    }


def _readiness_check() -> tuple[bool, str | None, dict[str, object] | None]:
    session_factory = get_session_factory()
    try:
        with session_factory() as session:
            session.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - exercised through route contract
        logger.warning("health.readiness_failed", extra={"error": str(exc)})
        return False, "unavailable", None
    summary = summarize_public_runtime_status(
        session_factory=session_factory,
    )
    payload = _readiness_payload(summary)
    if not summary.get("runtime_ok", False):
        return False, "runtime_dependencies_unavailable", payload
    return True, None, payload


@router.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@router.get("/health/live")
def health_live() -> dict[str, bool]:
    return {"ok": True}


@router.get("/health/ready", response_model=None)
def health_ready():
    ok, detail, status = _readiness_check()
    if ok:
        return {"ok": True, "detail": None, "status": status}
    return JSONResponse(status_code=503, content={"ok": False, "detail": detail, "status": status})


@router.get("/version")
def version() -> dict[str, str]:
    return get_build_info()


@router.get("/metrics")
def metrics() -> PlainTextResponse:
    return PlainTextResponse(render_metrics_text(), media_type="text/plain; version=0.0.4")
