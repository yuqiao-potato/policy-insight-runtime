from __future__ import annotations

from policy_runtime.domains.crawling.contracts import RelevanceDecision

_HARD_REJECT_RELEVANCE_LABELS = {
    "homepage",
    "list_page",
    "static_reference_page",
    "blocked_terms",
    "missing_country_terms",
    "missing_required_terms",
    "missing_published_at",
    "non_daily_insight",
}
_NON_ARTICLE_SOURCE_CLASSES = {"signal_only", "reference_inventory"}


def should_materialize_runtime_article(
    *,
    source_semantic_class: str,
    relevance: RelevanceDecision,
    published_at_present: bool,
) -> bool:
    semantic_class = str(source_semantic_class or "").strip().lower()
    if semantic_class in _NON_ARTICLE_SOURCE_CLASSES:
        return False
    if not published_at_present:
        return False
    if not relevance.is_relevant:
        return False
    if str(relevance.relevance_label or "").strip() in _HARD_REJECT_RELEVANCE_LABELS:
        return False
    return True
