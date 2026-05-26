from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from policy_insight.domain.enums import EntityType, LLMCallType, ModelTier
from policy_insight.models.ops import LLMCallLog

PROMPT_VERSION_BY_CALL_TYPE = {
    LLMCallType.RAG_QA: "v1",
    LLMCallType.TIER1_ANALYSIS: "v1",
    LLMCallType.TIER2_ANALYSIS: "v1",
}
MODEL_TIER_BY_CALL_TYPE = {
    LLMCallType.RAG_QA: ModelTier.POWER,
    LLMCallType.TIER1_ANALYSIS: ModelTier.POWER,
    LLMCallType.TIER2_ANALYSIS: ModelTier.POWER,
}


def _coerce_non_negative_int(value: object) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        result = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, result)


def _model_name(entry: dict[str, Any]) -> str:
    provider = str(entry.get("provider") or "").strip()
    model = str(entry.get("model") or "").strip() or "unknown"
    if provider:
        return f"{provider}/{model}"
    return model


def persist_llm_call_logs(
    session: Session,
    *,
    entity_type: EntityType,
    entity_id: UUID,
    call_type: LLMCallType,
    metadata: dict[str, Any] | None,
) -> list[LLMCallLog]:
    payload = dict(metadata or {})
    prompt_version = PROMPT_VERSION_BY_CALL_TYPE.get(call_type, "v1")
    model_tier = MODEL_TIER_BY_CALL_TYPE.get(call_type, ModelTier.POWER)
    rows: list[LLMCallLog] = []

    for entry in payload.get("attempts", []):
        if not isinstance(entry, dict):
            continue
        success = str(entry.get("outcome") or "").strip().lower() == "success"
        error_message = None if success else str(entry.get("error") or entry.get("outcome") or "")
        rows.append(
            LLMCallLog(
                trace_id=None,
                call_type=call_type,
                model_name=_model_name(entry),
                model_tier=model_tier,
                entity_type=entity_type,
                entity_id=entity_id,
                prompt_version=prompt_version,
                input_tokens=_coerce_non_negative_int(entry.get("input_tokens")),
                output_tokens=_coerce_non_negative_int(entry.get("output_tokens")),
                latency_ms=_coerce_non_negative_int(entry.get("latency_ms")),
                success=success,
                error_message=error_message or None,
            )
        )

    for entry in payload.get("skipped", []):
        if not isinstance(entry, dict):
            continue
        rows.append(
            LLMCallLog(
                trace_id=None,
                call_type=call_type,
                model_name=_model_name(entry),
                model_tier=model_tier,
                entity_type=entity_type,
                entity_id=entity_id,
                prompt_version=prompt_version,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0,
                success=False,
                error_message=str(entry.get("reason") or "skipped"),
            )
        )

    for row in rows:
        session.add(row)
    if rows:
        session.flush()
    return rows


__all__ = ["persist_llm_call_logs"]
