from inspect import Parameter, signature

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.domains.policy_events.followup_semantics import interpret_event_followup
from policy_runtime.runtime.conversation.service import (
    get_conversation_focus,
    remember_conversation_focus,
    resolve_conversation_state,
)
from policy_runtime.runtime.boundaries.service import enforce_boundaries
from policy_runtime.runtime.executors.capability_intro import execute_capability_intro
from policy_runtime.runtime.executors.daily_briefing_dispatch import execute_daily_briefing_dispatch
from policy_runtime.runtime.executors.evidence_answer import execute_evidence_answer
from policy_runtime.runtime.executors.inventory import execute_inventory_answer
from policy_runtime.runtime.executors.ops_status import execute_ops_status_answer
from policy_runtime.runtime.presentation.qa_card import build_qa_card_payload
from policy_runtime.runtime.router.service import _is_daily_briefing_readonly_query, route_query
from policy_runtime.runtime.trace.service import build_trace


def run_query(
    query: str,
    *,
    thread_id: str | None = None,
    reply_to_id: str | None = None,
    chat_focus_id: str | None = None,
    channel_type: str = "api",
) -> RuntimeResult:
    normalized_thread_id = str(thread_id or "").strip() or None
    normalized_reply_to_id = str(reply_to_id or "").strip() or None
    normalized_chat_focus_id = str(chat_focus_id or "").strip() or None
    conversation_state = resolve_conversation_state(
        {
            "thread_id": normalized_thread_id,
            "reply_to_id": normalized_reply_to_id,
            "chat_focus_id": normalized_chat_focus_id,
            "channel_type": channel_type,
        }
    )
    second_candidate_exhausted = _is_second_candidate_followup_exhausted(
        query=query,
        thread_focus=conversation_state.get("thread_focus") or {},
    )
    decision = route_query(
        query=query,
        channel_type=channel_type,
        is_followup=conversation_state["is_followup"],
        thread_id=normalized_thread_id,
        thread_focus=conversation_state.get("thread_focus") or {},
    )
    inherited_context_used = False
    decision = _merge_followup_focus(query, decision, conversation_state.get("thread_focus") or {})
    inherited_context_used = _did_inherit_context(decision, conversation_state.get("thread_focus") or {})
    boundary = enforce_boundaries(query, decision)
    if boundary == "sensitive_refusal":
        return RuntimeResult(
            answer="当前不能回答敏感技术细节问题。",
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            ),
        )
    if boundary == "abstain":
        return RuntimeResult(
            answer="当前无法基于安全且明确的证据回答这个问题。",
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            ),
        )
    if decision.decision_type == "capability_intro":
        result = RuntimeResult(
            answer=execute_capability_intro(query),
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            ),
        )
        result = _decorate_feishu_answer_card(result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, result)
        return result
    if decision.decision_type == "inventory_qa":
        result = RuntimeResult(
            answer=execute_inventory_answer(
                query,
                country_scope=getattr(decision, "country_scope", None),
            ),
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            ),
        )
        result = _decorate_feishu_answer_card(result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, result)
        return result
    if decision.decision_type == "ops_status_qa":
        result = RuntimeResult(
            answer=execute_ops_status_answer(query),
            trace=build_trace(
                decision,
                inherited_context=inherited_context_used,
                boundary_final=boundary,
            ),
        )
        result = _decorate_feishu_answer_card(result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, result)
        return result
    if decision.decision_type == "daily_briefing_dispatch":
        if _is_daily_briefing_readonly_query(query):
            decision = _copy_decision(
                decision,
                decision_type="capability_intro",
                resolved_domain="capability_intro",
                answer_mode="none",
                data_surface="capability_catalog",
                focus_terms=getattr(decision, "focus_terms", None) or ["每日简报", "说明"],
                country_scope=[],
                time_scope="none",
                reason_short="daily briefing readonly blocked before dispatch",
            )
            result = RuntimeResult(
                answer=execute_capability_intro(query),
                trace=build_trace(
                    decision,
                    inherited_context=inherited_context_used,
                    boundary_final=boundary,
                ),
            )
            result = _decorate_feishu_answer_card(result, channel_type=channel_type)
            _remember_focus_from_result(normalized_thread_id, decision, result)
            return result
        result = execute_daily_briefing_dispatch()
        runtime_trace = build_trace(
            decision,
            inherited_context=inherited_context_used,
            boundary_final=boundary,
        )
        runtime_trace.update(result.trace or {})
        runtime_result = RuntimeResult(
            answer=result.answer,
            citations=result.citations,
            trace=runtime_trace,
            card_payload=result.card_payload,
        )
        runtime_result = _decorate_feishu_answer_card(runtime_result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, runtime_result)
        return runtime_result
    if decision.decision_type == "evidence_answer":
        result = _execute_evidence_answer_compat(
            query,
            answer_mode=decision.answer_mode or "briefing",
            focus_terms=getattr(decision, "focus_terms", None),
            country_scope=getattr(decision, "country_scope", None),
            time_scope=getattr(decision, "time_scope", None),
            focus_id=getattr(decision, "focus_id", None),
            policy_subtype=getattr(decision, "policy_subtype", None),
        )
        if second_candidate_exhausted:
            result = RuntimeResult(
                answer="当前可核验的候选事件里，暂时只有这一条值得关注，暂无明确的第二条。",
                citations=result.citations,
                trace=result.trace,
                card_payload=result.card_payload,
        )
        runtime_trace = build_trace(
            decision,
            inherited_context=inherited_context_used,
            boundary_final=boundary,
        )
        runtime_trace.update(dict(result.trace or {}))
        runtime_result = RuntimeResult(
            answer=result.answer,
            citations=result.citations,
            trace=runtime_trace,
            card_payload=result.card_payload,
        )
        runtime_result = _decorate_feishu_answer_card(runtime_result, channel_type=channel_type)
        _remember_focus_from_result(normalized_thread_id, decision, runtime_result)
        return runtime_result
    result = RuntimeResult(
        answer="PIPELINE_NOT_READY",
        trace=build_trace(
            decision,
            inherited_context=inherited_context_used,
            boundary_final=boundary,
        ),
    )
    _remember_focus_from_result(normalized_thread_id, decision, result)
    return result


