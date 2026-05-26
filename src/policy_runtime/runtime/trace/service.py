def _presentation_mode_for(decision_type: str | None, resolved_domain: str | None, answer_mode: str | None) -> str:
    normalized_decision_type = str(decision_type or "").strip().lower()
    normalized_resolved_domain = str(resolved_domain or "").strip().lower()
    normalized_answer_mode = str(answer_mode or "").strip().lower()

    if normalized_decision_type == "evidence_answer" and normalized_answer_mode in {
        "briefing",
        "factual",
        "knowledge",
    }:
        return normalized_answer_mode
    if normalized_decision_type == "inventory_qa" or normalized_resolved_domain == "inventory":
        return "inventory"
    if normalized_decision_type == "ops_status_qa" or normalized_resolved_domain == "ops_status":
        return "ops"
    if normalized_decision_type == "capability_intro" or normalized_resolved_domain in {
        "capability",
        "capability_intro",
    }:
        return "capability"
    return "default"


def build_trace(
    decision,
    *,
    inherited_context: bool,
    boundary_final: str | None = None,
    router_source: str = "llm",
    router_version: str = "master-router-v1",
) -> dict:
    effective_router_source = getattr(decision, "_router_source", router_source)
    effective_router_version = getattr(decision, "_router_version", router_version)
    final_boundary = boundary_final or "allow"
    final_decision_type = decision.decision_type
    final_resolved_domain = decision.resolved_domain
    final_answer_mode = decision.answer_mode
    if final_boundary == "sensitive_refusal":
        final_decision_type = "sensitive_refusal"
        final_resolved_domain = "sensitive_refusal"
        final_answer_mode = "none"
    elif final_boundary == "abstain":
        final_decision_type = "abstain"
        final_answer_mode = "none"
    presentation_mode = _presentation_mode_for(
        final_decision_type,
        final_resolved_domain,
        final_answer_mode,
    )
    country_scope = list(getattr(decision, "country_scope", None) or [])
    if not country_scope:
        normalized_country = str(getattr(decision, "country", "") or "").strip()
        if normalized_country:
            country_scope = [normalized_country]
    time_scope = str(getattr(decision, "time_scope", "none") or "none")
    policy_subtype = getattr(decision, "policy_subtype", None)
    return {
        "router_source": effective_router_source,
        "router_version": effective_router_version,
        "decision_type": final_decision_type,
        "resolved_domain": final_resolved_domain,
        "answer_mode": final_answer_mode,
        "presentation_mode": presentation_mode,
        "boundary_candidate": getattr(decision, "boundary_candidate", "allow"),
        "boundary_final": final_boundary,
        "data_surface": decision.data_surface,
        "context_used": inherited_context,
        "router_confidence": getattr(decision, "confidence", 0.0),
        "user_goal": getattr(decision, "user_goal", "unsupported_or_unclear"),
        "sensitivity": getattr(decision, "sensitivity", "public_safe"),
        "needs_clarification": bool(getattr(decision, "needs_clarification", False)),
        "country_scope": country_scope,
        "time_scope": time_scope,
        "policy_subtype": policy_subtype,
        "policy_subtype_source": "llm" if policy_subtype else "none",
        "memory_identity": None,
    }
