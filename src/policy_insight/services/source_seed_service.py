from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from policy_insight.domain.enums import CountryCode
from policy_insight.schemas.source import SourceCreate
from policy_insight.services.source_service import upsert_source


@dataclass(slots=True)
class SourceSeedResult:
    created_count: int
    updated_count: int
    unchanged_count: int
    source_ids: list[str]


def _seed_file_path() -> Path:
    return Path(__file__).resolve().parents[1] / "bootstrap" / "default_sources.json"


def load_default_source_seed() -> list[SourceCreate]:
    raw = json.loads(_seed_file_path().read_text(encoding="utf-8"))
    return [SourceCreate.model_validate(item) for item in raw]


def tracked_country_role_matrix(
    seeds: list[SourceCreate] | None = None,
) -> dict[CountryCode, dict[str, int]]:
    effective_seeds = load_default_source_seed() if seeds is None else seeds
    tracked_countries = (CountryCode.NG, CountryCode.KE, CountryCode.TZ, CountryCode.UG)
    matrix = {
        country: {
            "regulator": 0,
            "government_or_legislature": 0,
            "tax_or_finance": 0,
            "credible_media": 0,
        }
        for country in tracked_countries
    }

    for seed in effective_seeds:
        if seed.country not in matrix:
            continue

        source_kind = seed.crawl_config.get("source_kind")
        institution_role = seed.crawl_config.get("institution_role")
        country_bucket = matrix[seed.country]

        if source_kind == "official_regulator" or institution_role == "regulator":
            country_bucket["regulator"] += 1
        if source_kind == "government_body" and institution_role not in {
            "tax_authority",
            "central_bank",
        }:
            country_bucket["government_or_legislature"] += 1
        if institution_role in {"tax_authority", "central_bank"}:
            country_bucket["tax_or_finance"] += 1
        if source_kind in {"general_news", "industry_media"} and institution_role in {
            "news_media",
            "trade_publication",
        }:
            country_bucket["credible_media"] += 1

    return matrix


def seed_default_sources(session: Session, *, force_update: bool = False) -> SourceSeedResult:
    created_count = 0
    updated_count = 0
    unchanged_count = 0
    source_ids: list[str] = []

    for source_payload in load_default_source_seed():
        source, created, updated = upsert_source(
            session,
            source_payload,
            overwrite_existing=force_update,
        )
        source_ids.append(str(source.id))
        if created:
            created_count += 1
        elif updated:
            updated_count += 1
        else:
            unchanged_count += 1

    session.commit()
    return SourceSeedResult(
        created_count=created_count,
        updated_count=updated_count,
        unchanged_count=unchanged_count,
        source_ids=source_ids,
    )