def _execute_evidence_answer_compat(query: str, **kwargs):
    parameters = signature(execute_evidence_answer).parameters
    if any(parameter.kind == Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return execute_evidence_answer(query, **kwargs)
    supported_parameters = set(parameters)
    compatible_kwargs = {
        key: value
        for key, value in kwargs.items()
        if key in supported_parameters
    }
    return execute_evidence_answer(query, **compatible_kwargs)


def _copy_decision(decision, **updates):
    if hasattr(decision, "model_copy"):
        copied = decision.model_copy(update=updates)
    else:
        copied = _mutate_promoted_followup_decision(decision, updates)
    object.__setattr__(copied, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(copied, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return copied


def _decorate_feishu_answer_card(result: RuntimeResult, *, channel_type: str) -> RuntimeResult:
    normalized_channel_type = str(channel_type or "").strip().lower()
    if normalized_channel_type not in {"private", "group"}:
        if result.card_payload is None:
            return result
        return result.model_copy(update={"card_payload": None})
    if result.card_payload is not None:
        return result
    try:
        return result.model_copy(
            update={
                "card_payload": build_qa_card_payload(
                    result,
                    channel_type=normalized_channel_type,
                )
            }
        )
    except Exception:
        return result


def _merge_followup_focus(query: str, decision, thread_focus: dict):
    normalized = str(query or "").strip()
    explicit_country_scope = _extract_country_scope_from_query(normalized)
    explicit_country_focus_terms = _extract_country_focus_terms_from_query(normalized)
    same_country_as_thread_focus = bool(explicit_country_scope) and explicit_country_scope == (
        thread_focus.get("country_scope") or []
    )
    second_candidate_promoted = None
    if not explicit_country_scope or same_country_as_thread_focus:
        second_candidate_promoted = _promote_second_candidate_followup(
            query=normalized,
            decision=decision,
            thread_focus=thread_focus,
        )
    if second_candidate_promoted is not None:
        decision = second_candidate_promoted
    decision = _correct_followup_answer_mode(query=normalized, decision=decision, thread_focus=thread_focus)
    if _should_abstain_ambiguous_followup(query=normalized, decision=decision, thread_focus=thread_focus):
        decision = _coerce_to_abstain_followup(decision)

    abstain_promoted = _promote_followup_abstain(query=normalized, decision=decision, thread_focus=thread_focus)
    if abstain_promoted is not None:
        decision = abstain_promoted

    non_evidence_promoted = _promote_followup_non_evidence(
        query=normalized,
        decision=decision,
        thread_focus=thread_focus,
    )
    if non_evidence_promoted is not None:
        decision = non_evidence_promoted

    inventory_promoted = _merge_inventory_followup_focus(decision, thread_focus)
    if inventory_promoted is not None:
        decision = inventory_promoted

    if decision.decision_type != "evidence_answer":
        return decision

    explicit_answer_mode = _infer_explicit_answer_mode(normalized)
    if explicit_answer_mode is not None:
        mode_updates = {}
        if getattr(decision, "answer_mode", "none") != explicit_answer_mode:
            mode_updates["answer_mode"] = explicit_answer_mode
        if (
            not explicit_country_scope
            and not getattr(decision, "focus_id", None)
            and thread_focus.get("focus_id")
        ):
            mode_updates["focus_id"] = thread_focus.get("focus_id")
        if mode_updates:
            if hasattr(decision, "model_copy"):
                decision = decision.model_copy(update=mode_updates)
            else:
                for key, value in mode_updates.items():
                    setattr(decision, key, value)
            object.__setattr__(decision, "_router_source", getattr(decision, "_router_source", "llm"))
            object.__setattr__(decision, "_router_version", getattr(decision, "_router_version", "master-router-v1"))

    if explicit_country_scope:
        previous_country_scope = thread_focus.get("country_scope") or []
        country_changed = bool(previous_country_scope) and explicit_country_scope != previous_country_scope
        existing_focus_terms = [] if country_changed else list(getattr(decision, "focus_terms", None) or [])
        merged_answer_mode = getattr(decision, "answer_mode", "none")
        if explicit_answer_mode is not None:
            merged_answer_mode = explicit_answer_mode
        elif merged_answer_mode in {None, "", "none"}:
            merged_answer_mode = _infer_followup_answer_mode(normalized, thread_focus)
        explicit_time_scope = getattr(decision, "time_scope", None)
        if explicit_time_scope in {None, "", "none"}:
            explicit_time_scope = "recent"
        updates = {
            "answer_mode": merged_answer_mode,
            "country_scope": explicit_country_scope,
            "focus_terms": existing_focus_terms or explicit_country_focus_terms or explicit_country_scope,
            "time_scope": explicit_time_scope,
            "focus_id": None if country_changed else getattr(decision, "focus_id", None),
        }
        if hasattr(decision, "model_copy"):
            merged = decision.model_copy(update=updates)
        else:
            for key, value in updates.items():
                setattr(decision, key, value)
            merged = decision
        object.__setattr__(merged, "_router_source", getattr(decision, "_router_source", "llm"))
        object.__setattr__(merged, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
        return merged

    has_country_scope = bool(getattr(decision, "country_scope", None))
    has_focus_terms = bool(getattr(decision, "focus_terms", None))
    needs_answer_mode = getattr(decision, "answer_mode", "none") in {"", "none"}
    should_inherit = bool(thread_focus) and (needs_answer_mode or not has_country_scope or not has_focus_terms)
    if not should_inherit:
        return decision

    inherited_country_scope = (
        getattr(decision, "country_scope", None)
        or thread_focus.get("country_scope")
        or []
    )
    inherited_focus_terms = (
        getattr(decision, "focus_terms", None)
        or thread_focus.get("focus_terms")
        or []
    )
    inherited_time_scope = getattr(decision, "time_scope", None)
    if inherited_time_scope in {None, "", "none"}:
        inherited_time_scope = thread_focus.get("time_scope") or "recent"

    inherited_answer_mode = getattr(decision, "answer_mode", "none")
    if explicit_answer_mode is not None:
        inherited_answer_mode = explicit_answer_mode
    elif inherited_answer_mode in {None, "", "none"}:
        inherited_answer_mode = _infer_followup_answer_mode(normalized, thread_focus)

    updates = {
        "answer_mode": inherited_answer_mode,
        "country_scope": inherited_country_scope,
        "focus_terms": inherited_focus_terms,
        "time_scope": inherited_time_scope,
        "focus_id": thread_focus.get("focus_id"),
    }
    if hasattr(decision, "model_copy"):
        merged = decision.model_copy(update=updates)
    else:
        for key, value in updates.items():
            setattr(decision, key, value)
        merged = decision
    object.__setattr__(merged, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(merged, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return merged


def _correct_followup_answer_mode(*, query: str, decision, thread_focus: dict):
    if not thread_focus:
        return decision
    if getattr(decision, "resolved_domain", "") != "policy_event":
        return decision
    if getattr(decision, "decision_type", "") != "evidence_answer":
        return decision

    desired_answer_mode = None
    desired_reason = None

    if _is_classification_followup_query(query):
        desired_answer_mode = "factual"
        desired_reason = "followup event classification corrected from thread focus"
    elif _is_actor_followup_query(query):
        desired_answer_mode = "factual"
        desired_reason = "followup source actor corrected from thread focus"
    elif _is_factual_followup_query(query):
        desired_answer_mode = "factual"
        desired_reason = "followup factual corrected from thread focus"
    elif _is_impact_followup_query(query):
        desired_answer_mode = "knowledge"
        desired_reason = "followup operator impact corrected from thread focus"
    elif _is_market_entry_followup_query(query):
        desired_answer_mode = "knowledge"
        desired_reason = "followup market entry watch corrected from thread focus"
    elif _is_knowledge_followup_query(query):
        desired_answer_mode = "knowledge"
        desired_reason = "followup knowledge corrected from thread focus"

    if desired_answer_mode is None:
        return decision
    if getattr(decision, "answer_mode", None) == desired_answer_mode and getattr(decision, "focus_id", None):
        return decision

    updates = {
        "answer_mode": desired_answer_mode,
        "focus_terms": getattr(decision, "focus_terms", None) or thread_focus.get("focus_terms") or [],
        "country_scope": getattr(decision, "country_scope", None) or thread_focus.get("country_scope") or [],
        "time_scope": getattr(decision, "time_scope", None) if getattr(decision, "time_scope", None) not in {None, "", "none"} else (thread_focus.get("time_scope") or "recent"),
        "focus_id": getattr(decision, "focus_id", None) or thread_focus.get("focus_id"),
        "reason_short": desired_reason,
    }
    if hasattr(decision, "model_copy"):
        merged = decision.model_copy(update=updates)
    else:
        for key, value in updates.items():
            setattr(decision, key, value)
        merged = decision
    object.__setattr__(merged, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(merged, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return merged


def _merge_inventory_followup_focus(decision, thread_focus: dict):
    if decision.decision_type != "inventory_qa":
        return None
    if getattr(decision, "country_scope", None):
        return decision
    inherited_country_scope = thread_focus.get("country_scope") or []
    if not inherited_country_scope:
        return decision
    updates = {"country_scope": inherited_country_scope}
    if hasattr(decision, "model_copy"):
        merged = decision.model_copy(update=updates)
    else:
        for key, value in updates.items():
            setattr(decision, key, value)
        merged = decision
    object.__setattr__(merged, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(merged, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return merged


def _should_abstain_ambiguous_followup(*, query: str, decision, thread_focus: dict) -> bool:
    if decision.decision_type != "evidence_answer":
        return False
    if not thread_focus:
        return False
    normalized = str(query or "").strip()
    if not normalized:
        return False
    if _extract_country_scope_from_query(normalized):
        return False
    if not any(term in normalized for term in ("这条", "这个", "这个国家", "刚才那个", "再说")):
        return False
    if thread_focus.get("resolved_domain") != "policy_event":
        return True
    if not thread_focus.get("focus_id") and not thread_focus.get("country_scope"):
        return True
    if "这个国家" in normalized and not thread_focus.get("country_scope"):
        return True
    return False


def _coerce_to_abstain_followup(decision):
    updates = {
        "decision_type": "abstain",
        "resolved_domain": "policy_event",
        "answer_mode": "none",
        "boundary_candidate": "abstain",
        "data_surface": "none",
        "focus_terms": [],
        "country_scope": [],
        "time_scope": "none",
        "reason_short": "ambiguous followup without grounded referent",
    }
    if hasattr(decision, "model_copy"):
        coerced = decision.model_copy(update=updates)
    else:
        for key, value in updates.items():
            setattr(decision, key, value)
        coerced = decision
    object.__setattr__(coerced, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(coerced, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return coerced


def _promote_followup_abstain(*, query: str, decision, thread_focus: dict):
    if decision.decision_type != "abstain" or not thread_focus:
        return None

    explicit_country_scope = _extract_country_scope_from_query(query)
    if explicit_country_scope:
        explicit_country_focus_terms = _extract_country_focus_terms_from_query(query) or explicit_country_scope
        explicit_country_answer_mode = _infer_followup_answer_mode(query, thread_focus)
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": explicit_country_answer_mode,
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": explicit_country_focus_terms,
                "country_scope": explicit_country_scope,
                "time_scope": "recent",
                "reason_short": "followup country switch inferred from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": explicit_country_answer_mode,
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": explicit_country_focus_terms,
                "country_scope": explicit_country_scope,
                "time_scope": "recent",
                "reason_short": "followup country switch inferred from thread focus",
            },
        )

    if _is_knowledge_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup knowledge inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup knowledge inference from thread focus",
            },
        )

    if _is_factual_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup factual inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup factual inference from thread focus",
            },
        )

    if _is_actor_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup source actor inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup source actor inference from thread focus",
            },
        )

    if _is_classification_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup event classification inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "factual",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup event classification inference from thread focus",
            },
        )

    if _is_impact_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup operator impact inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup operator impact inference from thread focus",
            },
        )

    if _is_market_entry_followup_query(query):
        return decision.model_copy(
            update={
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup market entry watch inference from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": thread_focus.get("time_scope") or "recent",
                "focus_id": thread_focus.get("focus_id"),
                "reason_short": "followup market entry watch inference from thread focus",
            },
        )

    if _is_summary_followup_query(query):
        return _build_promoted_evidence_decision(
            decision,
            answer_mode=_infer_followup_answer_mode(query, thread_focus),
            focus_terms=thread_focus.get("focus_terms") or [],
            country_scope=thread_focus.get("country_scope") or [],
            time_scope=thread_focus.get("time_scope") or "recent",
            focus_id=thread_focus.get("focus_id"),
            reason_short="followup summary inference from thread focus",
        )

    if _is_inventory_detail_followup_query(query) and thread_focus.get("resolved_domain") == "inventory":
        return decision.model_copy(
            update={
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": "none",
                "reason_short": "inventory detail followup inferred from thread focus",
            }
        ) if hasattr(decision, "model_copy") else _mutate_promoted_followup_decision(
            decision,
            {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": thread_focus.get("country_scope") or [],
                "time_scope": "none",
                "reason_short": "inventory detail followup inferred from thread focus",
            },
        )

    return None


