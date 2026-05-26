from __future__ import annotations

from datetime import UTC, datetime

_GENERIC_RECENT_WRAPPER_TERMS = {
    "最新",
    "最近",
    "新闻",
    "最新新闻",
    "最近新闻",
    "briefing",
    "latest",
    "recent",
    "news",
    "dynamic",
    "dynamics",
    "动态",
    "有哪些",
    "哪些",
    "哪个",
    "多少",
    "什么",
    "有什么",
    "有",
    "吗",
    "呢",
    "一下",
    "一个",
    "给我",
    "做个",
    "请",
    "请根据",
    "的",
}
_COUNTRY_QUERY_TERMS = {
    "肯尼亚",
    "kenya",
    "尼日利亚",
    "nigeria",
    "坦桑尼亚",
    "tanzania",
    "乌干达",
    "uganda",
    "ke",
    "ng",
    "tz",
    "ug",
}
_GENERIC_NEWS_DOMAIN_TERMS = {
    "博彩",
    "赌博",
    "gaming",
    "gambling",
    "betting",
    "lottery",
    "casino",
    "igaming",
    "sportsbook",
}


def rank_events(
    events: list[dict],
    *,
    query: str = "",
    focus_terms: list[str] | None = None,
    time_scope: str | None = None,
    policy_subtype: str | None = None,
) -> list[dict]:
    query_terms = _derive_query_terms(query)
    focus_query_terms = _normalize_focus_terms(focus_terms)
    generic_recent_query = _is_generic_recent_news_query(
        query_terms,
        focus_query_terms,
        time_scope=time_scope,
    )
    return sorted(
        events,
        key=lambda event: (
            _policy_subtype_score(event, policy_subtype),
            _generic_recent_quality_bucket(event) if generic_recent_query else policy_core_score(event),
            _recency_score(event, time_scope) if generic_recent_query else _event_match_score(event, query_terms),
            policy_core_score(event) if generic_recent_query else _event_match_score(event, query_terms),
            _event_match_score(event, query_terms) if generic_recent_query else _focus_term_score(event, focus_query_terms),
            _focus_term_score(event, focus_query_terms) if generic_recent_query else _recency_score(event, time_scope),
            event.get("event_id", ""),
        ),
        reverse=True,
    )


def _policy_subtype_score(event: dict, policy_subtype: str | None) -> int:
    normalized_subtype = str(policy_subtype or "").strip().lower()
    if not normalized_subtype or normalized_subtype == "other_policy":
        return 0
    haystack = " ".join(
        str(event.get(field) or "").lower()
        for field in ("title", "summary", "source_name", "article_title")
    )
    subtype_terms = {
        "tax": (
            "tax",
            "vat",
            "levy",
            "duty",
            "revenue",
            "fiscal",
            "税",
            "税务",
            "税收",
        ),
        "license": (
            "license",
            "licence",
            "licensing",
            "permit",
            "authorization",
            "authorisation",
            "suspension",
            "registration",
            "牌照",
            "许可",
            "许可证",
            "暂停",
            "发放",
        ),
        "advertising_compliance": (
            "advertising",
            "advertisement",
            "marketing",
            "promotion",
            "sponsorship",
            "arcon",
            "广告",
            "营销",
            "宣传",
            "推广",
        ),
        "governance_market": (
            "governance",
            "market",
            "growth",
            "industry",
            "coordination",
            "mou",
            "landscape",
            "治理",
            "市场",
            "增长",
            "行业",
            "协调",
        ),
    }.get(normalized_subtype, ())
    return sum(2 for term in subtype_terms if term in haystack)


def _derive_query_terms(query: str) -> list[str]:
    folded = str(query or "").strip().lower()
    if not folded:
        return []
    compact = (
        folded.replace("？", " ")
        .replace("?", " ")
        .replace("，", " ")
        .replace(",", " ")
        .replace("。", " ")
    )
    terms = [term for term in compact.split() if term]
    normalized_full = " ".join(compact.split())
    if normalized_full and normalized_full not in terms:
        terms.append(normalized_full)
    return terms


def _normalize_focus_terms(focus_terms: list[str] | None) -> list[str]:
    normalized: list[str] = []
    for term in focus_terms or []:
        candidate = str(term or "").strip().lower()
        if candidate:
            normalized.append(candidate)
    return normalized


def _is_generic_recent_news_query(
    query_terms: list[str],
    focus_terms: list[str],
    *,
    time_scope: str | None,
) -> bool:
    if time_scope not in {"recent", "latest"}:
        return False
    normalized_terms = {*(query_terms or []), *(focus_terms or [])}
    residual_terms = [_residual_recent_query_term(term) for term in normalized_terms if term]
    meaningful_terms = [term for term in residual_terms if term]
    if not meaningful_terms:
        return True
    return all(term in _GENERIC_NEWS_DOMAIN_TERMS for term in meaningful_terms)


