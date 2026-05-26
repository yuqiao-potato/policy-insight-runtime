from __future__ import annotations

from functools import lru_cache
_TRACKED_COUNTRIES = ("NG", "KE", "TZ", "UG")

from policy_insight.services.source_seed_service import (  # type: ignore[import-not-found]
    load_default_source_seed,
    tracked_country_role_matrix,
)


def normalize_inventory_record(record: dict) -> dict:
    crawl_config = record.get("crawl_config")
    if not isinstance(crawl_config, dict):
        crawl_config = {}
    return {
        "name": str(record.get("name") or "").strip(),
        "country": str(record.get("country") or "").strip().upper(),
        "source_tier": str(record.get("source_tier") or "").strip(),
        "source_kind": str(crawl_config.get("source_kind") or "").strip().lower(),
        "institution_role": str(crawl_config.get("institution_role") or "").strip().lower(),
    }


@lru_cache(maxsize=1)
def _load_default_inventory_records() -> tuple[dict, ...]:
    return tuple(
        normalize_inventory_record(seed.model_dump(mode="python"))
        for seed in load_default_source_seed()
    )


def _record_bucket(record: dict) -> str | None:
    source_kind = record["source_kind"]
    institution_role = record["institution_role"]
    if source_kind == "official_regulator" or institution_role == "regulator":
        return "regulator"
    if source_kind == "government_body" and institution_role not in {
        "tax_authority",
        "central_bank",
    }:
        return "government_or_legislature"
    if institution_role in {"tax_authority", "central_bank"}:
        return "tax_or_finance"
    if source_kind in {"general_news", "industry_media"} and institution_role in {
        "news_media",
        "trade_publication",
    }:
        return "credible_media"
    return None


def list_regulator_sources_by_country(country: str) -> list[dict]:
    normalized_country = str(country or "").strip().upper()
    return [
        record
        for record in _load_default_inventory_records()
        if record["country"] == normalized_country
        and (
            record["source_kind"] == "official_regulator"
            or record["institution_role"] == "regulator"
        )
    ]


def list_media_sources_by_country(country: str) -> list[dict]:
    normalized_country = str(country or "").strip().upper()
    return [
        record
        for record in _load_default_inventory_records()
        if record["country"] == normalized_country
        and _record_bucket(record) == "credible_media"
    ]


def list_government_sources_by_country(country: str) -> list[dict]:
    normalized_country = str(country or "").strip().upper()
    return [
        record
        for record in _load_default_inventory_records()
        if record["country"] == normalized_country
        and _record_bucket(record) == "government_or_legislature"
    ]


def list_tax_finance_sources_by_country(country: str) -> list[dict]:
    normalized_country = str(country or "").strip().upper()
    return [
        record
        for record in _load_default_inventory_records()
        if record["country"] == normalized_country
        and _record_bucket(record) == "tax_or_finance"
    ]


def get_inventory_source_type_overview() -> dict[str, int]:
    overview = {
        "regulator": 0,
        "government_or_legislature": 0,
        "tax_or_finance": 0,
        "credible_media": 0,
    }
    matrix = tracked_country_role_matrix()
    for country in _TRACKED_COUNTRIES:
        bucket_counts = matrix.get(country)
        if bucket_counts is None:
            continue
        for bucket in overview:
            overview[bucket] += int(bucket_counts.get(bucket, 0))
    return overview