def _promote_followup_non_evidence(*, query: str, decision, thread_focus: dict):
    if decision.decision_type == "evidence_answer" or not thread_focus:
        if decision.decision_type == "evidence_answer" and _is_inventory_name_followup_query(query):
            inherited_country_scope = getattr(decision, "country_scope", None) or thread_focus.get("country_scope") or []
            updates = {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": thread_focus.get("focus_terms") or [],
                "country_scope": inherited_country_scope,
                "time_scope": "none",
                "reason_short": "followup institution inventory inference from thread focus",
            }
            if hasattr(decision, "model_copy"):
                return decision.model_copy(update=updates)
            return _mutate_promoted_followup_decision(decision, updates)
        return None

    resolved_domain = str(thread_focus.get("resolved_domain") or "").strip()
    explicit_answer_mode = _infer_explicit_answer_mode(query)

    if resolved_domain == "policy_event" and explicit_answer_mode is not None:
        return _build_promoted_evidence_decision(
            decision,
            answer_mode=explicit_answer_mode,
            focus_terms=thread_focus.get("focus_terms") or [],
            country_scope=thread_focus.get("country_scope") or [],
            time_scope=thread_focus.get("time_scope") or "recent",
            focus_id=thread_focus.get("focus_id"),
            reason_short="followup evidence inference from thread focus",
        )

    if (
        resolved_domain == "inventory"
        and _is_recent_news_followup_query(query)
        and (thread_focus.get("country_scope") or [])
    ):
        country_scope = thread_focus.get("country_scope") or []
        focus_terms = _country_focus_terms_from_scope(country_scope)
        return _build_promoted_evidence_decision(
            decision,
            answer_mode="briefing",
            focus_terms=focus_terms,
            country_scope=country_scope,
            time_scope="latest" if "最新" in query or "latest" in query.casefold() else "recent",
            focus_id=None,
            reason_short="inventory followup recent news inferred from thread focus",
        )

    return None


