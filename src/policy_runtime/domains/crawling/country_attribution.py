from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_runtime.infrastructure.db.models import (
    RuntimeArticleModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)

_COUNTRY_PRIORITY = ("NG", "KE", "TZ", "UG")
_COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "NG": (
        "nigeria",
        "nigerian",
        "尼日利亚",
        "lagos",
        "abuja",
        "tinubu",
        "fsgrn",
        "lagos state lotteries and gaming authority",
        "fct lottery regulatory office",
    ),
    "KE": (
        "kenya",
        "kenyan",
        "肯尼亚",
        "nairobi",
        "bclb",
        "betting control and licensing board",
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


def infer_country_hints(
    *,
    source_country: str,
    title: str,
    clean_text: str,
    url: str,
    crawl_metadata: Mapping[str, Any] | None = None,
) -> list[str]:
    normalized_source_country = _normalize_country_code(source_country)
    scores = {code: 0 for code in _COUNTRY_PRIORITY}
    if normalized_source_country is not None:
        scores[normalized_source_country] += 6

    title_haystack = str(title or "").casefold()
    text_haystack = str(clean_text or "").casefold()
    url_haystack = str(url or "").casefold()
    source_country_terms = _source_country_terms(
        source_country=normalized_source_country,
        crawl_metadata=crawl_metadata or {},
    )

    for country_code in _COUNTRY_PRIORITY:
        aliases = list(_COUNTRY_ALIASES[country_code])
        if country_code == normalized_source_country:
            aliases.extend(source_country_terms)
        for alias in aliases:
            normalized_alias = str(alias or "").strip().casefold()
            if not normalized_alias:
                continue
            if normalized_alias in title_haystack:
                scores[country_code] += 4
            if normalized_alias in text_haystack:
                scores[country_code] += 2
            if normalized_alias in url_haystack:
                scores[country_code] += 1

    ranked = sorted(
        (
            (country_code, score)
            for country_code, score in scores.items()
            if score > 0
        ),
        key=lambda item: (-item[1], _COUNTRY_PRIORITY.index(item[0])),
    )
    return [country_code for country_code, _ in ranked]


def backfill_runtime_article_country_hints(
    session: Session,
    *,
    limit: int | None = None,
) -> dict[str, object]:
    query = (
        sa.select(
            RuntimeArticleModel,
            RuntimeSourceModel.country.label("source_country"),
            RuntimeSourceModel.crawl_config_json.label("crawl_config_json"),
            RuntimeRawContentModel.canonical_url.label("canonical_url"),
        )
        .select_from(RuntimeArticleModel)
        .join(RuntimeRawContentModel, RuntimeRawContentModel.id == RuntimeArticleModel.raw_content_id)
        .join(RuntimeSourceModel, RuntimeSourceModel.id == RuntimeArticleModel.source_id)
        .order_by(RuntimeArticleModel.created_at.desc(), RuntimeArticleModel.id.desc())
    )
    if limit is not None and limit > 0:
        query = query.limit(limit)

    updated = 0
    primary_country_counts: Counter[str] = Counter()

    for article, source_country, crawl_config_json, canonical_url in session.execute(query).all():
        hints = infer_country_hints(
            source_country=str(source_country or ""),
            title=article.title,
            clean_text=article.clean_text,
            url=str(canonical_url or ""),
            crawl_metadata=_load_json_mapping(crawl_config_json),
        )
        serialized_hints = json.dumps(hints, ensure_ascii=True)
        if article.country_hints_json != serialized_hints:
            article.country_hints_json = serialized_hints
            article.updated_at = datetime.now(UTC)
            updated += 1
        primary_country_counts[hints[0] if hints else "UNSPECIFIED"] += 1

    return {
        "scanned": sum(primary_country_counts.values()),
        "updated": updated,
        "article_by_primary_country": dict(primary_country_counts),
    }


def _normalize_country_code(value: str) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    upper = raw.upper()
    if upper in _COUNTRY_ALIASES:
        return upper
    lowered = raw.casefold()
    for country_code, aliases in _COUNTRY_ALIASES.items():
        if lowered in {alias.casefold() for alias in aliases}:
            return country_code
    return None


def _source_country_terms(
    *,
    source_country: str | None,
    crawl_metadata: Mapping[str, Any],
) -> list[str]:
    if source_country is None:
        return []
    value = crawl_metadata.get("country_terms")
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _load_json_mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, str):
        return {}
    try:
        payload = json.loads(value or "{}")
    except json.JSONDecodeError:
        return {}
    if isinstance(payload, dict):
        return payload
    return {}
