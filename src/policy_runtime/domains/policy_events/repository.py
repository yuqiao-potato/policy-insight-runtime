from __future__ import annotations

import json
import logging

from policy_runtime.infrastructure.adapters import get_policy_substrate_adapter
from policy_runtime.infrastructure.adapters.bundled_policy_insight import (
    get_policy_insight_seed_path,
)
from policy_runtime.infrastructure.adapters.legacy_substrate import source_is_event_news

logger = logging.getLogger(__name__)

_AGENT_DEFAULT_SOURCE_SEED = get_policy_insight_seed_path()
_COUNTRY_NAME_MAP = {
    "KE": "肯尼亚",
    "NG": "尼日利亚",
    "TZ": "坦桑尼亚",
    "UG": "乌干达",
}
_QUERY_COUNTRY_HINTS = {
    "KE": ("kenya", "肯尼亚"),
    "NG": ("nigeria", "尼日利亚"),
    "TZ": ("tanzania", "坦桑尼亚"),
    "UG": ("uganda", "乌干达"),
}
_DOMAIN_KEYWORD_FRAGMENTS = (
    "监管机构",
    "监管",
    "博彩",
    "赌博",
    "牌照",
    "许可",
    "税务",
    "税收",
    "广告",
    "执法",
    "合规",
    "立法",
    "法案",
    "gaming",
    "gambling",
    "betting",
    "lottery",
    "license",
    "licence",
    "licensing",
    "regulator",
    "regulatory",
    "compliance",
    "tax",
)
_GENERIC_RECENT_FALLBACK_TERMS = {
    "合规",
    "监管",
    "政策",
    "公开事件",
    "公开政策事件",
    "政策更新",
    "消息",
    "变化",
    "更新",
    "事实",
    "事实点",
    "核心事实",
    "核心信息",
    "关键事实",
    "factual",
    "answer",
}
_SUPPLEMENT_GAMBLING_HINTS = (
    "博彩",
    "赌博",
    "gaming",
    "gambling",
    "betting",
    "lottery",
    "casino",
    "slot",
    "igaming",
    "sportsbook",
)
_SUPPLEMENT_POLICY_HINTS = (
    "监管",
    "合规",
    "牌照",
    "许可",
    "税",
    "税务",
    "bill",
    "law",
    "regulation",
    "regulatory",
    "license",
    "licence",
    "licensing",
    "tax",
    "advertising",
    "advertisement",
    "compliance",
    "mou",
    "directive",
    "framework",
    "policy",
)
_MARKET_INTELLIGENCE_HINTS = (
    "market",
    "growth",
    "landscape",
    "operator",
    "operators",
    "industry",
    "entry",
    "local content",
    "hyper-local",
    "cultural adaptation",
    "demand curve",
    "execution",
    "market opportunity",
    "sportsbook",
    "igaming",
)
_COUNTRY_CONTENT_HINTS = {
    "KE": ("kenya", "kenyan", "肯尼亚", "nairobi", "bclb", "betting control and licensing board"),
    "NG": (
        "nigeria",
        "nigerian",
        "尼日利亚",
        "lagos",
        "abuja",
        "tinubu",
        "lslga",
        "lagos state lotteries and gaming authority",
        "federation of state gaming regulators of nigeria",
    ),
    "TZ": (
        "tanzania",
        "tanzanian",
        "坦桑尼亚",
        "dar es salaam",
        "dodoma",
        "gaming board of tanzania",
        "gbt",
    ),
    "UG": (
        "uganda",
        "ugandan",
        "乌干达",
        "kampala",
        "lotteries and gaming regulatory board",
        "lgrb",
    ),
}


