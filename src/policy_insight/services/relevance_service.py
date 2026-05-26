from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import CountryCode, PolicyType, RelevanceLabel, SourceTier
from policy_insight.integrations.llm import LLMClient

logger = get_logger(__name__)

COUNTRY_PATTERNS: dict[CountryCode, tuple[str, ...]] = {
    CountryCode.NG: ("nigeria", "nigerian", "lagos", "abuja", "oyo", "尼日利亚"),
    CountryCode.KE: ("kenya", "kenyan", "nairobi", "肯尼亚"),
    CountryCode.TZ: ("tanzania", "tanzanian", "dar es salaam", "坦桑尼亚"),
    CountryCode.UG: ("uganda", "ugandan", "kampala", "乌干达"),
}
COUNTRY_ALIAS_PATTERNS: dict[CountryCode, tuple[str, ...]] = {
    CountryCode.NG: (
        "尼日利亚",
        "奈及利亚",
        "nigeria",
        "nigerian",
        "ng",
        "abuja",
        "lagos",
        "national lottery regulatory commission",
        "nlrc",
        "lagos state lotteries and gaming authority",
        "lslga",
        "arcon",
    ),
    CountryCode.KE: (
        "肯尼亚",
        "kenya",
        "kenyan",
        "ke",
        "nairobi",
        "betting control and licensing board",
        "bclb",
        "kenya revenue authority",
        "kra",
    ),
    CountryCode.TZ: (
        "坦桑尼亚",
        "tanzania",
        "tanzanian",
        "tz",
        "dar es salaam",
        "dodoma",
        "gaming board of tanzania",
        "gbt",
    ),
    CountryCode.UG: (
        "乌干达",
        "uganda",
        "ugandan",
        "ug",
        "kampala",
        "national lotteries and gaming regulatory board",
        "nlgrb",
        "uganda gaming authority",
    ),
}
OUT_OF_SCOPE_JURISDICTION_PATTERNS: dict[str, tuple[str, ...]] = {
    "ghana": ("ghana", "ghanaian", "accra", "加纳"),
    "south_africa": ("south africa", "south african", "johannesburg", "cape town", "南非"),
    "zimbabwe": ("zimbabwe", "zimbabwean", "harare", "津巴布韦"),
    "zambia": ("zambia", "zambian", "lusaka", "赞比亚"),
    "liberia": ("liberia", "liberian", "monrovia", "利比里亚"),
    "botswana": ("botswana", "botswanan", "gaborone", "博茨瓦纳"),
    "namibia": ("namibia", "namibian", "windhoek", "纳米比亚"),
    "rwanda": ("rwanda", "rwandan", "kigali", "卢旺达"),
    "ethiopia": ("ethiopia", "ethiopian", "addis ababa", "埃塞俄比亚"),
    "cameroon": ("cameroon", "cameroonian", "yaounde", "douala", "喀麦隆"),
    "senegal": ("senegal", "senegalese", "dakar", "塞内加尔"),
    "malawi": ("malawi", "malawian", "lilongwe", "马拉维"),
    "ukraine": ("ukraine", "ukrainian", "kyiv", "kiev", "乌克兰"),
    "brazil": ("brazil", "brazilian", "brasilia", "巴西"),
    "india": ("india", "indian", "new delhi", "印度"),
    "united_kingdom": ("united kingdom", "britain", "british", "england", "英国"),
    "united_states": ("united states", "u.s.", "u.s", "usa", "american", "美国"),
    "oklahoma": ("oklahoma", "俄克拉荷马"),
    "north_carolina": ("north carolina", "北卡罗来纳"),
    "ontario": ("ontario", "安大略"),
}
OUT_OF_SCOPE_FOCUS_WINDOW = 600
OUT_OF_SCOPE_FOCUS_GAP = 240

