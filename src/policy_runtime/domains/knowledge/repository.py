from __future__ import annotations

from policy_runtime.infrastructure.adapters import get_policy_substrate_adapter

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
_QUERY_TOPIC_HINTS = {
    "license_change": ("牌照", "license", "licensing"),
    "tax_change": ("税", "tax"),
    "regulatory_change": ("监管", "regulatory", "regulator"),
}


def normalize_knowledge_record(record: dict) -> dict:
    normalized = {
        "knowledge_id": str(record.get("knowledge_id") or "").strip(),
        "country": str(record.get("country") or "").strip().upper(),
        "topic": str(record.get("topic") or "").strip(),
        "current_value": str(record.get("current_value") or "").strip(),
        "value_type": str(record.get("value_type") or "").strip().lower(),
    }
    optional_fields = (
        "effective_date",
        "source_event_id",
        "source_url",
        "source_name",
        "event_title",
        "summary",
    )
    for field in optional_fields:
        if field in record and record.get(field) is not None:
            normalized[field] = str(record.get(field) or "").strip()
    return normalized


def search_knowledge_entries(query: str, *, limit: int = 10) -> list[dict]:
    query_terms = _derive_query_terms(query)
    records = _search_runtime_database(query_terms, limit=limit)
    return [_with_display_country(record) for record in records[:limit]]


def list_confirmed_knowledge_by_event_ids(
    source_event_ids: list[str],
    *,
    limit: int = 10,
) -> list[dict]:
    normalized_ids = [str(event_id).strip() for event_id in source_event_ids if str(event_id).strip()]
    if not normalized_ids:
        return []

    try:
        rows = get_policy_substrate_adapter().list_confirmed_knowledge_by_event_ids(
            source_event_ids=normalized_ids,
            limit=limit,
        )
    except Exception:
        return []

    normalized = [normalize_knowledge_record(dict(row)) for row in rows]
    return [_with_display_country(record) for record in normalized if _record_has_minimum_fields(record)]


def _derive_query_terms(query: str) -> list[str]:
    folded = str(query or "").strip().lower()
    raw_terms = (
        folded.replace("？", " ")
        .replace("?", " ")
        .replace("，", " ")
        .replace(",", " ")
        .replace("。", " ")
    )
    return [term for term in raw_terms.split() if term]


def _search_runtime_database(query_terms: list[str], *, limit: int) -> list[dict]:
    if not query_terms:
        return []

    country_code = _country_code_from_query_terms(query_terms)
    topic_prefixes = _topic_prefixes_from_query_terms(query_terms)

    try:
        rows = get_policy_substrate_adapter().search_knowledge_entries(
            query_terms=query_terms,
            country_code=country_code,
            topic_prefixes=topic_prefixes,
            limit=limit,
        )
    except Exception:
        return []

    normalized = [normalize_knowledge_record(dict(row)) for row in rows]
    return [record for record in normalized if _record_has_minimum_fields(record)]


def _record_has_minimum_fields(record: dict) -> bool:
    return all(
        (
            record.get("knowledge_id"),
            record.get("country"),
            record.get("topic"),
            record.get("current_value"),
        )
    )


def _country_code_from_query_terms(query_terms: list[str]) -> str:
    joined = " ".join(query_terms)
    for country_code, hints in _QUERY_COUNTRY_HINTS.items():
        if any(hint in joined for hint in hints):
            return country_code
    return ""


def _topic_prefixes_from_query_terms(query_terms: list[str]) -> list[str]:
    joined = " ".join(query_terms)
    prefixes = [
        topic_prefix
        for topic_prefix, hints in _QUERY_TOPIC_HINTS.items()
        if any(hint in joined for hint in hints)
    ]
    return prefixes


def _with_display_country(record: dict) -> dict:
    normalized = dict(record)
    country = str(normalized.get("country") or "").strip().upper()
    normalized["country"] = _COUNTRY_NAME_MAP.get(country, country)
    return normalized