def _residual_recent_query_term(term: str) -> str:
    residual = str(term or "").strip().lower()
    if not residual:
        return ""
    for fragment in sorted(
        _GENERIC_RECENT_WRAPPER_TERMS | _COUNTRY_QUERY_TERMS | _GENERIC_NEWS_DOMAIN_TERMS,
        key=len,
        reverse=True,
    ):
        residual = residual.replace(fragment, " ")
    return "".join(residual.split())


def _event_match_score(event: dict, query_terms: list[str]) -> int:
    haystack = " ".join(
        str(event.get(field) or "").lower()
        for field in ("country", "title", "summary", "source_name", "article_title")
    )
    return sum(1 for term in query_terms if term and term in haystack)


def _focus_term_score(event: dict, focus_terms: list[str]) -> int:
    if not focus_terms:
        return 0
    haystack = " ".join(
        str(event.get(field) or "").lower()
        for field in ("country", "title", "summary", "source_name", "article_title")
    )
    return sum(1 for term in focus_terms if term and term in haystack)


def _generic_recent_quality_bucket(event: dict) -> int:
    return 1 if policy_core_score(event) > 0 else 0


def _recency_score(event: dict, time_scope: str | None) -> float:
    if time_scope not in {"recent", "latest"}:
        return 0.0
    published_at = _parse_datetime(str(event.get("published_at") or "").strip())
    if published_at is None:
        return 0.0
    return published_at.timestamp()


def _policy_core_score(event: dict) -> int:
    haystack = " ".join(
        str(event.get(field) or "").lower()
        for field in ("title", "summary", "source_name", "article_title")
    )
    if not haystack:
        return 0
    score = 0
    if "博彩政策事件" in haystack:
        score += 6
    policy_core_terms = (
        "博彩",
        "赌博",
        "gaming",
        "gambling",
        "betting",
        "lottery",
        "牌照",
        "license",
        "licence",
        "licensing",
        "监管",
        "regulator",
        "regulatory",
        "compliance",
        "税务",
        "tax",
    )
    for term in policy_core_terms:
        if term in haystack:
            score += 1
    non_core_disclaimers = (
        "未披露尼日利亚政府或监管机构已发布任何博彩相关政策或正式法规变更",
        "未宣布任何博彩或税务政策变更",
        "未显示任何新的赌博监管、税务、执法或合规政策变化",
        "未见明确新的强制性博彩专项规则或执行措施",
        "与博彩监管或处罚无直接关联",
    )
    if any(fragment in haystack for fragment in non_core_disclaimers):
        score -= 8
    if "博彩政策事件" in haystack and any(term in haystack for term in ("趋势", "认知", "knowledge", "归纳")):
        score += 0
    score += _country_content_consistency_score(event)
    score += _non_policy_disclaimer_penalty(haystack)
    score += _non_daily_insight_penalty(haystack)
    return score


def policy_core_score(event: dict) -> int:
    return _policy_core_score(event)


def _non_policy_disclaimer_penalty(haystack: str) -> int:
    broad_non_policy_disclaimers = (
        "未披露",
        "未宣布任何博彩或税务政策变更",
        "未显示任何新的赌博监管、税务、执法或合规政策变化",
        "未见明确新的强制性博彩专项规则或执行措施",
        "无直接关联",
    )
    if any(fragment in haystack for fragment in broad_non_policy_disclaimers):
        return -4
    return 0


def _non_daily_insight_penalty(haystack: str) -> int:
    broad_non_daily_fragments = (
        "awareness campaign",
        "community outreach",
        "annual conference",
        "training program",
        "stakeholders collaboration",
        "responsible gaming",
        "people",
        "event",
        "workshop",
        "initiative",
        "partnership",
    )
    if any(fragment in haystack for fragment in broad_non_daily_fragments):
        return -3
    return 0


def _country_content_consistency_score(event: dict) -> int:
    event_country = str(event.get("country") or "").strip()
    if not event_country:
        return 0
    haystack = " ".join(
        str(event.get(field) or "").lower()
        for field in ("title", "summary", "source_name", "article_title")
    )
    if not haystack:
        return 0
    country_hints = {
        "肯尼亚": ("肯尼亚", "kenya"),
        "尼日利亚": ("尼日利亚", "nigeria"),
        "坦桑尼亚": ("坦桑尼亚", "tanzania"),
        "乌干达": ("乌干达", "uganda"),
    }
    hints = country_hints.get(event_country)
    if hints is None:
        return 0
    if any(hint.lower() in haystack for hint in hints):
        return 4
    conflicting_hints = {
        country_name: country_values
        for country_name, country_values in country_hints.items()
        if country_name != event_country
    }
    if any(
        hint.lower() in haystack
        for country_values in conflicting_hints.values()
        for hint in country_values
    ):
        return -10
    return 0


def _parse_datetime(value: str) -> datetime | None:
    normalized = value.strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