GAMBLING_TERMS = (
    "betting",
    "bet",
    "wager",
    "wagering",
    "gambling",
    "lottery",
    "lotteries",
    "gaming",
    "bookmaker",
    "bookmakers",
    "sportsbook",
    "casino",
)
STRONG_GAMBLING_TERMS = (
    "gambling",
    "betting",
    "lottery",
    "lotteries",
    "casino",
    "sportsbook",
    "bookmaker",
    "bookmakers",
    "gaming board",
    "gaming authority",
    "lotteries and gaming",
    "licensed betting",
    "gaming operator",
    "betting operator",
)
POLICY_TERMS = (
    "regulatory",
    "license",
    "licensing",
    "tax",
    "levy",
    "fee",
    "compliance",
    "advertising",
    "consumer protection",
    "anti-money laundering",
    "aml",
    "bill",
    "law",
    "directive",
    "notice",
    "penalty",
    "enforcement",
    "suspend",
    "suspension",
    "gazette",
    "board",
    "authority",
)
IRRELEVANT_CONTEXT_TERMS = (
    "match",
    "goal",
    "season",
    "league",
    "club",
    "coach",
    "fans",
    "player",
    "tournament",
    "sponsorship",
    "shirt",
    "transfer",
    "customer growth",
    "quarter",
    "earnings",
    "revenue",
)
EVENT_TYPE_KEYWORDS: dict[PolicyType, tuple[str, ...]] = {
    PolicyType.TAX_CHANGE: ("tax", "levy", "duty", "fee"),
    PolicyType.LICENSE_CHANGE: ("license", "licensing", "permit"),
    PolicyType.OPERATING_COMPLIANCE: ("compliance", "operational requirement", "directive"),
    PolicyType.ADVERTISING_RESTRICTION: ("advertising", "marketing", "promotion"),
    PolicyType.CONSUMER_PROTECTION: (
        "consumer protection",
        "player protection",
        "responsible gambling",
        "minors",
        "children",
        "underage",
    ),
    PolicyType.AML_COMPLIANCE: ("anti-money laundering", "aml", "kyc"),
    PolicyType.MARKET_ACCESS_RESTRICTION: ("market access", "ban", "prohibit", "restriction"),
    PolicyType.ENFORCEMENT_PENALTY: ("penalty", "fine", "sanction", "suspend", "revoke"),
}
LOW_PRIORITY_OPERATOR_LIST_TERMS = (
    "list of gaming operators",
    "list of functional gaming operators",
    "contact details",
    "company addresses",
)
GUIDANCE_OPERATING_COMPLIANCE_TERMS = (
    "guidelines and policies",
    "guidelines and policy framework",
    "policy framework",
    "operational guidelines",
    "public education",
    "central monitoring system",
    "cms",
    "self-exclusion",
    "spending limit",
    "underage gaming",
    "system audits",
    "data integrity",
)
T1_INFORMATIONAL_AWARD_TERMS = (
    "award",
    "awards",
    "conference",
    "recognition",
    "received the regulatory innovation award",
)
T1_INFORMATIONAL_AWARENESS_TERMS = (
    "awareness campaign",
    "responsible gaming awareness",
    "public awareness campaign",
    "sensitization campaign",
    "community outreach",
    "outreach campaign",
    "roadshow",
    "public education campaign",
)
T1_INFORMATIONAL_FORUM_TERMS = (
    "stakeholders' interactive forum",
    "stakeholders’ interactive forum",
    "stakeholder engagement",
    "stakeholder workshop",
    "public announcement",
    "cordially invite",
    "invite all",
    "coming up on",
    "workshop",
    "seminar",
    "training",
    "capacity building",
    "summit",
    "panel discussion",
    "platform for regulators",
    "convened to discuss",
    "exploring opportunities",
    "greater cooperation across jurisdictions",
)
T1_INFORMATIONAL_MEDIA_TERMS = (
    "media engagement",
    "media and public relations engagement",
    "journalists",
    "reporters",
    "broadcast media",
    "press briefing",
)
T1_INFORMATIONAL_CHARITY_TERMS = (
    "covid-19 pandemic",
    "pandemic support",
    "charity",
    "community outreach",
    "community engagement",
    "corporate social responsibility",
    "csr",
    "donation",
    "gratitude",
    "foundation",
    "ambulance",
    "sponsorship",
    "tree planting",
    "environmental sustainability",
    "climate action",
    "environmental conservation",
)
STATIC_REGULATOR_PAGE_TITLES = (
    "approved operators",
    "complaint portal",
    "fct lottery regulation office",
    "federal republic of nigeria",
    "gaming categories",
    "guidelines and policies",
)
STATIC_REGULATOR_PAGE_PATH_TERMS = (
    "complaint portal",
    "approved operators",
    "guidelines and policies",
    "licensing and permit categories",
    "enabling laws",
    "dgs notes",
)
GENERAL_GOVERNMENT_NEWS_TERMS = (
    "house of representatives",
    "inter-parliamentary union",
    "monetary policy committee",
    "appropriation bill",
    "senate confirms",
    "speaker of the house",
    "valedictory session",
)
T1_STRONG_POLICY_MARKERS = (
    "tax",
    "levy",
    "fee",
    "license",
    "licensing",
    "permit",
    "registration",
    "directive",
    "compliance",
    "penalty",
    "suspend",
    "revoke",
    "responsible gambling",
    "player protection",
    "consumer protection",
    "underage gambling",
    "minors",
    "children",
    "age-control",
    "bill",
    "law",
    "judgment",
    "judgement",
)
T1_CONCRETE_POLICY_ACTION_TERMS = (
    "announced new",
    "issued",
    "gazetted",
    "approved",
    "adopted",
    "implemented",
    "came into force",
    "published",
    "released a directive",
    "requires operators",
    "must",
    "shall",
    "deadline",
    "effective from",
    "suspended",
    "revoked",
    "fined",
)
T1_SUBSTANTIVE_POLICY_CONTEXT_TERMS = (
    "ensure compliance with the law",
    "compliance with national laws",
    "minimum participation age",
    "minimum age of 18",
    "18 years",
    "public education to address gambling addiction",
    "gambling addiction",
    "protection of public interests",
    "protection of society",
    "contributes to government revenue",
    "revenue collection",
    "operator inspections",
)
DOMAIN_EXTERNAL_REGULATION_TERMS = (
    "fisheries",
    "fishing",
    "fishermen",
    "fish stocks",
    "boats",
    "landing sites",
    "lake victoria",
    "border fishing",
    "solar light fishing",
    "mukene",
)
FOREIGN_COMPARISON_TERMS = (
    "compare",
    "compares",
    "compared",
    "comparison",
    "relative to",
    "versus",
    " vs ",
    "alongside",
)
NEGATED_POLICY_ACTION_TERMS = (
    "no regulator notice",
    "no policy change",
    "no tax measure",
    "no enforcement action",
    "no licensing update",
    "no regulatory action",
    "no policy action",
    "not about gambling",
    "not about betting",
    "not about lottery",
    "not about casino regulation",
    "not about gaming-sector policy action",
    "not about gaming sector policy action",
)
POLICY_ACTION_REFERENCE_TERMS = (
    "regulator notice",
    "policy change",
    "tax measure",
    "enforcement action",
    "licensing update",
    "regulatory action",
    "policy action",
)
NON_POLICY_ANALYSIS_TERMS = (
    "market trend analysis",
    "market analysis",
    "growth engine",
    "stronger retention",
    "customer growth",
)