def _build_promoted_evidence_decision(
    decision,
    *,
    answer_mode: str,
    focus_terms: list[str],
    country_scope: list[str],
    time_scope: str,
    focus_id: str | None,
    reason_short: str,
):
    updates = {
        "decision_type": "evidence_answer",
        "resolved_domain": "policy_event",
        "answer_mode": answer_mode,
        "boundary_candidate": "allow",
        "data_surface": "policy_events",
        "focus_terms": focus_terms,
        "country_scope": country_scope,
        "time_scope": time_scope,
        "focus_id": focus_id,
        "reason_short": reason_short,
    }
    if hasattr(decision, "model_copy"):
        return decision.model_copy(update=updates)
    return _mutate_promoted_followup_decision(decision, updates)


def _mutate_promoted_followup_decision(decision, updates: dict):
    for key, value in updates.items():
        setattr(decision, key, value)
    return decision


def _extract_country_scope_from_query(query: str) -> list[str]:
    normalized = str(query or "").strip().casefold()
    hints = {
        "NG": ("尼日利亚", "nigeria"),
        "KE": ("肯尼亚", "kenya"),
        "TZ": ("坦桑尼亚", "tanzania"),
        "UG": ("乌干达", "uganda"),
    }
    resolved: list[str] = []
    for country_code, terms in hints.items():
        if any(term in normalized for term in terms):
            resolved.append(country_code)
    return resolved


