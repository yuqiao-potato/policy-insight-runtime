from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.domain.enums import CountryCode, SourceTier
from policy_insight.models.source import Source


def _hostname(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlparse(str(value).strip())
    host = parsed.netloc or parsed.path
    normalized = host.lower().strip()
    if normalized.startswith("www."):
        normalized = normalized[4:]
    return normalized or None


def _entrypoint_urls(source: Source) -> list[str]:
    config = dict(source.crawl_config or {})
    values: list[str] = []
    entrypoint = config.get("entrypoint_url")
    if isinstance(entrypoint, str) and entrypoint.strip():
        values.append(entrypoint.strip())
    for key in ("list_page_urls", "article_urls", "pdf_urls"):
        raw_values = config.get(key)
        if not isinstance(raw_values, list):
            continue
        for item in raw_values:
            if isinstance(item, str) and item.strip():
                values.append(item.strip())
    seen: list[str] = []
    for item in values:
        if item not in seen:
            seen.append(item)
    return seen


@dataclass(slots=True)
class SourceCoverageCountryRow:
    country: str
    total_sources: int
    active_sources: int
    official_sources: int
    active_official_sources: int
    media_sources: int
    regulator_sources: int
    government_sources: int
    tax_sources: int
    fallback_sources: int
    missing_official_coverage: bool
    misconfigured_sources: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceCoverageIssueRow:
    source_id: str
    source_name: str
    country: str | None
    severity: str
    issue_type: str
    message: str
    base_url: str
    entrypoint_urls: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SourceCoverageDiagnostics:
    generated_count: int
    countries: list[SourceCoverageCountryRow]
    issues: list[SourceCoverageIssueRow]

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_count": self.generated_count,
            "countries": [item.to_dict() for item in self.countries],
            "issues": [item.to_dict() for item in self.issues],
        }


def get_source_coverage_diagnostics(session: Session) -> SourceCoverageDiagnostics:
    sources = list(
        session.scalars(
            sa.select(Source).order_by(Source.country.asc().nullslast(), Source.name.asc())
        ).all()
    )
    issues: list[SourceCoverageIssueRow] = []
    countries: list[SourceCoverageCountryRow] = []

    for country in CountryCode:
        country_sources = [item for item in sources if item.country == country]
        official_sources = [item for item in country_sources if item.source_tier == SourceTier.T1]
        media_sources = [item for item in country_sources if item.source_tier != SourceTier.T1]
        active_sources = [item for item in country_sources if bool(item.is_active)]
        active_official_sources = [item for item in official_sources if bool(item.is_active)]
        regulator_sources = 0
        government_sources = 0
        tax_sources = 0
        fallback_sources = 0
        misconfigured_count = 0

        for source in country_sources:
            crawl_config = dict(source.crawl_config or {})
            source_kind = str(crawl_config.get("source_kind") or "").strip().lower()
            institution_role = str(crawl_config.get("institution_role") or "").strip().lower()
            if bool(source.is_active):
                if source_kind == "official_regulator" or institution_role == "regulator":
                    regulator_sources += 1
                if source_kind == "government_body" and institution_role not in {
                    "tax_authority",
                    "central_bank",
                }:
                    government_sources += 1
                if institution_role in {"tax_authority", "central_bank"}:
                    tax_sources += 1
                if source_kind in {"general_news", "industry_media", "aggregator"}:
                    fallback_sources += 1
            base_host = _hostname(source.base_url)
            entrypoints = _entrypoint_urls(source)
            mismatched_hosts = []
            for item in entrypoints:
                entry_host = _hostname(item)
                if base_host and entry_host and base_host != entry_host:
                    mismatched_hosts.append(entry_host)
            if mismatched_hosts:
                misconfigured_count += 1
                issues.append(
                    SourceCoverageIssueRow(
                        source_id=str(source.id),
                        source_name=source.name,
                        country=country.value,
                        severity="high" if source.source_tier == SourceTier.T1 else "medium",
                        issue_type="host_mismatch",
                        message=(
                            f"base_url host={base_host} 与 crawl 入口 host="
                            f"{','.join(mismatched_hosts)} 不一致"
                        ),
                        base_url=str(source.base_url),
                        entrypoint_urls=entrypoints,
                    )
                )

        if not active_official_sources:
            issues.append(
                SourceCoverageIssueRow(
                    source_id="",
                    source_name=f"{country.value} official coverage",
                    country=country.value,
                    severity="critical",
                    issue_type="missing_active_official_source",
                    message="该国家没有启用中的 T1 官方来源，无法满足官网主监控目标。",
                    base_url="",
                    entrypoint_urls=[],
                )
            )

        countries.append(
            SourceCoverageCountryRow(
                country=country.value,
                total_sources=len(country_sources),
                active_sources=len(active_sources),
                official_sources=len(official_sources),
                active_official_sources=len(active_official_sources),
                media_sources=len(media_sources),
                regulator_sources=regulator_sources,
                government_sources=government_sources,
                tax_sources=tax_sources,
                fallback_sources=fallback_sources,
                missing_official_coverage=not bool(active_official_sources),
                misconfigured_sources=misconfigured_count,
            )
        )

    return SourceCoverageDiagnostics(
        generated_count=len(sources),
        countries=countries,
        issues=issues,
    )