_SPACE_RE = re.compile(r"\s+")


@dataclass(slots=True)
class RelevanceResult:
    is_relevant: bool
    label: RelevanceLabel
    countries: list[CountryCode]
    event_type_hint: PolicyType | None
    semantic_summary: str
    semantic_keywords: list[str]

    @property
    def should_continue(self) -> bool:
        return self.label in {RelevanceLabel.YES, RelevanceLabel.UNCERTAIN}


@dataclass(slots=True)
class _CountryHit:
    count: int
    first_index: int


def _normalize(value: str) -> str:
    return _SPACE_RE.sub(" ", value.strip()).lower()


def _coerce_country(value: object) -> CountryCode | None:
    if isinstance(value, CountryCode):
        return value
    if value is None:
        return None
    try:
        return CountryCode(str(value).strip().upper())
    except ValueError:
        return None


def _coerce_policy_type(value: object) -> PolicyType | None:
    if isinstance(value, PolicyType):
        return value
    if value is None:
        return None
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if not normalized or normalized == "null":
        return None
    try:
        return PolicyType(normalized)
    except ValueError:
        return None


def _coerce_relevance_label(value: object) -> RelevanceLabel | None:
    if isinstance(value, RelevanceLabel):
        return value
    if value is None:
        return None
    try:
        return RelevanceLabel(str(value).strip().lower())
    except ValueError:
        return None


def _unique_countries(values: list[CountryCode]) -> list[CountryCode]:
    result: list[CountryCode] = []
    seen: set[CountryCode] = set()
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


