from __future__ import annotations

from policy_runtime.domains.crawling.diagnostics import build_relevance_diagnostics
from policy_runtime.domains.crawling.relevance import evaluate_crawl_relevance


def test_evaluate_crawl_relevance_marks_homepage_as_non_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/",
        title="Homepage",
        clean_text="Welcome to our site.",
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "homepage"
    assert decision.diagnostics.reason_codes == ["homepage"]
    assert decision.diagnostics.time_semantics == "missing"


def test_evaluate_crawl_relevance_marks_list_page_as_non_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/news",
        title="News",
        clean_text="Latest updates",
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "list_page"
    assert decision.diagnostics.reason_codes == ["list_page"]


def test_evaluate_crawl_relevance_marks_static_reference_page_as_non_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/guidelines-and-policies",
        title="Guidelines and Policies",
        clean_text="Licensing guideline for gaming operators and enabling laws.",
        required_terms=["gaming", "guideline"],
        published_at_present=True,
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "static_reference_page"
    assert decision.diagnostics.reason_codes == ["static_reference_page"]


def test_evaluate_crawl_relevance_marks_blocked_terms_as_non_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/press-release",
        title="Press Release",
        clean_text="This article announces an update.",
        required_terms=["policy"],
        blocked_terms=["press", "release"],
        published_at_present=True,
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "blocked_terms"
    assert decision.diagnostics.reason_codes == ["blocked_terms"]
    assert decision.diagnostics.matched_blocked_terms == ["press", "release"]
    assert decision.diagnostics.matched_required_terms == []


def test_evaluate_crawl_relevance_marks_required_terms_as_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/policy-update",
        title="Policy Update",
        clean_text="Important policy changes landed today.",
        required_terms=["policy"],
        blocked_terms=["press"],
        published_at_present=True,
    )

    assert decision.is_relevant is True
    assert decision.relevance_label == "relevant"
    assert decision.diagnostics.reason_codes == ["matched_required_terms"]
    assert decision.diagnostics.matched_required_terms == ["policy"]
    assert decision.diagnostics.matched_blocked_terms == []
    assert decision.diagnostics.time_semantics == "published_at_present"


def test_build_relevance_diagnostics_threads_published_at_semantics() -> None:
    diagnostics = build_relevance_diagnostics(
        reason_codes=["relevant"],
        matched_required_terms=["policy"],
        matched_blocked_terms=[],
        published_at_present=True,
    )

    assert diagnostics.reason_codes == ["relevant"]
    assert diagnostics.matched_required_terms == ["policy"]
    assert diagnostics.matched_blocked_terms == []
    assert diagnostics.time_semantics == "published_at_present"


def test_evaluate_crawl_relevance_threads_published_at_semantics() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/policy-update",
        title="Policy Update",
        clean_text="Important policy changes landed today.",
        required_terms=["policy"],
        blocked_terms=["press"],
        published_at_present=True,
    )

    assert decision.is_relevant is True
    assert decision.diagnostics.reason_codes == ["matched_required_terms"]
    assert decision.diagnostics.time_semantics == "published_at_present"


def test_evaluate_crawl_relevance_marks_missing_published_at_as_non_relevant() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/policy-update",
        title="Policy Update",
        clean_text="Important policy changes landed today.",
        required_terms=["policy"],
        published_at_present=False,
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "missing_published_at"
    assert decision.diagnostics.reason_codes == ["missing_published_at"]
    assert decision.diagnostics.time_semantics == "missing"


def test_evaluate_crawl_relevance_rejects_non_daily_insight_content() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/news/community-outreach",
        title="Responsible gaming awareness campaign",
        clean_text="The regulator organized a community awareness campaign and workshop.",
        published_at_present=True,
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "non_daily_insight"
    assert decision.diagnostics.reason_codes == ["non_daily_insight"]


def test_evaluate_crawl_relevance_rejects_award_and_beginner_guide_content() -> None:
    award = evaluate_crawl_relevance(
        url="https://example.com/articles/regulatory-innovation-award",
        title="Regulatory Innovation Award",
        clean_text="The authority received an award at an industry event.",
        required_terms=["gaming"],
        published_at_present=True,
    )
    guide = evaluate_crawl_relevance(
        url="https://example.com/articles/beginners-guide",
        title="A Beginner's Guide to Understanding Gaming Laws",
        clean_text="This guide explains gaming laws and the regulator's role.",
        required_terms=["gaming"],
        published_at_present=True,
    )

    assert award.is_relevant is False
    assert award.relevance_label == "non_daily_insight"
    assert guide.is_relevant is False
    assert guide.relevance_label == "non_daily_insight"


def test_evaluate_crawl_relevance_ignores_body_only_noise_for_blocked_and_non_daily_checks() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/central-gaming-bill-update",
        title="Central Gaming Bill Update",
        clean_text=(
            "Central Gaming Bill Update. "
            "The bill progressed to the next reading. "
            "In another development, the clerk communicated an appointment notice."
        ),
        required_terms=["gaming", "bill"],
        blocked_terms=["clerk", "appointment"],
        published_at_present=True,
    )

    assert decision.is_relevant is True
    assert decision.relevance_label == "relevant"
    assert decision.diagnostics.matched_required_terms == ["gaming", "bill"]


