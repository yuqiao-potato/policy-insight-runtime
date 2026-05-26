# Runtime Crawler Substrate Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade the runtime-native crawler substrate so it keeps its own runtime identity while inheriting the old project's proven scheduling recovery, stateful discovery, API normalization, and source prefilter behavior.

**Architecture:** Add source-level crawl state persistence to `runtime_sources`, then layer in richer scheduler/runtime recovery semantics, stateful RSS/web/API discovery, and source-side prefiltering without removing the existing article ingest hard gate. Keep all changes inside `policy_runtime` and map each migrated behavior onto the current runtime file boundaries.

**Tech Stack:** Python 3.12, SQLAlchemy, Alembic, pytest, runtime crawler modules under `src/policy_runtime`, PostgreSQL-backed `policy_runtime` schema

---

### Task 1: Add Source-Level Crawl State Persistence

**Files:**
- Modify: `src/policy_runtime/infrastructure/db/models/crawling.py`
- Modify: `src/policy_runtime/domains/crawling/contracts.py`
- Modify: `src/policy_runtime/domains/crawling/source_repository.py`
- Create: `src/policy_runtime/infrastructure/db/alembic/versions/20260521_01_runtime_source_crawl_state.py`
- Test: `tests/runtime/test_runtime_crawling_models.py`
- Test: `tests/runtime/test_runtime_crawl_scheduler.py`

- [ ] **Step 1: Write the failing model and contract tests**

```python
def test_runtime_source_model_exposes_crawl_state_json_column() -> None:
    assert hasattr(RuntimeSourceModel, "crawl_state_json")


def test_runtime_source_record_round_trips_crawl_state_mapping() -> None:
    record = RuntimeSourceRecord(
        id="src-1",
        name="Example",
        crawl_state={"rss": {"feed_etag": "etag-1"}},
    )
    assert record.crawl_state["rss"]["feed_etag"] == "etag-1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawling_models.py tests/runtime/test_runtime_crawl_scheduler.py -q`

Expected: FAIL because `crawl_state_json` / `crawl_state` do not exist yet.

- [ ] **Step 3: Add the minimal schema, contract, and repository support**

```python
class RuntimeSourceModel(Base):
    crawl_state_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


@dataclass(slots=True)
class RuntimeSourceRecord:
    crawl_state: dict[str, Any] = field(default_factory=dict)
```

- [ ] **Step 4: Add the Alembic migration**

```python
def upgrade() -> None:
    op.add_column(
        "runtime_sources",
        sa.Column("crawl_state_json", sa.Text(), nullable=False, server_default="{}"),
        schema="policy_runtime",
    )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawling_models.py tests/runtime/test_runtime_crawl_scheduler.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/db/models/crawling.py \
  src/policy_runtime/domains/crawling/contracts.py \
  src/policy_runtime/domains/crawling/source_repository.py \
  src/policy_runtime/infrastructure/db/alembic/versions/20260521_01_runtime_source_crawl_state.py \
  tests/runtime/test_runtime_crawling_models.py \
  tests/runtime/test_runtime_crawl_scheduler.py
git commit -m "feat: persist runtime source crawl state"
```

### Task 2: Upgrade Scheduler And Crawl Run Recovery Semantics

**Files:**
- Modify: `src/policy_runtime/domains/crawling/scheduler.py`
- Modify: `src/policy_runtime/domains/crawling/service.py`
- Modify: `src/policy_runtime/infrastructure/config.py`
- Test: `tests/runtime/test_runtime_crawl_scheduler.py`
- Test: `tests/runtime/test_runtime_crawl_service.py`

- [ ] **Step 1: Write the failing scheduler/runtime tests**

