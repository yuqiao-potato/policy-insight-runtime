from __future__ import annotations

from policy_runtime.domains.crawling.contracts import RelevanceDiagnostics


def build_relevance_diagnostics(
    *,
    reason_codes: list[str],
    matched_required_terms: list[str],
    matched_blocked_terms: list[str],
    published_at_present: bool,
) -> RelevanceDiagnostics:
    return RelevanceDiagnostics(
        reason_codes=list(reason_codes),
        matched_required_terms=list(matched_required_terms),
        matched_blocked_terms=list(matched_blocked_terms),
        time_semantics="published_at_present" if published_at_present else "missing",
    )
