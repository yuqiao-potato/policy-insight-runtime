from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from policy_insight.core.config import get_settings
from policy_insight.ops.run_runtime_probe import get_runtime_probe_status


@dataclass(slots=True)
class LarkIngressRuntimeStatus:
    configured_mode: str
    detected_mode: str
    http_callback_configured: bool
    http_callback_confirmed: bool
    lark_long_expected: bool
    lark_long_running: bool
    lark_long_probe_reason: str | None
    message_ingress_ready: bool
    card_action_ingress_ready: bool
    runtime_ok: bool
    release_blockers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _configured_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _http_callback_configured() -> bool:
    settings = get_settings()
    return bool(
        _configured_string(getattr(settings, "lark_verification_token", None))
        and _configured_string(getattr(settings, "lark_encrypt_key", None))
    )


def _http_callback_confirmed() -> bool:
    return False


def _lark_long_probe_status() -> dict[str, Any]:
    try:
        payload = dict(get_runtime_probe_status("lark-long") or {})
    except Exception:
        payload = {}
    return {
        "ok": bool(payload.get("ok")),
        "reason": payload.get("reason"),
        "runtime_running": bool(payload.get("runtime_running")),
    }


def _detected_mode(
    *,
    callback_confirmed: bool,
    lark_long_running: bool,
    lark_long_probe_reason: str | None,
    callback_configured: bool,
) -> str:
    if lark_long_probe_reason == "release_fingerprint_mismatch":
        return "stale_long_connection"
    if callback_confirmed and lark_long_running:
        return "hybrid"
    if callback_confirmed:
        return "http_callback"
    if lark_long_running:
        return "long_connection"
    if callback_configured:
        return "degraded"
    return "none"


def get_lark_ingress_runtime_status() -> dict[str, Any]:
    settings = get_settings()
    configured_mode = (
        str(getattr(settings, "lark_ingress_mode", "auto") or "auto").strip() or "auto"
    )
    callback_configured = _http_callback_configured()
    callback_confirmed = _http_callback_confirmed()
    lark_long_probe = _lark_long_probe_status()
    lark_long_running = bool(lark_long_probe.get("ok"))
    lark_long_probe_reason = (
        str(lark_long_probe.get("reason") or "").strip() or None
    )
    lark_long_expected = configured_mode in {"auto", "long_connection", "hybrid"}
    detected_mode = _detected_mode(
        callback_confirmed=callback_confirmed,
        lark_long_running=lark_long_running,
        lark_long_probe_reason=lark_long_probe_reason,
        callback_configured=callback_configured,
    )
    message_ingress_ready = callback_confirmed or lark_long_running
    card_action_ingress_ready = callback_confirmed or lark_long_running

    release_blockers: list[str] = []
    if not message_ingress_ready:
        release_blockers.append("message_ingress_unavailable")
    if not card_action_ingress_ready:
        release_blockers.append("card_action_ingress_unavailable")
    if lark_long_probe_reason == "release_fingerprint_mismatch":
        release_blockers.append("lark_long_release_stale")

    credentials_ready = bool(
        _configured_string(getattr(settings, "lark_app_id", None))
        and _configured_string(getattr(settings, "lark_app_secret", None))
    )
    runtime_ok = credentials_ready and message_ingress_ready and card_action_ingress_ready

    return LarkIngressRuntimeStatus(
        configured_mode=configured_mode,
        detected_mode=detected_mode,
        http_callback_configured=callback_configured,
        http_callback_confirmed=callback_confirmed,
        lark_long_expected=lark_long_expected,
        lark_long_running=lark_long_running,
        lark_long_probe_reason=lark_long_probe_reason,
        message_ingress_ready=message_ingress_ready,
        card_action_ingress_ready=card_action_ingress_ready,
        runtime_ok=runtime_ok,
        release_blockers=release_blockers,
    ).to_dict()


__all__ = ["LarkIngressRuntimeStatus", "get_lark_ingress_runtime_status"]