@lru_cache(maxsize=256)
def _country_pattern_regex(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z]){re.escape(pattern)}(?![a-z])")


def country_pattern_matches(text: str, pattern: str) -> bool:
    return _country_pattern_regex(pattern).search(text) is not None


def country_alias_patterns() -> dict[CountryCode, tuple[str, ...]]:
    return COUNTRY_ALIAS_PATTERNS


def _pattern_hit(text: str, patterns: tuple[str, ...]) -> _CountryHit | None:
    total = 0
    first_index: int | None = None
    for pattern in patterns:
        matches = list(_country_pattern_regex(pattern).finditer(text))
        if not matches:
            continue
        total += len(matches)
        start = matches[0].start()
        first_index = start if first_index is None else min(first_index, start)
    if total <= 0 or first_index is None:
        return None
    return _CountryHit(count=total, first_index=first_index)


def _country_hits(
    text: str,
    patterns_by_country: dict[CountryCode | str, tuple[str, ...]],
) -> dict[CountryCode | str, _CountryHit]:
    hits: dict[CountryCode | str, _CountryHit] = {}
    for country, patterns in patterns_by_country.items():
        hit = _pattern_hit(text, patterns)
        if hit is not None:
            hits[country] = hit
    return hits


def _ordered_tracked_countries(normalized: str) -> list[CountryCode]:
    hits = _country_hits(normalized, COUNTRY_PATTERNS)
    ordered = sorted(
        ((country, hit) for country, hit in hits.items() if isinstance(country, CountryCode)),
        key=lambda item: (item[1].first_index, -item[1].count, item[0].value),
    )
    return [country for country, _ in ordered]


def is_out_of_scope_foreign_article(text: str) -> bool:
    normalized = _normalize(text)
    if not normalized:
        return False
    if _is_foreign_focus_comparison_without_tracked_action(normalized):
        return True

    tracked_hits = _country_hits(normalized, COUNTRY_PATTERNS)
    foreign_hits = _country_hits(normalized, OUT_OF_SCOPE_JURISDICTION_PATTERNS)
    if not foreign_hits:
        return False

    lead_foreign_hits = [
        hit for hit in foreign_hits.values() if hit.first_index < OUT_OF_SCOPE_FOCUS_WINDOW
    ]
    if not lead_foreign_hits:
        return False

    strongest_foreign = max(hit.count for hit in foreign_hits.values())
    strongest_tracked = max((hit.count for hit in tracked_hits.values()), default=0)
    total_foreign = sum(hit.count for hit in foreign_hits.values())
    total_tracked = sum(hit.count for hit in tracked_hits.values())
    earliest_foreign = min(hit.first_index for hit in foreign_hits.values())
    earliest_tracked = min((hit.first_index for hit in tracked_hits.values()), default=None)

    if earliest_tracked is None:
        return True
    if total_foreign >= total_tracked + 1 and (
        earliest_foreign + OUT_OF_SCOPE_FOCUS_GAP < earliest_tracked
    ):
        return True
    return (
        strongest_foreign >= 2
        and strongest_tracked <= 1
        and earliest_foreign <= earliest_tracked
    )


def _coerce_keywords(value: object, fallback: list[str]) -> list[str]:
    if not isinstance(value, list):
        return fallback
    result: list[str] = []
    for item in value:
        text = str(item).strip().lower()
        if not text or text in result:
            continue
        result.append(text)
        if len(result) >= 5:
            break
    return result or fallback


def _contains_any(text: str, patterns: tuple[str, ...]) -> bool:
    return any(pattern in text for pattern in patterns)


def _has_strong_gambling_signal(normalized: str) -> bool:
    return _contains_any(normalized, STRONG_GAMBLING_TERMS)


def _has_domain_external_regulation_signal(normalized: str) -> bool:
    return _contains_any(normalized, DOMAIN_EXTERNAL_REGULATION_TERMS)


