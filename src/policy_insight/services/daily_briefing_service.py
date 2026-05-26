from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Any

from policy_insight.core.config import Settings, get_settings
from policy_insight.domain.enums import CountryCode

COUNTRY_LABELS = {
    CountryCode.NG.value: "尼日利亚",
    CountryCode.KE.value: "肯尼亚",
    CountryCode.TZ.value: "坦桑尼亚",
    CountryCode.UG.value: "乌干达",
}
IMPACT_PRIORITY = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
}
EMPTY_BRIEFING_TITLE = "博彩洞察日报"
EMPTY_BRIEFING_OVERVIEW = "今日无高置信新增动态。"


@dataclass(slots=True)
class CountryCoverageSummary:
    country: str
    regulator_count: int
    government_count: int
    tax_count: int
    media_count: int
    fallback_count: int


@dataclass(slots=True)
class CountryDailyBriefing:
    country: str
    country_label: str
    confidence: str
    confidence_reason: str | None
    key_change: str
    why_it_matters: str
    business_impact: str
    next_watchpoints: list[str]
    items: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DailyBriefing:
    title: str
    overview: str
    focus_countries: list[str]
    watch_countries: list[str]
    countries: list[CountryDailyBriefing]
    is_empty: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "overview": self.overview,
            "focus_countries": list(self.focus_countries),
            "watch_countries": list(self.watch_countries),
            "countries": [country.to_dict() for country in self.countries],
            "is_empty": self.is_empty,
        }


def build_daily_briefing(
    *,
    items: list[dict[str, Any]],
    coverage: dict[str, CountryCoverageSummary],
    settings: Settings | None = None,
) -> DailyBriefing:
    resolved_settings = settings or get_settings()
    grouped_items = _group_items_by_country(items)
    if not grouped_items:
        return DailyBriefing(
            title=EMPTY_BRIEFING_TITLE,
            overview=EMPTY_BRIEFING_OVERVIEW,
            focus_countries=[],
            watch_countries=[],
            countries=[],
            is_empty=True,
        )

    normalized_coverage = _normalize_coverage(coverage)
    country_briefings = [
        _build_country_briefing(
            country=country,
            items=country_items,
            coverage=normalized_coverage.get(country),
            settings=resolved_settings,
        )
        for country, country_items in grouped_items
    ]
    focus_limit = _normalize_limit(
        resolved_settings.daily_briefing_focus_country_limit,
        fallback=2,
        minimum=0,
    )
    focus_countries = [
        country.country
        for country in country_briefings
        if country.confidence in {"high", "medium"}
    ][:focus_limit]
    watch_candidates = [
        country.country for country in country_briefings if country.country not in focus_countries
    ]
    watch_limit = _normalize_limit(
        resolved_settings.daily_briefing_watch_country_limit,
        fallback=3,
        minimum=0,
    )
    watch_countries = watch_candidates[:watch_limit]
    return DailyBriefing(
        title=EMPTY_BRIEFING_TITLE,
        overview=_build_overview(country_briefings),
        focus_countries=focus_countries,
        watch_countries=watch_countries,
        countries=country_briefings,
        is_empty=False,
    )