def _extract_country_focus_terms_from_query(query: str) -> list[str]:
    normalized = str(query or "").strip().casefold()
    hints = {
        "尼日利亚": ("尼日利亚", "nigeria"),
        "肯尼亚": ("肯尼亚", "kenya"),
        "坦桑尼亚": ("坦桑尼亚", "tanzania"),
        "乌干达": ("乌干达", "uganda"),
    }
    resolved: list[str] = []
    for display_name, terms in hints.items():
        if any(term in normalized for term in terms):
            resolved.append(display_name)
    return resolved


def _did_inherit_context(decision, thread_focus: dict) -> bool:
    if not thread_focus:
        return False
    if decision.decision_type == "inventory_qa":
        return bool(getattr(decision, "country_scope", None))
    if decision.decision_type != "evidence_answer":
        return False
    if getattr(decision, "country_scope", None) == thread_focus.get("country_scope"):
        return True
    if getattr(decision, "focus_terms", None) == thread_focus.get("focus_terms"):
        return True
    return False


def _infer_followup_answer_mode(query: str, thread_focus: dict) -> str:
    explicit_answer_mode = _infer_explicit_answer_mode(query)
    if explicit_answer_mode is not None:
        return explicit_answer_mode
    previous_answer_mode = str(thread_focus.get("answer_mode") or "").strip()
    if previous_answer_mode in {"briefing", "factual", "knowledge"}:
        return previous_answer_mode
    return "briefing"