def _has_explicit_non_policy_disclaimer(normalized: str) -> bool:
    if _contains_any(normalized, NEGATED_POLICY_ACTION_TERMS):
        return True
    if "contains no" in normalized and _contains_any(normalized, POLICY_ACTION_REFERENCE_TERMS):
        return True
    if "does not describe any" in normalized and _contains_any(
        normalized,
        POLICY_ACTION_REFERENCE_TERMS,
    ):
        return True
    return (
        _contains_any(normalized, NON_POLICY_ANALYSIS_TERMS)
        and (
            "contains no" in normalized
            or "does not describe any" in normalized
            or "not about" in normalized
        )
        and _contains_any(normalized, POLICY_ACTION_REFERENCE_TERMS)
    )


def _is_foreign_focus_comparison_without_tracked_action(normalized: str) -> bool:
    tracked_hits = _country_hits(normalized, COUNTRY_PATTERNS)
    foreign_hits = _country_hits(normalized, OUT_OF_SCOPE_JURISDICTION_PATTERNS)
    if not tracked_hits or not foreign_hits:
        return False
    earliest_foreign = min(hit.first_index for hit in foreign_hits.values())
    earliest_tracked = min(hit.first_index for hit in tracked_hits.values())
    return (
        earliest_foreign <= earliest_tracked
        and _contains_any(normalized, FOREIGN_COMPARISON_TERMS)
        and _has_explicit_non_policy_disclaimer(normalized)
    )


def _is_static_regulator_inventory_page(normalized: str) -> bool:
    if normalized in STATIC_REGULATOR_PAGE_TITLES:
        return True
    return _contains_any(normalized, STATIC_REGULATOR_PAGE_PATH_TERMS)


def _is_general_government_news_without_gambling_signal(normalized: str) -> bool:
    return _contains_any(
        normalized,
        GENERAL_GOVERNMENT_NEWS_TERMS,
    ) and not _has_strong_gambling_signal(normalized)


def _t1_override_result(
    *,
    normalized: str,
    countries: list[CountryCode],
    summary: str,
    policy_type: PolicyType | None,
) -> RelevanceResult | None:
    if _contains_any(normalized, LOW_PRIORITY_OPERATOR_LIST_TERMS):
        return RelevanceResult(
            is_relevant=True,
            label=RelevanceLabel.UNCERTAIN,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )
    if _is_static_regulator_inventory_page(normalized):
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )
    if _is_general_government_news_without_gambling_signal(normalized):
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )

    has_strong_policy_signal = bool(policy_type) or _contains_any(
        normalized,
        T1_STRONG_POLICY_MARKERS,
    )
    award_noise = _contains_any(normalized, T1_INFORMATIONAL_AWARD_TERMS)
    informational_noise = any(
        _contains_any(normalized, patterns)
        for patterns in (
            T1_INFORMATIONAL_AWARD_TERMS,
            T1_INFORMATIONAL_FORUM_TERMS,
            T1_INFORMATIONAL_MEDIA_TERMS,
            T1_INFORMATIONAL_CHARITY_TERMS,
            T1_INFORMATIONAL_AWARENESS_TERMS,
        )
    )
    media_relations_noise = _contains_any(normalized, T1_INFORMATIONAL_MEDIA_TERMS)
    forum_or_training_noise = _contains_any(normalized, T1_INFORMATIONAL_FORUM_TERMS)
    awareness_noise = _contains_any(normalized, T1_INFORMATIONAL_AWARENESS_TERMS)
    has_concrete_policy_action = _contains_any(normalized, T1_CONCRETE_POLICY_ACTION_TERMS)
    has_substantive_policy_context = _contains_any(
        normalized,
        T1_SUBSTANTIVE_POLICY_CONTEXT_TERMS,
    )
    if award_noise and not has_concrete_policy_action:
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )
    if awareness_noise and not has_concrete_policy_action:
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )
    if informational_noise and (
        not has_strong_policy_signal
        or media_relations_noise
        or (
            forum_or_training_noise
            and not has_concrete_policy_action
            and not has_substantive_policy_context
        )
    ):
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )
    return None


def detect_countries(text: str, fallback_country: CountryCode | None = None) -> list[CountryCode]:
    normalized = _normalize(text)
    if is_out_of_scope_foreign_article(normalized):
        return []
    countries = _ordered_tracked_countries(normalized)
    if not countries and fallback_country is not None:
        countries = [fallback_country]
    return countries


