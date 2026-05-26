from __future__ import annotations

from typing import Callable

from sqlalchemy import text

from policy_runtime.app.workers.runtime_celery import create_runtime_celery_app
from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.infrastructure.db.session import SessionLocal


def summarize_public_runtime_status(
    *,
    session_factory: Callable[[], object] = SessionLocal,
    settings: RuntimeSettings | None = None,
) -> dict[str, bool]:
    resolved_settings = settings or RuntimeSettings.from_env()
    database_ready = _database_ready(session_factory)
    lark_configured = bool(
        resolved_settings.lark_verification_token.strip()
        and (
            resolved_settings.lark_bot_open_id.strip()
            or resolved_settings.lark_bot_user_id.strip()
        )
        and resolved_settings.lark_app_id.strip()
        and resolved_settings.lark_app_secret.strip()
    )
    router_llm_configured = bool(
        resolved_settings.llm_provider.strip()
        and resolved_settings.llm_model.strip()
        and (
            resolved_settings.llm_api_key.strip()
            or (
                resolved_settings.llm_fallback_enabled
                and resolved_settings.llm_fallback_api_key.strip()
                and resolved_settings.llm_fallback_model.strip()
            )
        )
    )
    scheduler_observable = _scheduler_observable(resolved_settings)
    runtime_ok = database_ready
    return {
        "runtime_ok": runtime_ok,
        "database_ready": database_ready,
        "lark_configured": lark_configured,
        "router_llm_configured": router_llm_configured,
        "scheduler_observable": scheduler_observable,
    }


def _database_ready(session_factory: Callable[[], object]) -> bool:
    try:
        with session_factory() as session:
            session.execute(text("SELECT 1"))
    except Exception:
        return False
    return True


def _scheduler_observable(settings: RuntimeSettings) -> bool:
    try:
        app = create_runtime_celery_app(settings)
    except Exception:
        return False
    beat_schedule = getattr(app.conf, "beat_schedule", {}) or {}
    return bool(beat_schedule)