def test_evaluate_crawl_relevance_keeps_regulatory_forum_articles() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/regional-forum-harmonized-gaming-regulation",
        title="Regional forum advances harmonized gaming regulation",
        clean_text=(
            "The regulator outlined licensing reform, tax compliance and central monitoring "
            "requirements for gaming operators."
        ),
        required_terms=["gaming", "regulation"],
        published_at_present=True,
    )

    assert decision.is_relevant is True
    assert decision.relevance_label == "relevant"
    assert decision.diagnostics.matched_required_terms == ["gaming", "regulation"]


def test_evaluate_crawl_relevance_does_not_treat_unlicensed_as_license_term() -> None:
    decision = evaluate_crawl_relevance(
        url="https://example.com/articles/capital-markets-authority-warning",
        title="The Capital Markets Authority warns Kenyans against investing in unlicensed MMFs, forex, and crypto",
        clean_text=(
            "The authority warned the public against unlicensed investment products and unregulated schemes."
        ),
        required_terms=["license", "licence"],
        published_at_present=True,
    )

    assert decision.is_relevant is False
    assert decision.relevance_label == "missing_required_terms"
    assert decision.diagnostics.matched_required_terms == []


def test_evaluate_crawl_relevance_rejects_slot_review_and_editorial_pages() -> None:
    slot_review = evaluate_crawl_relevance(
        url="https://www.igamingtoday.com/mighty-mania-slot-review",
        title="Mighty Mania Slot Review",
        clean_text="Mighty Mania Slot Review with bonus features and RTP breakdown.",
        required_terms=["gaming"],
        published_at_present=True,
    )
    editorial = evaluate_crawl_relevance(
        url="https://www.igamingtoday.com/editorial-guidelines-at-igamingtoday-com",
        title="Editorial Guidelines at iGamingToday.com",
        clean_text="Editorial Guidelines at iGamingToday.com.",
        required_terms=["gaming"],
        published_at_present=True,
    )

    assert slot_review.is_relevant is False
    assert slot_review.relevance_label == "non_daily_insight"
    assert editorial.is_relevant is False
    assert editorial.relevance_label == "non_daily_insight"


def test_evaluate_crawl_relevance_rejects_sponsorship_and_award_pr_without_policy_signal() -> None:
    sponsorship = evaluate_crawl_relevance(
        url="https://example.com/articles/tournament-supporter-deal",
        title="Betano unveiled as tournament supporter for major football event",
        clean_text="The company announced a sponsorship and branding activation for the tournament.",
        required_terms=["betting"],
        published_at_present=True,
    )
    award = evaluate_crawl_relevance(
        url="https://example.com/articles/emerging-provider-award",
        title="TaDa celebrates emerging provider win at iGaming AFRIKA Summit",
        clean_text="The supplier celebrated an award win during the summit.",
        required_terms=["igaming"],
        published_at_present=True,
    )

    assert sponsorship.is_relevant is False
    assert sponsorship.relevance_label == "non_daily_insight"
    assert award.is_relevant is False
    assert award.relevance_label == "non_daily_insight"


def test_evaluate_crawl_relevance_rejects_evergreen_regulation_guides_and_brand_activity() -> None:
    evergreen_guide = evaluate_crawl_relevance(
        url="https://www.igamingtoday.com/gambling-regulations-in-somalia/",
        title="Gambling Regulations in Somalia",
        clean_text="This guide explains the gambling regulations in Somalia and how the market works.",
        required_terms=["gambling", "regulation"],
        published_at_present=True,
    )
    rebrand = evaluate_crawl_relevance(
        url="https://example.com/articles/gr8-tech-rebranding",
        title="GR8_TECH rebrands with coding-inspired identity",
        clean_text="The company introduced a new brand identity and updated visual system.",
        required_terms=["gaming"],
        published_at_present=True,
    )
    showcase = evaluate_crawl_relevance(
        url="https://example.com/articles/showcase-new-cabinets",
        title="EGT to showcase new Supreme cabinets and multigames at Belgrade Future Gaming 2026",
        clean_text="The supplier will showcase cabinets and multigames at the event.",
        required_terms=["gaming"],
        published_at_present=True,
    )
    community_post = evaluate_crawl_relevance(
        url="https://example.com/articles/partners-club-third-edition",
        title="Partners' Club by SmartSoft - Third edition",
        clean_text="The company announced the third edition of its partners club community event.",
        required_terms=["gaming"],
        published_at_present=True,
    )

    assert evergreen_guide.is_relevant is False
    assert evergreen_guide.relevance_label == "non_daily_insight"
    assert rebrand.is_relevant is False
    assert rebrand.relevance_label == "non_daily_insight"
    assert showcase.is_relevant is False
    assert showcase.relevance_label == "non_daily_insight"
    assert community_post.is_relevant is False
    assert community_post.relevance_label == "non_daily_insight"