def normalize_event_record(record: dict) -> dict:
    normalized = {
        "event_id": str(record.get("event_id") or "").strip(),
        "country": str(record.get("country") or "").strip().upper(),
        "title": str(record.get("title") or "").strip(),
    }
    optional_fields = (
        "summary",
        "source_url",
        "source_name",
        "source_kind",
        "institution_role",
        "source_semantic_class",
        "source_tier",
        "article_title",
        "article_text",
        "published_at",
    )
    for field in optional_fields:
        if field in record:
            normalized[field] = str(record.get(field) or "").strip()
    return normalized


def search_policy_events(
    query: str,
    *,
    focus_terms: list[str] | None = None,
    country_scope: list[str] | None = None,
    time_scope: str | None = None,
    focus_id: str | None = None,
    limit: int = 20,
) -> list[dict]:
    normalized_focus_id = str(focus_id or "").strip()
    if normalized_focus_id:
        focused_records = _search_event_by_focus_id(normalized_focus_id)
        if focused_records:
            return focused_records[:limit]

    query_terms = _derive_query_terms(query)
    for term in focus_terms or []:
        normalized = str(term or "").strip().lower()
        if normalized and normalized not in query_terms:
            query_terms.append(normalized)
    records = _search_runtime_database(
        query_terms,
        country_scope=country_scope,
        time_scope=time_scope,
        limit=limit,
    )
    if records:
        return _filter_records_by_country_scope(records, country_scope)[:limit]
    if time_scope in {"recent", "latest"}:
        return []
    bootstrap_records = _bootstrap_policy_event_records(
        query_terms,
        country_scope=country_scope,
    )
    return bootstrap_records[:limit]


def _derive_query_terms(query: str) -> list[str]:
    folded = str(query or "").strip().lower()
    raw_terms = (
        folded.replace("？", " ")
        .replace("?", " ")
        .replace("，", " ")
        .replace(",", " ")
        .replace("。", " ")
    )
    terms = [term for term in raw_terms.split() if term]
    for fragment in _extract_domain_keyword_fragments(folded):
        if fragment not in terms:
            terms.append(fragment)
    if folded and folded not in terms:
        terms.append(folded)
    return terms


def _extract_domain_keyword_fragments(text: str) -> list[str]:
    normalized = str(text or "").strip().lower()
    if not normalized:
        return []
    fragments: list[str] = []
    for fragment in _DOMAIN_KEYWORD_FRAGMENTS:
        if fragment in normalized and fragment not in fragments:
            fragments.append(fragment)
    return fragments


def _search_runtime_database(
    query_terms: list[str],
    *,
    country_scope: list[str] | None,
    time_scope: str | None,
    limit: int,
) -> list[dict]:
    country_codes = _country_codes_from_scope(country_scope)
    searchable_terms = _searchable_query_terms(query_terms, country_codes)
    if not searchable_terms and not country_codes:
        return []
    adapter = get_policy_substrate_adapter()

    try:
        rows = adapter.search_policy_events(
            searchable_terms=searchable_terms,
            country_codes=country_codes,
            time_scope=time_scope,
            limit=limit,
        )
    except Exception:
        logger.exception(
            "policy event runtime query failed",
            extra={
                "query_terms": query_terms,
                "country_scope": country_scope or [],
                "time_scope": time_scope or "",
            },
        )
        return []

    normalized = [normalize_event_record(dict(row)) for row in rows]
    records = [
        record
        for record in normalized
        if _record_has_minimum_fields(record) and source_is_event_news(record)
    ]
    records = _supplement_sparse_runtime_records_with_legacy(
        records,
        adapter=adapter,
        country_codes=country_codes,
        time_scope=time_scope,
        limit=limit,
    )
    if records:
        return records
    if not _should_retry_recent_country_lookup(
        query_terms=query_terms,
        searchable_terms=searchable_terms,
        country_codes=country_codes,
        time_scope=time_scope,
    ):
        return []

    try:
        fallback_rows = adapter.list_recent_policy_events_by_countries(
            country_codes=country_codes,
            limit=limit,
        )
    except Exception:
        logger.exception(
            "policy event recent-country fallback query failed",
            extra={
                "query_terms": query_terms,
                "country_scope": country_scope or [],
                "time_scope": time_scope or "",
            },
        )
        return []

    fallback_normalized = [
        record
        for record in (normalize_event_record(dict(row)) for row in fallback_rows)
        if _record_has_minimum_fields(record) and source_is_event_news(record)
    ]
    return _supplement_sparse_runtime_records_with_legacy(
        fallback_normalized,
        adapter=adapter,
        country_codes=country_codes,
        time_scope=time_scope,
        limit=limit,
    )