def detect_policy_type(text: str) -> PolicyType | None:
    normalized = _normalize(text)
    if _contains_any(normalized, GUIDANCE_OPERATING_COMPLIANCE_TERMS):
        return PolicyType.OPERATING_COMPLIANCE
    for policy_type, keywords in EVENT_TYPE_KEYWORDS.items():
        if any(keyword in normalized for keyword in keywords):
            return policy_type
    return None


def build_semantic_summary(text: str, max_length: int = 220) -> str:
    normalized = _SPACE_RE.sub(" ", text.strip())
    if not normalized:
        return ""
    sentence = normalized.split(". ")[0].strip()
    summary = sentence or normalized[:max_length]
    return summary[:max_length].strip()


def _collect_keywords(
    text: str, countries: list[CountryCode], policy_type: PolicyType | None
) -> list[str]:
    normalized = _normalize(text)
    keywords: list[str] = []
    for term in GAMBLING_TERMS + POLICY_TERMS:
        if term in normalized and term not in keywords:
            keywords.append(term)
        if len(keywords) >= 5:
            break
    for country in countries:
        if country.value.lower() not in keywords:
            keywords.append(country.value.lower())
        if len(keywords) >= 5:
            break
    if policy_type and policy_type.value not in keywords and len(keywords) < 5:
        keywords.append(policy_type.value)
    return keywords[:5]


def _run_heuristic_relevance(
    *,
    text: str,
    source_tier: SourceTier,
    fallback_country: CountryCode | None = None,
) -> RelevanceResult:
    normalized = _normalize(text)
    countries = detect_countries(normalized, fallback_country=fallback_country)
    policy_type = detect_policy_type(normalized)
    summary = build_semantic_summary(text)
    has_strong_gambling_signal = _has_strong_gambling_signal(normalized)
    has_domain_external_regulation_signal = _has_domain_external_regulation_signal(normalized)
    if is_out_of_scope_foreign_article(normalized):
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=[],
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, [], policy_type),
        )
    if _has_explicit_non_policy_disclaimer(normalized):
        scoped_countries = (
            [] if _is_foreign_focus_comparison_without_tracked_action(normalized) else countries
        )
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=scoped_countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, scoped_countries, None),
        )

    if source_tier == SourceTier.T1:
        if has_domain_external_regulation_signal and not has_strong_gambling_signal:
            return RelevanceResult(
                is_relevant=False,
                label=RelevanceLabel.NO,
                countries=countries,
                event_type_hint=None,
                semantic_summary=summary,
                semantic_keywords=_collect_keywords(normalized, countries, None),
            )
        override = _t1_override_result(
            normalized=normalized,
            countries=countries,
            summary=summary,
            policy_type=policy_type,
        )
        if override is not None:
            return override
        if not has_strong_gambling_signal and policy_type is None:
            return RelevanceResult(
                is_relevant=False,
                label=RelevanceLabel.NO,
                countries=countries,
                event_type_hint=None,
                semantic_summary=summary,
                semantic_keywords=_collect_keywords(normalized, countries, None),
            )
        return RelevanceResult(
            is_relevant=True,
            label=RelevanceLabel.YES,
            countries=countries,
            event_type_hint=policy_type,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, policy_type),
        )

    gambling_hits = sum(term in normalized for term in GAMBLING_TERMS)
    policy_hits = sum(term in normalized for term in POLICY_TERMS)
    irrelevant_context_hits = sum(term in normalized for term in IRRELEVANT_CONTEXT_TERMS)
    has_country_signal = bool(countries)

    if has_domain_external_regulation_signal and not has_strong_gambling_signal:
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=countries,
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, countries, None),
        )

    if not has_country_signal and fallback_country is None:
        return RelevanceResult(
            is_relevant=False,
            label=RelevanceLabel.NO,
            countries=[],
            event_type_hint=None,
            semantic_summary=summary,
            semantic_keywords=_collect_keywords(normalized, [], None),
        )

    if gambling_hits and not policy_hits and irrelevant_context_hits >= 2:
        label = RelevanceLabel.NO
        is_relevant = False
    elif gambling_hits and policy_hits and has_country_signal:
        label = RelevanceLabel.YES
        is_relevant = True
    elif (
        has_strong_gambling_signal
        and (
            (gambling_hits and policy_hits)
            or (has_country_signal and (gambling_hits or policy_hits))
        )
    ):
        label = RelevanceLabel.UNCERTAIN
        is_relevant = True
    else:
        label = RelevanceLabel.NO
        is_relevant = False

    return RelevanceResult(
        is_relevant=is_relevant,
        label=label,
        countries=countries,
        event_type_hint=policy_type,
        semantic_summary=summary,
        semantic_keywords=_collect_keywords(normalized, countries, policy_type),
    )