def _infer_explicit_answer_mode(query: str) -> str | None:
    if _is_classification_followup_query(query):
        return "factual"
    if _is_factual_followup_query(query):
        return "factual"
    if _is_actor_followup_query(query):
        return "factual"
    if _is_time_followup_query(query):
        return "factual"
    if _is_knowledge_followup_query(query):
        return "knowledge"
    return None


def _is_factual_followup_query(query: str) -> bool:
    return any(term in query for term in ("核心事实", "核心信息", "关键事实", "事实点", "factual answer", "factual"))


def _is_actor_followup_query(query: str) -> bool:
    return any(
        term in query
        for term in (
            "谁发的",
            "谁发布的",
            "谁发布出来的",
            "哪个机构发的",
            "哪家机构发的",
            "哪个机构发布的",
            "哪家机构发布的",
            "哪个机构发布出来的",
            "哪家机构发布出来的",
            "这条是哪个机构发布的",
            "发布方",
            "发布机构",
            "牵头机构",
        )
    )


def _is_time_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    time_markers = (
        "时间点",
        "什么时候",
        "何时",
        "哪天",
        "发布日期",
        "发布时间",
        "生效时间",
        "生效日期",
        "开始时间",
        "开始日期",
    )
    return any(marker in normalized for marker in time_markers)


