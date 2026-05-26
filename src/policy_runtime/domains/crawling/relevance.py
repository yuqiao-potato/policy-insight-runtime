from __future__ import annotations

import re
from urllib.parse import urlparse

from policy_runtime.domains.crawling.contracts import RelevanceDecision
from policy_runtime.domains.crawling.diagnostics import build_relevance_diagnostics

_HOME_PATHS = {"", "/"}
_LIST_PAGE_PATHS = {
    "/news",
    "/articles",
    "/article",
    "/updates",
    "/press",
    "/press-release",
    "/press-releases",
}
_STATIC_REFERENCE_PATH_SEGMENTS = {
    "guidelines-and-policies",
    "licensing-and-permit-categories",
    "list-of-approved-gaming-operators",
    "complaint-portal",
    "enabling-laws",
    "dgs-notes",
    "approved-gaming-operators",
    "approved-operators",
}
_BROAD_NON_DAILY_TERMS = {
    "award",
    "branding",
    "appointment",
    "awareness",
    "campaign",
    "community",
    "construction",
    "court",
    "education",
    "endorsement",
    "event",
    "guide",
    "health",
    "initiative",
    "intervention",
    "market",
    "media",
    "open day",
    "overview",
    "partnership",
    "people",
    "project",
    "revenue",
    "rebrand",
    "review",
    "showcase",
    "sponsorship",
    "stakeholders",
    "summit",
    "training",
    "tournament",
    "workshop",
}
_BROAD_NON_DAILY_PHRASES = (
    "beginner's guide",
    "beginners guide",
    "collaborate",
    "community outreach",
    "court open day",
    "guide to understanding",
    "innovation award",
    "market community",
    "media in",
    "open day",
    "overview of",
    "annual conference",
    "awareness campaign",
    "training program",
    "responsible gaming awareness",
    "stakeholders collaboration",
    "appointment from",
    "gambling regulation in ",
    "gambling regulations in ",
    "regulation in ",
    "slot review",
    "editorial guidelines",
    "partners' club",
    "partners club",
    "responsible gambling",
    "tournament supporter",
    "supporter for",
    "emerging provider",
    "summit win",
    "coding-inspired identity",
)
_STRICT_NON_DAILY_TERMS = (
    "awareness campaign",
    "community outreach",
    "responsible gaming awareness",
    "training program",
    "gambling regulation in ",
    "gambling regulations in ",
    "slot review",
    "editorial guidelines",
    "partners' club",
    "partners club",
    "responsible gambling",
    "tournament supporter",
)
_POLICY_SIGNAL_HINTS = (
    "aml",
    "anti-money laundering",
    "bill",
    "compliance",
    "directive",
    "enforcement",
    "gaming regulation",
    "harmonized gaming regulation",
    "illegal gaming",
    "law",
    "licence",
    "license",
    "licensing",
    "lottery",
    "monitoring",
    "operator",
    "policy",
    "regulation",
    "regulator",
    "regulatory",
    "reporting",
    "sports betting",
    "suspension",
    "tax",
)