def _build_llm_payload(
    *,
    text: str,
    source_tier: SourceTier,
    fallback_country: CountryCode | None,
    heuristic_result: RelevanceResult,
) -> dict[str, Any]:
    return {
        "text": text[:5000],
        "source_tier": source_tier.value,
        "tracked_countries": [country.value for country in CountryCode],
        "fallback_country": fallback_country.value if fallback_country is not None else None,
        "heuristic": {
            "label": heuristic_result.label.value,
            "countries": [country.value for country in heuristic_result.countries],
            "event_type_hint": (
                heuristic_result.event_type_hint.value
                if heuristic_result.event_type_hint is not None
                else None
            ),
            "semantic_summary": heuristic_result.semantic_summary,
            "semantic_keywords": list(heuristic_result.semantic_keywords),
        },
    }


def _relevance_from_provider_response(
    response: dict[str, Any],
    *,
    fallback: RelevanceResult,
) -> RelevanceResult:
    label = _coerce_relevance_label(response.get("label")) or fallback.label
    is_relevant_value = response.get("is_relevant")
    is_relevant = (
        bool(is_relevant_value)
        if isinstance(is_relevant_value, bool)
        else label != RelevanceLabel.NO
    )
    if label == RelevanceLabel.NO:
        is_relevant = False
    elif label in {RelevanceLabel.YES, RelevanceLabel.UNCERTAIN}:
        is_relevant = True

    raw_countries = response.get("countries")
    if isinstance(raw_countries, list):
        countries = _unique_countries(
            [
            country
            for country in (_coerce_country(value) for value in raw_countries)
            if country is not None
            ]
        )
    else:
        countries = list(fallback.countries)

    event_type_hint = _coerce_policy_type(response.get("event_type_hint"))
    if event_type_hint is None:
        event_type_hint = _coerce_policy_type(response.get("policy_type"))
    if event_type_hint is None:
        event_type_hint = fallback.event_type_hint

    semantic_summary = str(response.get("semantic_summary") or "").strip()
    if not semantic_summary:
        semantic_summary = fallback.semantic_summary

    return RelevanceResult(
        is_relevant=is_relevant,
        label=label,
        countries=countries,
        event_type_hint=event_type_hint,
        semantic_summary=semantic_summary[:220],
        semantic_keywords=_coerce_keywords(
            response.get("semantic_keywords"),
            fallback.semantic_keywords,
        ),
    )


def _enforce_country_scope(text: str, result: RelevanceResult) -> RelevanceResult:
    normalized = _normalize(text)
    if not is_out_of_scope_foreign_article(normalized):
        return result
    return RelevanceResult(
        is_relevant=False,
        label=RelevanceLabel.NO,
        countries=[],
        event_type_hint=None,
        semantic_summary=result.semantic_summary,
        semantic_keywords=_collect_keywords(normalized, [], result.event_type_hint),
    )


def analyze_relevance(
    *,
    text: str,
    source_tier: SourceTier,
    fallback_country: CountryCode | None = None,
    use_llm: bool = True,
) -> RelevanceResult:
    heuristic_result = _run_heuristic_relevance(
        text=text,
        source_tier=source_tier,
        fallback_country=fallback_country,
    )
    settings = get_settings()
    if not use_llm or source_tier == SourceTier.T1 or not settings.llm_api_key:
        return _enforce_country_scope(text, heuristic_result)

    try:
        response = LLMClient().semantic_relevance(
            _build_llm_payload(
                text=text,
                source_tier=source_tier,
                fallback_country=fallback_country,
                heuristic_result=heuristic_result,
            )
        )
    except Exception as exc:  # pragma: no cover
        logger.warning("relevance.llm_failed", error=str(exc))
        return heuristic_result

    if not isinstance(response, dict):
        logger.warning("relevance.llm_invalid_payload")
        return _enforce_country_scope(text, heuristic_result)

    result = _relevance_from_provider_response(response, fallback=heuristic_result)
    return _enforce_country_scope(text, result)