def _supplement_sparse_runtime_records_with_legacy(
    records: list[dict],
    *,
    adapter: object,
    country_codes: list[str],
    time_scope: str | None,
    limit: int,
) -> list[dict]:
    if len(records) >= 2:
        return records[:limit]
    if time_scope not in {"recent", "latest"}:
        return records[:limit]
    if not country_codes:
        return records[:limit]

    merged: list[dict] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for row in records:
        normalized = normalize_event_record(dict(row))
        if not (_record_has_minimum_fields(normalized) and source_is_event_news(normalized)):
            continue
        key = _policy_event_dedup_key(normalized)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(normalized)

    list_recent_runtime_rows = getattr(adapter, "list_recent_runtime_articles_by_countries", None)
    if callable(list_recent_runtime_rows):
        try:
            runtime_rows = list_recent_runtime_rows(country_codes=country_codes, limit=limit)
        except Exception:
            logger.exception(
                "policy event runtime recent supplement query failed",
                extra={
                    "country_codes": country_codes,
                    "time_scope": time_scope or "",
                    "limit": limit,
                },
            )
            runtime_rows = []

        for row in runtime_rows:
            normalized = normalize_event_record(dict(row))
            if not (
                _record_has_minimum_fields(normalized)
                and source_is_event_news(normalized)
                and _is_vetted_recent_news_record(
                    normalized,
                    country_codes=country_codes,
                    allow_market_intelligence=True,
                    include_body_for_country_match=False,
                )
            ):
                continue
            key = _policy_event_dedup_key(normalized)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(normalized)
            if len(merged) >= limit:
                break

    list_legacy_rows = getattr(adapter, "list_legacy_policy_events_by_countries", None)
    legacy_rows: list[dict] = []
    if callable(list_legacy_rows):
        try:
            legacy_rows = list_legacy_rows(country_codes=country_codes, limit=limit)
        except Exception:
            logger.exception(
                "policy event legacy supplement query failed",
                extra={
                    "country_codes": country_codes,
                    "time_scope": time_scope or "",
                    "limit": limit,
                },
            )

    for row in legacy_rows:
        normalized = normalize_event_record(dict(row))
        if not (
            _record_has_minimum_fields(normalized)
            and source_is_event_news(normalized)
            and _is_vetted_legacy_supplement_record(
                normalized,
                country_codes=country_codes,
                allow_market_intelligence=True,
            )
        ):
            continue
        key = _policy_event_dedup_key(normalized)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(normalized)
        if len(merged) >= limit:
            break

    return merged[:limit]


def _policy_event_dedup_key(record: dict) -> tuple[str, str, str]:
    source_url = str(record.get("source_url") or "").strip().lower().rstrip("/")
    title = str(record.get("title") or "").strip().lower()
    event_id = str(record.get("event_id") or "").strip()
    if source_url:
        return ("url", source_url, title)
    if title:
        return ("title", title, "")
    return ("event", event_id, "")


def _is_vetted_legacy_supplement_record(
    record: dict,
    *,
    country_codes: list[str] | None = None,
    allow_market_intelligence: bool = False,
) -> bool:
    return _is_vetted_recent_news_record(
        record,
        country_codes=country_codes,
        allow_market_intelligence=allow_market_intelligence,
        include_body_for_country_match=True,
    )


