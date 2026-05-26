# Runtime Crawling Rule Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `policy-insight-runtime` enforce real crawl discovery, fetch, relevance, and serving rules so recent/news answers only surface published, relevant articles, while keeping the new runtime control plane intact.

**Architecture:** Keep the runtime router and executor boundaries unchanged. Add a deterministic crawl substrate that validates source configs, discovers candidate article URLs from list/RSS/API inputs, fetches content through one shared backend, and persists relevance/time semantics in runtime metadata. Then tighten the serving layer so "recent/latest" only reads real `published_at` + `is_relevant=true` content and never falls back to homepage/list-page noise.

**Tech Stack:** Python 3.12+, SQLAlchemy, Alembic, httpx, feedparser, beautifulsoup4, pytest, subprocess `curl` fallback, optional lazy Playwright integration.

---

## File Structure

### New Files

- `src/policy_runtime/domains/crawling/validation.py`
  Normalizes and validates source crawl config before a source can enter the runtime crawl pipeline.
- `src/policy_runtime/domains/crawling/relevance.py`
  Deterministic relevance decision engine that classifies article-like content and emits reason codes.
- `src/policy_runtime/domains/crawling/diagnostics.py`
  Human-readable crawl diagnostics helper for "why was this kept/rejected" inspection.
- `src/policy_runtime/infrastructure/crawlers/discovery.py`
  Shared discovery helpers for list-page extraction, URL filtering, term matching, and recent-url truncation.
- `src/policy_runtime/infrastructure/crawlers/fetch.py`
  Shared fetch backend with httpx first, curl fallback second, and optional lazy Playwright support.
- `tests/runtime/test_runtime_crawl_validation.py`
  Validation and bootstrap-audit tests for bad source configs.
- `tests/runtime/test_runtime_crawl_discovery.py`
  Discovery/filter tests for homepage, list page, RSS, and API candidate handling.
- `tests/runtime/test_runtime_crawl_relevance.py`
  Relevance decision tests for article, homepage, list page, and blocked-term cases.
- `tests/runtime/test_runtime_crawl_diagnostics.py`
  Diagnostics output tests for explainability fields.

### Modified Files

- `src/policy_runtime/domains/crawling/contracts.py`
  Add shared crawl decision dataclasses used by validator, relevance, and diagnostics layers.
- `src/policy_runtime/domains/crawling/source_repository.py`
  Validate every seed record before bootstrap and keep invalid configs from entering the database.
- `src/policy_runtime/domains/crawling/ingest.py`
  Persist relevance/time semantics metadata and stop treating crawl time as publication time.
- `src/policy_runtime/domains/crawling/service.py`
  Thread validation/relevance diagnostics through single-source crawl execution.
- `src/policy_runtime/infrastructure/crawlers/base.py`
  Route all fetches through the shared backend and propagate per-source fetch flags.
- `src/policy_runtime/infrastructure/crawlers/web.py`
  Discover article URLs from list pages instead of treating the homepage as an article.
- `src/policy_runtime/infrastructure/crawlers/rss.py`
  Apply post-fetch relevance filters and preserve real publication time.
- `src/policy_runtime/infrastructure/crawlers/api.py`
  Apply post-fetch relevance filters and recent-url limits to API results.
- `src/policy_runtime/infrastructure/crawlers/pdf.py`
  Route PDF fetches through the shared backend and keep publication semantics explicit.
- `src/policy_runtime/domains/policy_events/repository.py`
  Stop fallback-to-bootstrap behavior for recent/latest queries and require real published, relevant content.
- `src/policy_runtime/infrastructure/adapters/legacy_substrate.py`
  Add `published_at` / `is_relevant` filters to legacy-backed recent query paths.
- `src/policy_runtime/runtime/operations/service.py`
  Make generated latest push consume only the tightened recent-query contract.
- `tests/runtime/test_runtime_crawl_bootstrap.py`
  Update bootstrap tests for validation failures and normalized seed config.
- `tests/runtime/test_runtime_api_crawler.py`
  Extend API crawler tests for candidate filtering and recent-url truncation.
- `tests/runtime/test_runtime_crawl_ingest.py`
  Extend ingest tests for relevance metadata and publication-time semantics.
- `tests/runtime/test_runtime_crawl_service.py`
  Verify crawl service threads validation, discovery, and diagnostics through a full run.
- `tests/domains/test_policy_events_repository.py`
  Assert recent/latest queries no longer surface bootstrap noise.
