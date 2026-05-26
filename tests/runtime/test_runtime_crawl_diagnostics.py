from __future__ import annotations

from policy_runtime.domains.crawling.diagnostics import build_relevance_diagnostics


def test_build_relevance_diagnostics_exposes_reason_codes_and_time_semantics() -> None:
    diagnostics = build_relevance_diagnostics(
        reason_codes=["matched_required_terms", "published_article"],
        matched_required_terms=["policy"],
        matched_blocked_terms=[],
        published_at_present=True,
    )

    assert diagnostics.reason_codes == ["matched_required_terms", "published_article"]
    assert diagnostics.matched_required_terms == ["policy"]
    assert diagnostics.matched_blocked_terms == []
    assert diagnostics.time_semantics == "published_at_present"


def test_build_relevance_diagnostics_marks_missing_publish_time() -> None:
    diagnostics = build_relevance_diagnostics(
        reason_codes=["list_page"],
        matched_required_terms=[],
        matched_blocked_terms=[],
        published_at_present=False,
    )

    assert diagnostics.reason_codes == ["list_page"]
    assert diagnostics.time_semantics == "missing"
