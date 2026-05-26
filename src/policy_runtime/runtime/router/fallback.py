from policy_runtime.runtime.intent.service import classify_intent
from policy_runtime.runtime.router.schema import MasterRouterResult


def fallback_route_query(query: str, *, reason_short: str = "fallback rule classifier") -> MasterRouterResult:
    decision = classify_intent(query)
    boundary_candidate = (
        decision.decision_type
        if decision.decision_type in {"sensitive_refusal", "abstain"}
        else "allow"
    )
    return MasterRouterResult.model_validate(
        {
            "decision_type": decision.decision_type,
            "resolved_domain": decision.resolved_domain,
            "answer_mode": decision.answer_mode or "none",
            "boundary_candidate": boundary_candidate,
            "data_surface": decision.data_surface,
            "focus_terms": [],
            "country_scope": [decision.country] if decision.country else [],
            "time_scope": decision.time_scope or "none",
            "reason_short": reason_short,
            "confidence": 0.0,
        }
    )