- `tests/runtime/test_operations_tasks.py`
  Verify latest-push and recent-query call sites use the tightened serving contract.
- `tests/runtime/test_runtime_crawler_imports.py`
  Guard new crawler modules against legacy dependency reintroduction.
- `tests/runtime/test_integration_stubs_import.py`
  Keep import and env-shape checks aligned with the new crawl substrate.

### Deferred / Not In This Plan

- `src/policy_runtime/runtime/router/prompt.py`
  LLM intent routing is already a separate boundary and does not need crawl-rule changes here.
- `src/policy_runtime/runtime/executors/*`
  Executor wording can stay unchanged unless a test shows the stricter serving contract needs a small copy tweak.
- Notifications, Bitable, and long-connection work
  Not part of this crawl-rule convergence pass.

---

## Task 1: Validate Source Configs Before They Enter the Crawl Pipeline

**Files:**
- Create: `src/policy_runtime/domains/crawling/validation.py`
- Modify: `src/policy_runtime/domains/crawling/contracts.py`
- Modify: `src/policy_runtime/domains/crawling/source_repository.py`
- Modify: `tests/runtime/test_runtime_crawl_bootstrap.py`
- Modify: `tests/runtime/test_integration_stubs_import.py`
- Test: `tests/runtime/test_runtime_crawl_validation.py`

- [ ] **Step 1: Write the failing validation tests**

```python
import pytest

from policy_runtime.domains.crawling.validation import validate_runtime_source_crawl_config


def test_validate_runtime_source_crawl_config_rejects_list_page_without_article_selector():
    with pytest.raises(ValueError, match="article_link_selector"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "web",
                "crawl_config": {
                    "list_page_urls": ["https://example.com/news"],
                },
            }
        )


def test_validate_runtime_source_crawl_config_rejects_api_source_without_query_or_keywords():
    with pytest.raises(ValueError, match="query|keywords"):
        validate_runtime_source_crawl_config(
            {
                "crawl_method": "api",
                "crawl_config": {
                    "api_provider": "newsapi",
                },
            }
        )
```

- [ ] **Step 2: Run the new test file and confirm it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_validation.py -q`

Expected: FAIL because source config validation does not exist yet.

- [ ] **Step 3: Implement the validator and call it from source bootstrap**

```python
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(slots=True)
class ValidatedRuntimeSourceConfig:
    crawl_method: str
    crawl_config: dict[str, Any]


def validate_runtime_source_crawl_config(record: Mapping[str, Any]) -> ValidatedRuntimeSourceConfig:
    crawl_method = str(record.get("crawl_method") or "").strip().lower()
    crawl_config = _normalize_crawl_config(record.get("crawl_config"))

    if crawl_method == "web" and _has_any(crawl_config, "list_page_urls") and not _text(crawl_config, "article_link_selector"):
        raise ValueError("web source with list_page_urls requires article_link_selector")
    if crawl_method == "api" and not (_text(crawl_config, "query") or _has_any(crawl_config, "keywords")):
        raise ValueError("api source requires query or keywords")
    if crawl_method == "rss" and not _text(crawl_config, "feed_url"):
        raise ValueError("rss source requires feed_url")

    return ValidatedRuntimeSourceConfig(crawl_method=crawl_method, crawl_config=crawl_config)
```

```python
def bootstrap_runtime_source_seed(...):
    ...
    validated = validate_runtime_source_crawl_config(record)
    crawl_config_json = json.dumps(validated.crawl_config, ensure_ascii=True, sort_keys=True)
    ...
```

- [ ] **Step 4: Run the targeted validation tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_bootstrap.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/domains/crawling/validation.py src/policy_runtime/domains/crawling/source_repository.py tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_bootstrap.py
git commit -m "feat: validate crawl source configs"
```

---

## Task 2: Add Shared Discovery And Fetch Helpers, Then Wire All Crawler Types Through Them

**Files:**
- Create: `src/policy_runtime/infrastructure/crawlers/discovery.py`
- Create: `src/policy_runtime/infrastructure/crawlers/fetch.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/base.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/web.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/rss.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/api.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/pdf.py`
- Modify: `tests/runtime/test_runtime_crawl_discovery.py`
- Modify: `tests/runtime/test_runtime_api_crawler.py`
- Modify: `tests/runtime/test_runtime_crawler_imports.py`

- [ ] **Step 1: Write failing crawler behavior tests**