```python
def test_list_due_sources_marks_stuck_running_source_due() -> None:
    runtime = list_due_sources([...], as_of=as_of)
    assert runtime[0].due_reason == "stuck_recovery"


def test_list_due_sources_honors_retry_backoff_window() -> None:
    assert list_due_sources([...], as_of=before_retry) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_scheduler.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: FAIL because retry / circuit breaker / stuck recovery are not implemented.

- [ ] **Step 3: Add runtime source state helpers and richer due calculation**

```python
def list_due_sources(...):
    # evaluate inactive, stuck running, failed backoff, circuit reopen, never crawled, interval elapsed
```

- [ ] **Step 4: Persist retry, circuit breaker, dispatch, and last_run state in crawling service**

```python
payload = {
    "retry": build_retry_state_after_failure(...),
    "circuit_breaker": build_circuit_breaker_state_after_failure(...),
    "dispatch": {...},
    "last_run": {...},
}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_scheduler.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/domains/crawling/scheduler.py \
  src/policy_runtime/domains/crawling/service.py \
  src/policy_runtime/infrastructure/config.py \
  tests/runtime/test_runtime_crawl_scheduler.py \
  tests/runtime/test_runtime_crawl_service.py
git commit -m "feat: add runtime crawl recovery semantics"
```

### Task 3: Add Stateful RSS And Web Discovery

**Files:**
- Modify: `src/policy_runtime/infrastructure/crawlers/rss.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/web.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/discovery.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/fetch.py`
- Test: `tests/runtime/test_runtime_crawl_discovery.py`
- Test: `tests/runtime/test_runtime_crawl_service.py`

- [ ] **Step 1: Write the failing crawler state tests**

```python
def test_rss_crawler_reuses_feed_etag_and_updates_state() -> None:
    assert batch.crawl_state["rss"]["feed_etag"] == "etag-2"