def _is_vetted_recent_news_record(
    record: dict,
    *,
    country_codes: list[str] | None = None,
    allow_market_intelligence: bool = False,
    include_body_for_country_match: bool = True,
) -> bool:
    haystack = _recent_news_haystack(record)
    if not haystack:
        return False
    if not _record_has_gambling_signal(record):
        return False
    if country_codes and not _record_matches_country_codes(
        record,
        country_codes,
        include_body=include_body_for_country_match,
    ):
        return False
    if _record_has_policy_signal_for_recent_news(haystack):
        return True
    return allow_market_intelligence and _record_has_market_intelligence_signal(haystack)


def _recent_news_haystack(record: dict) -> str:
    haystack = " ".join(
        str(record.get(field) or "").strip().lower()
        for field in ("title", "summary", "article_title", "article_text", "source_url", "source_name")
    )
    return haystack


def _record_has_gambling_signal(record: dict) -> bool:
    haystack = " ".join(
        str(record.get(field) or "").strip().lower()
        for field in ("title", "article_title", "article_text", "source_url", "source_name")
    )
    return any(fragment in haystack for fragment in _SUPPLEMENT_GAMBLING_HINTS)


def _record_has_policy_signal_for_recent_news(haystack: str) -> bool:
    return any(fragment in haystack for fragment in _SUPPLEMENT_POLICY_HINTS)


def _record_has_market_intelligence_signal(haystack: str) -> bool:
    return any(fragment in haystack for fragment in _MARKET_INTELLIGENCE_HINTS)


def _record_matches_country_codes(
    record: dict,
    country_codes: list[str],
    *,
    include_body: bool,
) -> bool:
    fields = ["title", "article_title", "source_url", "source_name"]
    if include_body:
        fields.extend(["summary", "article_text"])
    haystack = " ".join(str(record.get(field) or "").strip().lower() for field in fields)
    for country_code in country_codes:
        if any(hint in haystack for hint in _COUNTRY_CONTENT_HINTS.get(country_code, ())):
            return True
    return False


def _search_event_by_focus_id(focus_id: str) -> list[dict]:
    focused_records = _search_runtime_event_by_focus_id(focus_id)
    if focused_records:
        return focused_records
    focused_runtime_articles = _search_runtime_article_by_focus_id(focus_id)
    if focused_runtime_articles:
        return focused_runtime_articles
    return _search_legacy_event_by_focus_id(focus_id)


def _search_runtime_event_by_focus_id(focus_id: str) -> list[dict]:
    try:
        rows = get_policy_substrate_adapter().get_policy_event_by_focus_id(focus_id)
    except Exception:
        logger.exception(
            "policy event focus-id query failed",
            extra={"focus_id": focus_id},
        )
        return []

    normalized = [normalize_event_record(dict(row)) for row in rows]
    return [
        record
        for record in normalized
        if _record_has_minimum_fields(record) and source_is_event_news(record)
    ]


def _search_runtime_article_by_focus_id(focus_id: str) -> list[dict]:
    adapter = get_policy_substrate_adapter()
    get_runtime_article = getattr(adapter, "get_runtime_article_by_focus_id", None)
    if not callable(get_runtime_article):
        return []
    try:
        rows = get_runtime_article(focus_id)
    except Exception:
        logger.exception(
            "runtime article focus-id query failed",
            extra={"focus_id": focus_id},
        )
        return []

    normalized = [normalize_event_record(dict(row)) for row in rows]
    return [
        record
        for record in normalized
        if _record_has_minimum_fields(record) and source_is_event_news(record)
    ]


def _search_legacy_event_by_focus_id(focus_id: str) -> list[dict]:
    adapter = get_policy_substrate_adapter()
    get_legacy_row = getattr(adapter, "get_legacy_policy_event_by_focus_id", None)
    if not callable(get_legacy_row):
        return []
    try:
        rows = get_legacy_row(focus_id)
    except Exception:
        logger.exception(
            "policy event legacy focus-id query failed",
            extra={"focus_id": focus_id},
        )
        return []

    normalized = [normalize_event_record(dict(row)) for row in rows]
    return [
        record
        for record in normalized
        if (
            _record_has_minimum_fields(record)
            and source_is_event_news(record)
            and _is_vetted_legacy_supplement_record(record, allow_market_intelligence=True)
        )
    ]