```python
from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.web import WebCrawler


def test_web_crawler_discovers_article_links_from_list_page_and_skips_homepage(monkeypatch):
    ...
    assert [item.url for item in batch.items] == ["https://example.com/news/2026/05/policy-update"]
    assert all("homepage" not in item.url for item in batch.items)
```

```python
def test_api_crawler_applies_required_terms_and_recent_url_limit(monkeypatch):
    ...
    assert len(batch.items) == 2
    assert all("sports" not in item.title.casefold() for item in batch.items)
```

```python
def test_rss_crawler_keeps_real_published_at_and_filters_blocked_terms(monkeypatch):
    ...
    assert batch.items[0].published_at is not None
    assert "festival" not in batch.items[0].title.casefold()
```

- [ ] **Step 2: Run the targeted tests and confirm they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_api_crawler.py tests/runtime/test_runtime_crawler_imports.py -q`

Expected: FAIL because discovery/filter/fetch helpers are still missing.

- [ ] **Step 3: Implement discovery helpers and a single fetch backend**

```python
def extract_candidate_urls(raw_html: str, *, selector: str, base_url: str) -> list[str]:
    ...


def filter_candidate_urls(
    urls: list[str],
    *,
    url_allow_patterns: list[str],
    url_deny_patterns: list[str],
    required_terms: list[str],
    recent_urls_limit: int,
) -> list[str]:
    ...
```

```python
def fetch_document(
    *,
    url: str,
    timeout_seconds: float,
    verify_tls: bool,
    use_curl_fallback: bool,
    use_playwright: bool,
    request_headers: dict[str, str] | None = None,
) -> tuple[str, dict[str, str], str]:
    ...
```

```python
class BaseCrawler(ABC):
    def _fetch(self, url: str, *, crawl_config: dict[str, Any]) -> FetchResult:
        return fetch_document(
            url=url,
            timeout_seconds=self.timeout,
            verify_tls=bool(crawl_config.get("verify_tls", True)),
            use_curl_fallback=bool(crawl_config.get("use_curl_fallback", False)),
            use_playwright=bool(crawl_config.get("use_playwright", False)),
            request_headers=_request_headers(crawl_config),
        )
```

- [ ] **Step 4: Rework each crawler to use discovery first, then fetch, then normalize**

```python
class WebCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        ...
        list_pages = _list_page_urls(crawl_config, source)
        article_urls = discover_web_article_urls(
            list_pages,
            fetch=self._fetch,
            crawl_config=crawl_config,
        )
        ...
```

```python
class RSSCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        ...
        filtered_entries = filter_rss_entries(entries, crawl_config=crawl_config)
```

```python
class APICrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        ...
        filtered_items = filter_api_items(raw_items, crawl_config=crawl_config)
```

- [ ] **Step 5: Run the targeted crawler tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_api_crawler.py tests/runtime/test_runtime_crawler_imports.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/infrastructure/crawlers/discovery.py src/policy_runtime/infrastructure/crawlers/fetch.py src/policy_runtime/infrastructure/crawlers/base.py src/policy_runtime/infrastructure/crawlers/web.py src/policy_runtime/infrastructure/crawlers/rss.py src/policy_runtime/infrastructure/crawlers/api.py src/policy_runtime/infrastructure/crawlers/pdf.py tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_api_crawler.py tests/runtime/test_runtime_crawler_imports.py
git commit -m "feat: converge crawler discovery and fetch rules"
```

---

## Task 3: Add Relevance Decisions, Persist Explainability Metadata, And Keep Crawl Time Distinct From Publication Time

**Files:**
- Create: `src/policy_runtime/domains/crawling/relevance.py`
- Create: `src/policy_runtime/domains/crawling/diagnostics.py`
- Modify: `src/policy_runtime/domains/crawling/contracts.py`
- Modify: `src/policy_runtime/domains/crawling/ingest.py`
- Modify: `src/policy_runtime/domains/crawling/service.py`
- Modify: `tests/runtime/test_runtime_crawl_relevance.py`
- Modify: `tests/runtime/test_runtime_crawl_ingest.py`
- Modify: `tests/runtime/test_runtime_crawl_service.py`

- [ ] **Step 1: Write failing relevance and ingest tests**

```python
from policy_runtime.domains.crawling.relevance import decide_runtime_relevance


def test_decide_runtime_relevance_marks_homepage_as_non_article():
    decision = decide_runtime_relevance(
        title="The Guardian Nigeria",
        url="https://example.com/",
        raw_text="Home",
        crawl_config={"list_page_urls": ["https://example.com/"]},
    )
    assert decision.is_relevant is False
    assert "homepage" in decision.reason_codes
```

