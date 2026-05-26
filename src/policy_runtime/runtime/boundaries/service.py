from policy_runtime.runtime.intent.service import SENSITIVE_PHRASES


def enforce_boundaries(query: str, decision) -> str:
    if any(term in query.casefold() for term in SENSITIVE_PHRASES):
        return "sensitive_refusal"
    if getattr(decision, "boundary_candidate", "allow") == "sensitive_refusal":
        return "sensitive_refusal"
    if getattr(decision, "boundary_candidate", "allow") == "abstain":
        return "abstain"
    if getattr(decision, "decision_type", "") == "sensitive_refusal":
        return "sensitive_refusal"
    if getattr(decision, "decision_type", "") == "abstain":
        return "abstain"
    return "allow"