def evaluate_crawl_relevance(
    *,
    url: str,
    title: str,
    clean_text: str,
    required_terms: list[str] | None = None,
    country_terms: list[str] | None = None,
    blocked_terms: list[str] | None = None,
    published_at_present: bool = False,
) -> RelevanceDecision:
    lowered_url = str(url or "").strip().casefold()
    parsed = urlparse(lowered_url)
    path = parsed.path or "/"
    lowered_title = str(title or "").casefold()
    lowered_clean_text = str(clean_text or "").casefold()
    lowered_title_text = f"{title or ''} {lowered_url}".casefold()
    lowered_full_text = f"{title or ''} {clean_text or ''} {lowered_url}".casefold()
    normalized_full_text = _normalize_match_text(lowered_full_text)
    required = [term.strip().casefold() for term in (required_terms or []) if str(term).strip()]
    country_scope_terms = [term.strip().casefold() for term in (country_terms or []) if str(term).strip()]
    blocked = [term.strip().casefold() for term in (blocked_terms or []) if str(term).strip()]

    if path in _HOME_PATHS:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["homepage"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(is_relevant=False, relevance_label="homepage", diagnostics=diagnostics)

    if path in _LIST_PAGE_PATHS:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["list_page"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(is_relevant=False, relevance_label="list_page", diagnostics=diagnostics)

    if _is_static_reference_path(path):
        diagnostics = build_relevance_diagnostics(
            reason_codes=["static_reference_page"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="static_reference_page",
            diagnostics=diagnostics,
        )

    matched_blocked_terms = [term for term in blocked if term in lowered_title_text]
    if matched_blocked_terms:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["blocked_terms"],
            matched_required_terms=[],
            matched_blocked_terms=matched_blocked_terms,
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="blocked_terms",
            diagnostics=diagnostics,
        )

    if _looks_non_daily_but_allowed(lowered_title, lowered_title_text, lowered_clean_text, path):
        diagnostics = build_relevance_diagnostics(
            reason_codes=["non_daily_insight"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="non_daily_insight",
            diagnostics=diagnostics,
        )

    if not published_at_present:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["missing_published_at"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="missing_published_at",
            diagnostics=diagnostics,
        )

    matched_required_terms = [term for term in required if _contains_normalized_term(normalized_full_text, term)]
    if required and not matched_required_terms:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["missing_required_terms"],
            matched_required_terms=[],
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="missing_required_terms",
            diagnostics=diagnostics,
        )

    matched_country_terms = [
        term for term in country_scope_terms if _contains_normalized_term(normalized_full_text, term)
    ]
    if country_scope_terms and not matched_country_terms:
        diagnostics = build_relevance_diagnostics(
            reason_codes=["missing_country_terms"],
            matched_required_terms=matched_required_terms,
            matched_blocked_terms=[],
            published_at_present=published_at_present,
        )
        return RelevanceDecision(
            is_relevant=False,
            relevance_label="missing_country_terms",
            diagnostics=diagnostics,
        )

    reason_codes = ["matched_required_terms"] if matched_required_terms else ["relevant"]
    diagnostics = build_relevance_diagnostics(
        reason_codes=reason_codes,
        matched_required_terms=matched_required_terms,
        matched_blocked_terms=[],
        published_at_present=published_at_present,
    )
    return RelevanceDecision(is_relevant=True, relevance_label="relevant", diagnostics=diagnostics)


def _is_static_reference_path(path: str) -> bool:
    segments = [segment for segment in (path or "/").strip("/").split("/") if segment]
    return any(segment in _STATIC_REFERENCE_PATH_SEGMENTS for segment in segments)


def _looks_non_daily_but_allowed(
    lowered_title: str,
    lowered_title_text: str,
    lowered_clean_text: str,
    path: str,
) -> bool:
    policy_signal_present = _contains_policy_signal(f"{lowered_title_text} {lowered_clean_text}")
    if any(fragment in lowered_title_text for fragment in _STRICT_NON_DAILY_TERMS):
        return True
    if any(fragment in lowered_title_text for fragment in _BROAD_NON_DAILY_PHRASES):
        return True
    if any(
        term in lowered_title
        for term in _BROAD_NON_DAILY_TERMS
        if term not in {"revenue", "market", "event", "people"}
    ):
        return True
    if any(segment in path for segment in ("/people/", "/training/", "/campaign/")):
        return True
    if any(segment in path for segment in ("/slot-review", "/reviews/", "/review/")) and not policy_signal_present:
        return True
    if any(fragment in path for fragment in ("/gambling-regulation-in-", "/gambling-regulations-in-")):
        return True
    if any(segment in path for segment in ("/events/", "/conference/")) and not policy_signal_present:
        return True
    if "school-based intervention" in lowered_clean_text and "underage" not in lowered_title_text:
        return True
    if any(
        fragment in lowered_title_text
        for fragment in ("award", "sponsorship", "branding", "rebrand", "showcase", "summit", "partners club")
    ) and not policy_signal_present:
        return True
    return False


def _contains_policy_signal(haystack: str) -> bool:
    lowered = str(haystack or "").casefold()
    return any(fragment in lowered for fragment in _POLICY_SIGNAL_HINTS)


def _normalize_match_text(value: str) -> str:
    collapsed = re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold())
    normalized = re.sub(r"\s+", " ", collapsed).strip()
    return f" {normalized} " if normalized else " "


def _contains_normalized_term(normalized_haystack: str, term: str) -> bool:
    normalized_term = _normalize_match_text(term).strip()
    if not normalized_term:
        return False
    return f" {normalized_term} " in normalized_haystack