```python
def test_ingest_crawl_item_persists_relevance_metadata_and_keeps_published_at_null_when_missing():
    result = ingest_crawl_item(...)
    article = session.get(RuntimeArticleModel, result.article_id)
    assert article is not None
    assert article.published_at is None
    assert article.is_relevant is False
    payload = json.loads(article.normalization_metadata_json)
    assert payload["relevance_reason_codes"]
    assert payload["time_semantics"] == "unknown"
```

- [ ] **Step 2: Run the targeted tests and confirm they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: FAIL because the runtime does not yet compute or persist relevance decisions.

- [ ] **Step 3: Implement the relevance engine and diagnostics helper**

```python
@dataclass(slots=True)
class RelevanceDecision:
    is_relevant: bool
    relevance_label: str
    reason_codes: list[str]
    matched_required_terms: list[str]
    matched_blocked_terms: list[str]
    time_semantics: str = "published_at"
```

```python
def decide_runtime_relevance(*, title: str, url: str, raw_text: str, crawl_config: dict[str, Any]) -> RelevanceDecision:
    ...
```

```python
def build_crawl_diagnostics(*, source_id: str, url: str, decision: RelevanceDecision) -> dict[str, object]:
    return {
        "source_id": source_id,
        "url": url,
        "is_relevant": decision.is_relevant,
        "relevance_label": decision.relevance_label,
        "reason_codes": decision.reason_codes,
        "matched_required_terms": decision.matched_required_terms,
        "matched_blocked_terms": decision.matched_blocked_terms,
        "time_semantics": decision.time_semantics,
    }
```

- [ ] **Step 4: Persist the decision in ingest and thread it through crawl runs**

```python
article = RuntimeArticleModel(
    raw_content_id=raw_content.id,
    source_id=source_id,
    title=title,
    clean_text=_normalize_text(item.raw_html),
    published_at=item.published_at,
    is_relevant=decision.is_relevant,
    relevance_label=decision.relevance_label,
    normalization_metadata_json=json.dumps(
        {
            "relevance_reason_codes": decision.reason_codes,
            "matched_required_terms": decision.matched_required_terms,
            "matched_blocked_terms": decision.matched_blocked_terms,
            "time_semantics": decision.time_semantics,
        },
        ensure_ascii=True,
        sort_keys=True,
    ),
)
```

```python
def finish_runtime_crawl_run(..., payload: dict[str, object] | None = None, ...):
    if payload is not None:
        crawl_run.payload_json = json.dumps(payload, ensure_ascii=True, sort_keys=True, default=str)
```

- [ ] **Step 5: Run the targeted tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/domains/crawling/relevance.py src/policy_runtime/domains/crawling/diagnostics.py src/policy_runtime/domains/crawling/ingest.py src/policy_runtime/domains/crawling/service.py tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py
git commit -m "feat: persist crawl relevance metadata"
```

---

## Task 4: Tighten Recent/Latest Serving Contracts So They Only Use Real Published, Relevant Content

**Files:**
- Modify: `src/policy_runtime/domains/policy_events/repository.py`
- Modify: `src/policy_runtime/infrastructure/adapters/legacy_substrate.py`
- Modify: `src/policy_runtime/runtime/operations/service.py`
- Modify: `tests/domains/test_policy_events_repository.py`
- Modify: `tests/runtime/test_operations_tasks.py`

- [ ] **Step 1: Write failing recent/latest serving tests**

```python
def test_search_policy_events_does_not_fall_back_to_bootstrap_for_recent_queries(monkeypatch):
    monkeypatch.setattr("policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal", fake_session_factory)
    records = search_policy_events("坦桑尼亚最近有哪些博彩动态", country_scope=["TZ"], time_scope="recent")
    assert records == []
```

```python
def test_legacy_recent_queries_filter_out_unpublished_and_non_relevant_rows(monkeypatch):
    ...
    assert "ca.published_at is not null" in lowered
    assert "ca.is_relevant" in lowered
```

```python
def test_generate_runtime_latest_push_uses_only_recent_real_articles(monkeypatch):
    ...
    assert result["delivery_mode"] == "runtime_notification"
    assert all(item["published_at"] for item in result["items"])