def test_web_crawler_persists_recent_urls_and_list_page_conditions() -> None:
    assert "recent_urls" in batch.crawl_state["web"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: FAIL because RSS/web crawler state is currently too thin.

- [ ] **Step 3: Add RSS conditional request state**

```python
headers["If-None-Match"] = previous_state.get("feed_etag")
headers["If-Modified-Since"] = previous_state.get("feed_modified")
```

- [ ] **Step 4: Add web recent URL memory, conditional fetch state, and list-page state output**

```python
web_crawl_state = {
    "recent_urls": recent_urls[:10],
    "list_page_conditions": discovery.list_page_conditions,
    "article_conditions": next_article_conditions,
}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/crawlers/rss.py \
  src/policy_runtime/infrastructure/crawlers/web.py \
  src/policy_runtime/infrastructure/crawlers/discovery.py \
  src/policy_runtime/infrastructure/crawlers/fetch.py \
  tests/runtime/test_runtime_crawl_discovery.py \
  tests/runtime/test_runtime_crawl_service.py
git commit -m "feat: add stateful runtime rss and web discovery"
```

### Task 4: Upgrade API Normalization And Recent URL Memory

**Files:**
- Modify: `src/policy_runtime/infrastructure/crawlers/api.py`
- Modify: `src/policy_runtime/infrastructure/crawlers/discovery.py`
- Test: `tests/runtime/test_runtime_api_crawler.py`

- [ ] **Step 1: Write the failing API normalization tests**

```python
def test_api_crawler_merges_recent_urls_and_caps_provider_scan() -> None:
    assert batch.crawl_state["api"]["recent_urls"] == [...]


def test_api_crawler_renders_normalized_metadata() -> None:
    assert batch.items[0].crawl_metadata["api_source_name"] == "Example Source"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_api_crawler.py -q`

Expected: FAIL because current API crawler lacks recent URL merge and richer normalization.

- [ ] **Step 3: Introduce normalized API item helpers and recent URL merge**

```python
@dataclass(slots=True)
class NormalizedAPINewsItem:
    url: str
    title: str | None = None
```

- [ ] **Step 4: Return richer API crawl state and metadata**

```python
return CrawlBatch(
    items=items,
    crawl_state={"api": {"api_url": api_url, "recent_urls": merged_recent_urls}},
)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_api_crawler.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/crawlers/api.py \
  src/policy_runtime/infrastructure/crawlers/discovery.py \
  tests/runtime/test_runtime_api_crawler.py
git commit -m "feat: normalize runtime api crawl items"
```

### Task 5: Strengthen Source Validation And Prefilter Boundaries

**Files:**
- Modify: `src/policy_runtime/domains/crawling/validation.py`
- Modify: `src/policy_runtime/domains/crawling/relevance.py`
- Modify: `src/policy_runtime/domains/crawling/ingest.py`
- Test: `tests/runtime/test_runtime_crawl_validation.py`
- Test: `tests/runtime/test_runtime_crawl_relevance.py`
- Test: `tests/runtime/test_runtime_crawl_ingest.py`

- [ ] **Step 1: Write the failing validation and boundary tests**

```python
def test_validate_runtime_source_requires_article_selector_for_list_pages() -> None:
    with pytest.raises(ValueError):
        validate_runtime_source_config(...)


def test_ingest_keeps_article_hard_gate_even_when_prefilter_is_stronger() -> None:
    assert result.rejected is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py -q`

Expected: FAIL because validation and prefilter boundaries are not fully enforced yet.

- [ ] **Step 3: Add minimum source validation rules**

```python
if crawl_method == "web" and list_page_urls and not article_link_selector:
    raise ValueError("article_link_selector is required")
```

- [ ] **Step 4: Move obvious noise filtering to prefilter while preserving article hard gate**

```python
if _looks_like_operator_award_noise(...):
    return []
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/domains/crawling/validation.py \
  src/policy_runtime/domains/crawling/relevance.py \
  src/policy_runtime/domains/crawling/ingest.py \
  tests/runtime/test_runtime_crawl_validation.py \
  tests/runtime/test_runtime_crawl_relevance.py \
  tests/runtime/test_runtime_crawl_ingest.py
git commit -m "feat: tighten runtime crawl validation and prefiltering"
```

### Task 6: Verify Full Substrate Behavior With Focused Regression

**Files:**
- Modify: `tests/runtime/test_runtime_crawl_service.py`
- Modify: `tests/runtime/test_runtime_crawl_discovery.py`
- Modify: `tests/runtime/test_runtime_api_crawler.py`
- Modify: `docs/audits/2026-05-20-runtime-full-crawl-current-sources-audit-report.md`

- [ ] **Step 1: Add focused regression cases for state persistence and counts**

```python
def test_crawl_runtime_source_now_persists_crawl_state_and_run_payload() -> None:
    assert stored_source.crawl_state_json != "{}"
```

- [ ] **Step 2: Run the targeted crawler regression suite**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/pytest tests/runtime/test_runtime_crawl_scheduler.py tests/runtime/test_runtime_crawl_service.py tests/runtime/test_runtime_crawl_discovery.py tests/runtime/test_runtime_api_crawler.py tests/runtime/test_runtime_crawl_validation.py tests/runtime/test_runtime_crawl_relevance.py tests/runtime/test_runtime_crawl_ingest.py -q`

Expected: PASS

- [ ] **Step 3: Run one runtime-native audit command or script to confirm substrate output shape**

Run: `cd /Users/yuqiao/policy-insight-runtime && PYTHONPATH=src .venv/bin/python -m policy_runtime.app.cli crawl-bootstrap`

Expected: command succeeds and runtime crawler entrypoints still load.

- [ ] **Step 4: Commit**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add tests/runtime/test_runtime_crawl_scheduler.py \
  tests/runtime/test_runtime_crawl_service.py \
  tests/runtime/test_runtime_crawl_discovery.py \
  tests/runtime/test_runtime_api_crawler.py \
  tests/runtime/test_runtime_crawl_validation.py \
  tests/runtime/test_runtime_crawl_relevance.py \
  tests/runtime/test_runtime_crawl_ingest.py \
  docs/audits/2026-05-20-runtime-full-crawl-current-sources-audit-report.md
git commit -m "test: cover runtime crawler substrate convergence"
```