def _group_items_by_country(
    items: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ordered_countries: list[str] = []
    for item in items:
        country = _normalize_country(item.get("country"))
        if country is None:
            continue
        if country not in grouped:
            ordered_countries.append(country)
        grouped[country].append(dict(item))
    return [(country, grouped[country]) for country in ordered_countries]


def _normalize_coverage(
    coverage: dict[str, CountryCoverageSummary],
) -> dict[str, CountryCoverageSummary]:
    normalized: dict[str, CountryCoverageSummary] = {}
    for key, summary in coverage.items():
        country = _normalize_country(summary.country) or _normalize_country(key)
        if country is None:
            continue
        normalized[country] = CountryCoverageSummary(
            country=country,
            regulator_count=summary.regulator_count,
            government_count=summary.government_count,
            tax_count=summary.tax_count,
            media_count=summary.media_count,
            fallback_count=summary.fallback_count,
        )
    return normalized


def _build_country_briefing(
    *,
    country: str,
    items: list[dict[str, Any]],
    coverage: CountryCoverageSummary | None,
    settings: Settings,
) -> CountryDailyBriefing:
    item_limit = max(1, int(settings.daily_briefing_items_per_country))
    selected_items = sorted(items, key=_item_sort_key)[:item_limit]
    confidence, confidence_reason = _classify_confidence(coverage=coverage, settings=settings)
    lead_item = selected_items[0]
    titles = [str(item.get("title") or "").strip() for item in selected_items if item.get("title")]
    key_change = "；".join(titles) if titles else "暂无可提炼标题。"
    country_label = COUNTRY_LABELS.get(country, country)
    why_it_matters = (
        f"{country_label} 当日出现 {len(items)} 条相关信号，"
        "需结合监管原文和后续执行口径判断是否形成实质政策变化。"
    )
    business_impact = _build_business_impact(
        country_label=country_label,
        impact=str(lead_item.get("impact") or "low"),
    )
    next_watchpoints = _build_watchpoints(selected_items)
    return CountryDailyBriefing(
        country=country,
        country_label=country_label,
        confidence=confidence,
        confidence_reason=confidence_reason,
        key_change=key_change,
        why_it_matters=why_it_matters,
        business_impact=business_impact,
        next_watchpoints=next_watchpoints,
        items=selected_items,
    )


def _classify_confidence(
    *,
    coverage: CountryCoverageSummary | None,
    settings: Settings,
) -> tuple[str, str | None]:
    if coverage is None:
        return "coverage_insufficient", "缺少来源覆盖统计，暂不输出高置信判断。"

    if settings.daily_briefing_require_regulator_source and coverage.regulator_count <= 0:
        return "coverage_insufficient", "缺少监管机构来源，无法满足日报高置信门槛。"

    official_support = coverage.government_count + coverage.tax_count
    if official_support >= 2 and coverage.media_count >= 1:
        return "high", None
    if official_support >= 1 and coverage.media_count >= 1:
        return "medium", "已有部分官方与媒体交叉验证，仍需补强监管侧上下文。"
    return "coverage_insufficient", "官方或媒体交叉验证不足，建议继续观察。"


def _build_business_impact(*, country_label: str, impact: str) -> str:
    normalized_impact = str(impact).strip().lower()
    if normalized_impact in {"critical", "high"}:
        return f"{country_label} 运营、合规与商业节奏可能需要尽快调整。"
    if normalized_impact == "medium":
        return f"{country_label} 团队应评估中短期合规排期与对外沟通安排。"
    return f"{country_label} 暂以观察为主，但需要保留后续升级响应窗口。"


def _build_watchpoints(items: list[dict[str, Any]]) -> list[str]:
    watchpoints = [
        f"跟进《{title}》是否出现正式文本或生效日期。"
        for title in (
            str(item.get("title") or "").strip() for item in items if item.get("title")
        )
    ]
    return watchpoints or ["继续跟进监管原文、配套指引与执行时间表。"]


def _build_overview(countries: list[CountryDailyBriefing]) -> str:
    high_confidence = [
        country.country_label for country in countries if country.confidence == "high"
    ]
    if high_confidence:
        joined = "、".join(high_confidence)
        return f"今日重点关注 {joined} 的高置信政策动态。"
    medium_confidence = [
        country.country_label for country in countries if country.confidence == "medium"
    ]
    if medium_confidence:
        joined = "、".join(medium_confidence)
        return f"今日重点关注 {joined} 的政策动态，当前为中等置信。"
    return "今日有新增观察信号，但来源覆盖仍待补强。"


def _item_sort_key(item: dict[str, Any]) -> tuple[int, str]:
    impact = str(item.get("impact") or "").strip().lower()
    title = str(item.get("title") or "")
    return (-IMPACT_PRIORITY.get(impact, 0), title)


def _normalize_limit(value: object, *, fallback: int, minimum: int) -> int:
    normalized = int(value)
    if normalized < minimum:
        return fallback
    return normalized


def _normalize_country(value: object) -> str | None:
    if value is None:
        return None
    if hasattr(value, "value"):
        value = value.value
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper()
    return normalized or None


__all__ = [
    "CountryCoverageSummary",
    "CountryDailyBriefing",
    "DailyBriefing",
    "build_daily_briefing",
]