```

- [ ] **Step 2: Run the targeted tests and confirm they fail**

Run: `./.venv/bin/python -m pytest tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: FAIL because recent/latest serving still allows bootstrap-style fallback and legacy queries do not yet require real publication relevance.

- [ ] **Step 3: Make the recent/latest contract explicit in the query layer**

```python
def search_policy_events(...):
    ...
    records = _search_runtime_database(...)
    if records:
        return _filter_records_by_country_scope(records, country_scope)[:limit]
    if time_scope in {"recent", "latest"}:
        return []
    bootstrap_records = _bootstrap_policy_event_records(...)
    return bootstrap_records[:limit]
```

```python
query = (
    sa.select(...)
    .select_from(_policy_event_from_clause())
    .where(sa.text("pe.deleted_at is null"))
    .where(sa.text("ca.deleted_at is null"))
    .where(sa.text("ca.published_at is not null"))
    .where(sa.text("coalesce(ca.is_relevant, false) is true"))
    .order_by(sa.text("ca.published_at desc nulls last"))
    .limit(limit)
)
```

```python
def generate_runtime_latest_push(...):
    items = _collect_runtime_latest_push_items(...)
    if not items:
        return {"sent": False, "item_count": 0, ...}
```

- [ ] **Step 4: Run the targeted tests again**

Run: `./.venv/bin/python -m pytest tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/domains/policy_events/repository.py src/policy_runtime/infrastructure/adapters/legacy_substrate.py src/policy_runtime/runtime/operations/service.py tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py
git commit -m "feat: tighten recent news serving contract"
```

---

## Task 5: Add Diagnostics And End-to-End Regression Guards

**Files:**
- Modify: `tests/runtime/test_integration_stubs_import.py`
- Modify: `tests/runtime/test_runtime_crawler_imports.py`
- Modify: `tests/runtime/test_runtime_crawl_service.py`
- Modify: `tests/runtime/test_runtime_crawl_validation.py`
- Modify: `tests/runtime/test_runtime_crawl_discovery.py`
- Modify: `tests/runtime/test_runtime_crawl_relevance.py`
- Modify: `tests/runtime/test_runtime_crawl_diagnostics.py`
- Modify: `docs/audits/2026-05-17-gray-release-readiness.md`
- Modify: `docs/audits/2026-05-17-cutover-gates.md`

- [ ] **Step 1: Add the final guardrail tests**

```python
def test_runtime_crawler_modules_import_without_legacy_dependency() -> None:
    module_paths = [
        "policy_runtime.infrastructure.crawlers.base",
        "policy_runtime.infrastructure.crawlers.discovery",
        "policy_runtime.infrastructure.crawlers.fetch",
        "policy_runtime.infrastructure.crawlers.rss",
        "policy_runtime.infrastructure.crawlers.web",
        "policy_runtime.infrastructure.crawlers.api",
        "policy_runtime.infrastructure.crawlers.pdf",
    ]
```

```python
def test_crawl_diagnostics_expose_reason_codes():
    diagnostics = build_crawl_diagnostics(...)
    assert diagnostics["reason_codes"]
    assert diagnostics["time_semantics"] in {"published_at", "unknown", "crawled_at_fallback"}
```

- [ ] **Step 2: Run the full crawl-focused test slice**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_* tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: PASS.

- [ ] **Step 3: Refresh the launch blocker docs with the new crawl contract**

```markdown
- recent/latest queries only use real published and relevant articles
- homepage/list-page content no longer enters publishable article sets
- diagnostics can explain why items were accepted or rejected
```

- [ ] **Step 4: Commit**

```bash
git add tests/runtime/test_integration_stubs_import.py tests/runtime/test_runtime_crawler_imports.py tests/runtime/test_runtime_crawl_service.py tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_diagnostics.py docs/audits/2026-05-17-gray-release-readiness.md docs/audits/2026-05-17-cutover-gates.md
git commit -m "feat: add crawl convergence guardrails"
```

---

## Coverage Check

- Source config validation: Task 1
- Discovery/fetch substrate: Task 2
- Relevance/time semantics persistence: Task 3
- Recent/latest serving contract: Task 4
- Diagnostics and release guardrails: Task 5

## Open Risks To Watch During Implementation

- Some `default_sources.json` records may fail validation once the new rules are enforced; fix them in place instead of weakening the validator.
- `use_playwright` should stay optional and lazy; do not add a hard browser dependency unless tests prove it is necessary.
- Recent/latest serving must not silently reintroduce bootstrap fallback after the query contract is tightened.