def _is_classification_followup_query(query: str) -> bool:
    return interpret_event_followup(query).intent == "classify_event"


def _is_impact_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    impact_markers = (
        "最直接的影响",
        "对运营商最直接的影响",
        "对运营商有什么影响",
        "对业务有什么影响",
        "直接影响是什么",
        "影响最大的是",
    )
    return any(marker in normalized for marker in impact_markers)


def _is_market_entry_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return (
        any(marker in normalized for marker in ("进入当地市场", "进入这个市场", "进入该市场", "准备进入当地市场", "准备进入这个市场"))
        and any(marker in normalized for marker in ("关注什么", "看什么", "需要关注什么", "重点关注什么"))
    )


def _is_inventory_detail_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(
        marker in normalized
        for marker in (
            "详细列一下",
            "展开说说",
            "具体列一下",
            "具体有哪些",
            "哪几个",
            "哪7个",
            "哪些监管类机构",
            "哪7个监管类机构",
        )
    )


def _is_knowledge_followup_query(query: str) -> bool:
    return any(term in query for term in ("知识结论", "归纳", "趋势", "认知", "说明了什么", "knowledge"))


def _is_summary_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(
        term in normalized
        for term in (
            "总结一下",
            "先总结一下",
            "帮我总结",
            "帮我概括",
            "概括一下",
            "归纳一下",
        )
    )


def _is_inventory_name_followup_query(query: str) -> bool:
    return any(term in query for term in ("名称是什么", "机构名称", "监管名称", "全称", "叫什么")) and any(
        term in query for term in ("监管", "监管机构", "机构", "彩票", "博彩", "gaming", "lottery")
    )


def _is_recent_news_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(term in normalized for term in ("最近", "最新", "latest")) and any(
        term in normalized for term in ("新闻", "动态", "消息", "事件", "news")
    )


def _country_focus_terms_from_scope(country_scope: list[str]) -> list[str]:
    country_names = {
        "NG": "尼日利亚",
        "KE": "肯尼亚",
        "TZ": "坦桑尼亚",
        "UG": "乌干达",
    }
    resolved: list[str] = []
    for country in country_scope:
        normalized = str(country or "").strip().upper()
        if normalized and country_names.get(normalized):
            resolved.append(country_names[normalized])
    return resolved


def _is_second_candidate_followup_query(query: str) -> bool:
    normalized = str(query or "").strip()
    markers = (
        "第二个值得关注",
        "第二条值得关注",
        "第二个点",
        "第二条",
        "下一条",
        "下一个值得关注",
        "还有没有第二个",
        "别重复",
        "和第一条重复",
    )
    return any(marker in normalized for marker in markers)


def _is_second_candidate_followup_exhausted(*, query: str, thread_focus: dict) -> bool:
    if not _is_second_candidate_followup_query(query):
        return False
    candidate_event_ids = list(thread_focus.get("candidate_event_ids") or [])
    return len(candidate_event_ids) <= 1


