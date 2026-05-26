from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

_SOURCE_SEMANTIC_CLASSES = {"event_news", "reference_inventory", "signal_only"}


@dataclass(slots=True)
class RuntimeSourceRecord:
    id: str
    name: str
    base_url: str = ""
    country: str = ""
    source_tier: str = ""
    crawl_method: str = "rss"
    crawl_interval_hours: int = 3
    crawl_config: dict[str, Any] = field(default_factory=dict)
    crawl_state: dict[str, Any] = field(default_factory=dict)
    source_semantic_class: str = ""
    is_active: bool = True
    last_crawl_started_at: datetime | None = None
    last_crawled_at: datetime | None = None
    last_crawl_status: str = ""
    last_crawl_error: str = ""

    def __post_init__(self) -> None:
        configured = str(self.source_semantic_class or "").strip().lower()
        if configured in _SOURCE_SEMANTIC_CLASSES:
            self.source_semantic_class = configured
            return

        try:
            from policy_runtime.domains.crawling.validation import resolve_source_semantic_class
        except ImportError:  # pragma: no cover - import cycle guard
            return

        self.source_semantic_class = resolve_source_semantic_class(self.crawl_config, {})


@dataclass(slots=True)
class DueSource:
    source_id: str
    due_reason: str


@dataclass(slots=True)
class ValidatedRuntimeSourceConfig:
    crawl_method: str
    crawl_config: dict[str, Any]


@dataclass(slots=True)
class RelevanceDiagnostics:
    reason_codes: list[str] = field(default_factory=list)
    matched_required_terms: list[str] = field(default_factory=list)
    matched_blocked_terms: list[str] = field(default_factory=list)
    time_semantics: str = "missing"


@dataclass(slots=True)
class RelevanceDecision:
    is_relevant: bool
    relevance_label: str
    diagnostics: RelevanceDiagnostics