def _record_has_minimum_fields(record: dict) -> bool:
    return all(
        (
            record.get("event_id"),
            record.get("title"),
            record.get("summary"),
            record.get("source_url"),
        )
    )


def _bootstrap_policy_event_records(
    query_terms: list[str],
    *,
    country_scope: list[str] | None = None,
) -> list[dict]:
    if not _AGENT_DEFAULT_SOURCE_SEED.exists():
        return []

    try:
        seed_records = json.loads(_AGENT_DEFAULT_SOURCE_SEED.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    country_code = _country_code_from_scope(country_scope) or _country_code_from_query_terms(query_terms)
    relevant_records = []
    for seed in seed_records:
        record_country = str(seed.get("country") or "").strip().upper()
        if country_code and record_country != country_code:
            continue
        crawl_config = seed.get("crawl_config") or {}
        source_kind = str(crawl_config.get("source_kind") or "").strip()
        institution_role = str(crawl_config.get("institution_role") or "").strip()
        if source_kind not in {"official_regulator", "government_body"} and institution_role not in {
            "regulator",
            "tax_authority",
            "central_bank",
        }:
            continue
        relevant_records.append(
            normalize_event_record(
                {
                    "event_id": f"bootstrap-{record_country.lower()}-{len(relevant_records) + 1}",
                    "country": record_country,
                    "title": f"{seed.get('name', '').strip()} 最新监管来源更新",
                    "summary": _build_bootstrap_summary(record_country, seed),
                    "source_url": str(seed.get("base_url") or "").strip(),
                    "source_name": str(seed.get("name") or "").strip(),
                    "source_tier": str(seed.get("source_tier") or "").strip(),
                    "article_title": f"{seed.get('name', '').strip()} source bootstrap",
                }
            )
        )
    return [
        record
        for record in relevant_records
        if _record_has_minimum_fields(record) and source_is_event_news(record)
    ]


def _country_code_from_scope(country_scope: list[str] | None) -> str:
    country_codes = _country_codes_from_scope(country_scope)
    return country_codes[0] if country_codes else ""


def _country_codes_from_scope(country_scope: list[str] | None) -> list[str]:
    if not country_scope:
        return []
    country_codes: list[str] = []
    for country in country_scope:
        raw = str(country or "").strip()
        normalized = raw.upper()
        if normalized in _COUNTRY_NAME_MAP and normalized not in country_codes:
            country_codes.append(normalized)
            continue
        folded = raw.casefold()
        for country_code, hints in _QUERY_COUNTRY_HINTS.items():
            if folded in {hint.casefold() for hint in hints} and country_code not in country_codes:
                country_codes.append(country_code)
                break
    return country_codes


def _filter_records_by_country_scope(records: list[dict], country_scope: list[str] | None) -> list[dict]:
    country_codes = set(_country_codes_from_scope(country_scope))
    if not country_codes:
        return records
    return [
        record
        for record in records
        if str(record.get("country") or "").strip().upper() in country_codes
    ]


def _country_code_from_query_terms(query_terms: list[str]) -> str:
    joined = " ".join(query_terms)
    for country_code, hints in _QUERY_COUNTRY_HINTS.items():
        if any(hint in joined for hint in hints):
            return country_code
    return ""


def _searchable_query_terms(query_terms: list[str], country_codes: list[str]) -> list[str]:
    blocked_terms = {
        "最新",
        "最近",
        "新闻",
        "最新新闻",
        "briefing",
        "latest",
        "recent",
        "news",
        "policy",
        "event",
        "events",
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
        "根据",
        "可以",
        "归纳",
        "归纳出",
        "知识",
        "结论",
        "知识结论",
        "认知",
        "认知提炼",
        "提炼",
        "说明",
        "说明了什么",
        "趋势",
        "这个",
        "这条",
        "一下",
        "一个",
        "给我",
        "做个",
        "请",
        "请根据",
        "的",
        "公开事件",
        "公开政策事件",
        "政策更新",
        "事实",
        "事实点",
        "核心事实",
        "核心信息",
        "关键事实",
        "factual",
        "answer",
        "核心是",
    }
    blocked_fragments = set(blocked_terms)
    blocked_fragments.update(_COUNTRY_NAME_MAP[country_code].casefold() for country_code in country_codes)
    for country_code in country_codes:
        blocked_fragments.update(_QUERY_COUNTRY_HINTS.get(country_code, ()))
    normalized_terms: list[str] = []
    for term in query_terms:
        candidate = str(term or "").strip().lower()
        if not candidate or candidate in blocked_terms:
            continue
        reduced = candidate
        for fragment in blocked_fragments:
            if fragment:
                reduced = reduced.replace(fragment, "")
        reduced = reduced.strip(" ，,。、：:；;（）()[]【】")
        if not reduced:
            continue
        if reduced in blocked_terms:
            continue
        if len(candidate) >= 8 and len(reduced) >= 4:
            continue
        if len(reduced) <= 3 and not any("\u4e00" <= char <= "\u9fff" for char in reduced):
            continue
        if len(reduced) == 1:
            continue
        if len(reduced) <= 3 and any(fragment in reduced for fragment in ("里", "能", "出")):
            continue
        if reduced in normalized_terms:
            continue
        normalized_terms.append(reduced)
    return normalized_terms


def _uses_generic_recent_fallback_terms(searchable_terms: list[str]) -> bool:
    if not searchable_terms:
        return False
    return all(term in _GENERIC_RECENT_FALLBACK_TERMS for term in searchable_terms)


def _should_retry_recent_country_lookup(
    *,
    query_terms: list[str],
    searchable_terms: list[str],
    country_codes: list[str],
    time_scope: str | None,
) -> bool:
    if time_scope not in {"recent", "latest"}:
        return False
    if not country_codes:
        return False
    return _is_generic_recent_query(query_terms)


def _is_generic_recent_query(query_terms: list[str]) -> bool:
    if not query_terms:
        return False

    joined = " ".join(
        str(term or "").strip().lower() for term in query_terms if str(term or "").strip()
    )
    if not joined:
        return False

    specific_signals = (
        "这条",
        "该条",
        "此事",
        "核心事实",
        "核心信息",
        "知识结论",
        "影响",
        "法案",
        "具体",
        "归纳",
        "总结",
        "是什么",
        "怎么",
        "为何",
        "为什么",
    )
    if any(signal in joined for signal in specific_signals):
        return False

    generic_signals = (
        "最近",
        "最新",
        "新闻",
        "动态",
        "监管",
        "合规",
        "认知提炼",
        "提炼",
    )
    return any(signal in joined for signal in generic_signals)


def _build_bootstrap_summary(country_code: str, seed: dict) -> str:
    country_name = _COUNTRY_NAME_MAP.get(country_code, country_code)
    crawl_config = seed.get("crawl_config") or {}
    source_kind = str(crawl_config.get("source_kind") or "").strip()
    institution_role = str(crawl_config.get("institution_role") or "").strip()
    if source_kind == "official_regulator" or institution_role == "regulator":
        return f"{country_name}监管来源 {seed.get('name', '').strip()} 已纳入 runtime 只读证据候选。"
    if institution_role in {"tax_authority", "central_bank"}:
        return f"{country_name}税务或金融监管来源 {seed.get('name', '').strip()} 已纳入 runtime 只读证据候选。"
    return f"{country_name}政府政策来源 {seed.get('name', '').strip()} 已纳入 runtime 只读证据候选。"