def _promote_second_candidate_followup(*, query: str, decision, thread_focus: dict):
    if not thread_focus or not _is_second_candidate_followup_query(query):
        return None
    candidate_event_ids = list(thread_focus.get("candidate_event_ids") or [])
    if not candidate_event_ids:
        return None
    current_focus_id = str(thread_focus.get("focus_id") or "").strip()
    current_position = thread_focus.get("candidate_position")
    try:
        normalized_position = int(current_position)
    except (TypeError, ValueError):
        normalized_position = -1
    next_position = normalized_position + 1
    if next_position < 0 and current_focus_id:
        try:
            next_position = candidate_event_ids.index(current_focus_id) + 1
        except ValueError:
            next_position = 1
    if next_position < 0:
        next_position = 1
    next_focus_id = candidate_event_ids[next_position] if next_position < len(candidate_event_ids) else current_focus_id

    updates = {
        "decision_type": "evidence_answer",
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "boundary_candidate": "allow",
        "data_surface": "policy_events",
        "focus_terms": thread_focus.get("focus_terms") or [],
        "country_scope": thread_focus.get("country_scope") or [],
        "time_scope": thread_focus.get("time_scope") or "recent",
        "focus_id": next_focus_id,
        "reason_short": "followup second candidate inferred from thread focus",
    }
    if hasattr(decision, "model_copy"):
        promoted = decision.model_copy(update=updates)
    else:
        promoted = _mutate_promoted_followup_decision(decision, updates)
    object.__setattr__(promoted, "_router_source", getattr(decision, "_router_source", "llm"))
    object.__setattr__(promoted, "_router_version", getattr(decision, "_router_version", "master-router-v1"))
    return promoted


def _remember_focus_from_result(thread_id: str | None, decision, result: RuntimeResult) -> None:
    if not thread_id:
        return
    existing_focus = get_conversation_focus(thread_id)
    focus_id = ""
    focus_payload = {
        "resolved_domain": getattr(decision, "resolved_domain", ""),
        "answer_mode": getattr(decision, "answer_mode", ""),
        "country_scope": list(getattr(decision, "country_scope", None) or []),
        "focus_terms": list(getattr(decision, "focus_terms", None) or []),
        "time_scope": getattr(decision, "time_scope", "none"),
    }
    policy_subtype = getattr(decision, "policy_subtype", None)
    if policy_subtype:
        focus_payload["policy_subtype"] = policy_subtype
    citations = result.citations or []
    if citations:
        focus_id = str(citations[0].get("event_id") or "").strip()
        if focus_id:
            focus_payload["focus_id"] = focus_id
        candidate_event_ids = [
            str(citation.get("event_id") or "").strip()
            for citation in citations
            if str(citation.get("event_id") or "").strip()
        ]
        if candidate_event_ids:
            focus_payload["candidate_event_ids"] = candidate_event_ids
            if focus_id and focus_id in candidate_event_ids:
                focus_payload["candidate_position"] = candidate_event_ids.index(focus_id)
            else:
                focus_payload["candidate_position"] = 0
    existing_candidate_ids = [
        str(event_id).strip()
        for event_id in existing_focus.get("candidate_event_ids", [])
        if str(event_id).strip()
    ]
    current_candidate_ids = [
        str(event_id).strip()
        for event_id in focus_payload.get("candidate_event_ids", [])
        if str(event_id).strip()
    ]
    should_preserve_existing_chain = bool(existing_candidate_ids) and (
        not current_candidate_ids
        or (
            focus_id
            and focus_id in existing_candidate_ids
            and len(current_candidate_ids) < len(existing_candidate_ids)
        )
    )
    if should_preserve_existing_chain:
        focus_payload["candidate_event_ids"] = existing_candidate_ids
        if focus_id and focus_id in existing_candidate_ids:
            focus_payload["candidate_position"] = existing_candidate_ids.index(focus_id)
        elif existing_focus.get("candidate_position") is not None:
            focus_payload["candidate_position"] = existing_focus.get("candidate_position")
    remember_conversation_focus(thread_id, focus_payload)
