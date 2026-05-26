from policy_runtime.domains.policy_events.repository import search_policy_events

_COUNTRY_DISPLAY_NAMES = {
    "KE": "肯尼亚",
    "NG": "尼日利亚",
    "TZ": "坦桑尼亚",
    "UG": "乌干达",
}


def derive_query_terms(query: str) -> list[str]:
    folded = str(query or "").strip().lower()
    normalized = (
        folded.replace("？", " ")
        .replace("?", " ")
        .replace("，", " ")
        .replace(",", " ")
        .replace("。", " ")
    )
    terms = [term for term in normalized.split() if term]
    if folded and folded not in terms:
        terms.append(folded)
    return terms


def retrieve_candidate_events(
    query: str,
    *,
    focus_terms: list[str] | None = None,
    country_scope: list[str] | None = None,
    time_scope: str | None = None,
    focus_id: str | None = None,
    policy_subtype: str | None = None,
) -> list[dict]:
    _ = derive_query_terms(query)
    _ = policy_subtype
    records = search_policy_events(
        query,
        focus_terms=focus_terms,
        country_scope=country_scope,
        time_scope=time_scope,
        focus_id=focus_id,
    )
    return [_with_display_country(record) for record in records]


def _with_display_country(record: dict) -> dict:
    normalized = dict(record)
    country = str(normalized.get("country") or "").strip().upper()
    normalized["country"] = _COUNTRY_DISPLAY_NAMES.get(country, country)
    return normalized
