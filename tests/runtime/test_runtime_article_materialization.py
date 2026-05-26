from policy_runtime.domains.crawling.contracts import RelevanceDiagnostics, RelevanceDecision
from policy_runtime.domains.crawling.materialization import should_materialize_runtime_article


def _decision(*, is_relevant: bool, label: str) -> RelevanceDecision:
    return RelevanceDecision(
        is_relevant=is_relevant,
        relevance_label=label,
        diagnostics=RelevanceDiagnostics(
            reason_codes=[label],
            matched_required_terms=[],
            matched_blocked_terms=[],
            time_semantics="published_at_present",
        ),
    )


def test_should_materialize_runtime_article_rejects_signal_only_source() -> None:
    assert (
        should_materialize_runtime_article(
            source_semantic_class="signal_only",
            relevance=_decision(is_relevant=True, label="relevant"),
            published_at_present=True,
        )
        is False
    )


def test_should_materialize_runtime_article_rejects_reference_inventory_source() -> None:
    assert (
        should_materialize_runtime_article(
            source_semantic_class="reference_inventory",
            relevance=_decision(is_relevant=True, label="relevant"),
            published_at_present=True,
        )
        is False
    )


def test_should_materialize_runtime_article_rejects_missing_published_at() -> None:
    assert (
        should_materialize_runtime_article(
            source_semantic_class="event_news",
            relevance=_decision(is_relevant=False, label="missing_published_at"),
            published_at_present=False,
        )
        is False
    )


def test_should_materialize_runtime_article_accepts_real_event_news_article() -> None:
    assert (
        should_materialize_runtime_article(
            source_semantic_class="event_news",
            relevance=_decision(is_relevant=True, label="relevant"),
            published_at_present=True,
        )
        is True
    )
