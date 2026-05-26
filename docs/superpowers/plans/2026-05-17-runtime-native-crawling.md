# Runtime-Native Crawling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a runtime-owned crawling pipeline inside `policy-insight-runtime` that independently schedules, fetches, ingests, and stores `source -> raw -> article` data in the `policy_runtime` schema without importing or dispatching through `policy-insight-agent`.

**Architecture:** Introduce runtime-owned crawl tables and repositories in the `policy_runtime` schema, add native due-source scheduling and single-source execution services, migrate stable crawler classes into `policy_runtime`, and wire CLI/Celery entrypoints to the new pipeline. Keep the scope limited to crawling and article normalization, while leaving unrelated event/knowledge substrate cutover for later.

**Tech Stack:** Python 3.12+, SQLAlchemy, Alembic, Celery, Redis, PostgreSQL, httpx, feedparser, beautifulsoup4, pytest.

---

## File Structure

### New Files

- `src/policy_runtime/infrastructure/db/models/crawling.py`
  Runtime-owned SQLAlchemy models for `runtime_sources`, `runtime_crawl_runs`, `runtime_raw_contents`, `runtime_articles`, and `runtime_dispatch_leases`.
- `src/policy_runtime/infrastructure/db/alembic/versions/20260517_01_runtime_crawling_tables.py`
  Alembic migration creating the runtime-native crawling tables in the `policy_runtime` schema.
- `src/policy_runtime/domains/crawling/contracts.py`
  Shared dataclasses and typed payload contracts for due-source selection, crawl results, and normalized article output.
- `src/policy_runtime/domains/crawling/source_repository.py`
  Runtime-owned source registry access and seed bootstrap logic.
- `src/policy_runtime/domains/crawling/scheduler.py`
  Due-source computation and dispatch lease acquisition logic.
- `src/policy_runtime/domains/crawling/ingest.py`
  Raw content persistence, dedup logic, and article normalization flow.
- `src/policy_runtime/domains/crawling/service.py`
  High-level runtime-native operations for `crawl_dispatch` and `crawl_source`.
- `src/policy_runtime/infrastructure/crawlers/base.py`
  Runtime-owned base crawler and retry helpers.
- `src/policy_runtime/infrastructure/crawlers/rss.py`
  Runtime-owned RSS crawler.
- `src/policy_runtime/infrastructure/crawlers/web.py`
  Runtime-owned web crawler.
- `src/policy_runtime/infrastructure/crawlers/api.py`
  Runtime-owned API crawler.
- `src/policy_runtime/infrastructure/crawlers/pdf.py`
  Runtime-owned PDF crawler.
- `src/policy_runtime/infrastructure/crawlers/__init__.py`
  Runtime crawler exports and resolver helpers.
- `tests/runtime/test_runtime_crawling_models.py`
  Model and migration-adjacent tests for runtime crawling tables.
- `tests/runtime/test_runtime_crawl_scheduler.py`
  Due-source and lease tests.
- `tests/runtime/test_runtime_crawl_ingest.py`
  Raw/article ingest and dedup tests.
- `tests/runtime/test_runtime_crawl_service.py`
  High-level dispatch and single-source crawl service tests.
- `tests/runtime/test_runtime_crawler_imports.py`
  Guardrail tests ensuring runtime crawler modules import without old project dependencies.

### Modified Files

- `pyproject.toml`
  Add runtime-native crawler dependencies.
- `src/policy_runtime/infrastructure/config.py`
  Add runtime crawl config defaults such as schema name, HTTP retry, lease TTL, and bootstrap options.
- `src/policy_runtime/infrastructure/db/models/__init__.py`
  Export runtime crawling models.
- `src/policy_runtime/infrastructure/db/session.py`
  Ensure schema-aware engine/session usage remains compatible with runtime-native tables.
- `src/policy_runtime/runtime/operations/service.py`
  Replace legacy dispatch path with runtime-native crawl operations.
- `src/policy_runtime/app/workers/tasks.py`
  Add `crawl_source` task wrapper and retarget dispatch wrapper to runtime-native service.
- `src/policy_runtime/app/workers/runtime_celery.py`
  Register runtime-native crawl tasks in beat/task config.
- `src/policy_runtime/app/cli.py`
  Add `crawl-source` CLI entrypoint and route `crawl-dispatch` to runtime-native service.
- `.env.example`
  Add crawl-related runtime config keys.
- `README.md`
  Update runtime identity to mention runtime-native crawling support.
- `tests/runtime/test_operations_tasks.py`
  Replace legacy-adapter dispatch expectations with runtime-native crawl service expectations.
- `tests/runtime/test_integration_stubs_import.py`
  Update import and registration expectations for runtime-native crawling modules/tasks/config.

### Deferred / Not In This Plan

- `src/policy_runtime/infrastructure/adapters/legacy_substrate.py`
  Not removed yet in this plan unless needed for import hygiene. Event/knowledge query cutover is out of scope.
- `src/policy_runtime/domains/policy_events/repository.py`
  Remains on legacy substrate for now.
- `src/policy_runtime/domains/knowledge/repository.py`
  Remains on legacy substrate for now.

## Task 1: Add Runtime Crawl Config and Dependencies

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/policy_runtime/infrastructure/config.py`
- Modify: `.env.example`
- Test: `tests/runtime/test_integration_stubs_import.py`

- [ ] **Step 1: Write the failing config/dependency contract test**

```python
def test_runtime_crawling_defaults_exist_in_config_and_env_example():
    from pathlib import Path
    from policy_runtime.infrastructure.config import RuntimeSettings

    settings = RuntimeSettings.from_env()
    assert settings.database_url
    assert settings.runtime_crawl_schema == "policy_runtime"
    assert settings.runtime_crawl_dispatch_lease_ttl_seconds == 900
    assert settings.runtime_crawl_http_timeout_seconds == 15.0
    assert settings.runtime_crawl_http_max_retries == 2

    env_example = Path(".env.example").read_text(encoding="utf-8")
    assert "PI_RUNTIME_CRAWL_SCHEMA=" in env_example
    assert "PI_RUNTIME_CRAWL_DISPATCH_LEASE_TTL_SECONDS=" in env_example
    assert "PI_RUNTIME_CRAWL_HTTP_TIMEOUT_SECONDS=" in env_example
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k runtime_crawling_defaults_exist_in_config_and_env_example -q`
Expected: FAIL because the new runtime crawl config fields and env example keys do not exist yet.

- [ ] **Step 3: Add the runtime crawl dependencies**

```toml
dependencies = [
  "fastapi",
  "sqlalchemy",
  "psycopg[binary]>=3.2.0,<4.0.0",
  "alembic",
  "pydantic",
  "redis",
  "celery",
  "httpx",
  "cryptography",
  "lark-oapi>=1.5.3,<2.0.0",
  "pytest",
  "feedparser",
  "beautifulsoup4",
]
```

- [ ] **Step 4: Add the runtime crawl settings fields**

```python
class RuntimeSettings(BaseModel):
    database_url: str = "postgresql://localhost/policy_insight"
    redis_url: str = "redis://localhost:6379/0"
    runtime_crawl_schema: str = "policy_runtime"
    runtime_crawl_dispatch_lease_ttl_seconds: int = 900
    runtime_crawl_http_timeout_seconds: float = 15.0
    runtime_crawl_http_max_retries: int = 2
    runtime_crawl_http_backoff_seconds: float = 0.5
    runtime_crawl_http_max_backoff_seconds: float = 4.0
    runtime_crawl_seed_on_bootstrap: bool = True
```

- [ ] **Step 5: Parse the new env vars in `RuntimeSettings.from_env()`**

```python
def _parse_float_env(name: str, default: float) -> float:
    raw = _env_value(name, str(default))
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default

return cls(
    database_url=_env_value("PI_DATABASE_URL", cls.model_fields["database_url"].default),
    redis_url=_env_value("PI_REDIS_URL", cls.model_fields["redis_url"].default),
    runtime_crawl_schema=_env_value(
        "PI_RUNTIME_CRAWL_SCHEMA",
        cls.model_fields["runtime_crawl_schema"].default,
    ),
    runtime_crawl_dispatch_lease_ttl_seconds=_parse_int_env(
        "PI_RUNTIME_CRAWL_DISPATCH_LEASE_TTL_SECONDS",
        cls.model_fields["runtime_crawl_dispatch_lease_ttl_seconds"].default,
    ),
    runtime_crawl_http_timeout_seconds=_parse_float_env(
        "PI_RUNTIME_CRAWL_HTTP_TIMEOUT_SECONDS",
        cls.model_fields["runtime_crawl_http_timeout_seconds"].default,
    ),
    runtime_crawl_http_max_retries=_parse_int_env(
        "PI_RUNTIME_CRAWL_HTTP_MAX_RETRIES",
        cls.model_fields["runtime_crawl_http_max_retries"].default,
    ),
    runtime_crawl_http_backoff_seconds=_parse_float_env(
        "PI_RUNTIME_CRAWL_HTTP_BACKOFF_SECONDS",
        cls.model_fields["runtime_crawl_http_backoff_seconds"].default,
    ),
    runtime_crawl_http_max_backoff_seconds=_parse_float_env(
        "PI_RUNTIME_CRAWL_HTTP_MAX_BACKOFF_SECONDS",
        cls.model_fields["runtime_crawl_http_max_backoff_seconds"].default,
    ),
    runtime_crawl_seed_on_bootstrap=_parse_bool_env(
        "PI_RUNTIME_CRAWL_SEED_ON_BOOTSTRAP",
        cls.model_fields["runtime_crawl_seed_on_bootstrap"].default,
    ),
)
```

- [ ] **Step 6: Add the env example keys**

```env
PI_RUNTIME_CRAWL_SCHEMA=policy_runtime
PI_RUNTIME_CRAWL_DISPATCH_LEASE_TTL_SECONDS=900
PI_RUNTIME_CRAWL_HTTP_TIMEOUT_SECONDS=15
PI_RUNTIME_CRAWL_HTTP_MAX_RETRIES=2
PI_RUNTIME_CRAWL_HTTP_BACKOFF_SECONDS=0.5
PI_RUNTIME_CRAWL_HTTP_MAX_BACKOFF_SECONDS=4
PI_RUNTIME_CRAWL_SEED_ON_BOOTSTRAP=true
```

- [ ] **Step 7: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k runtime_crawling_defaults_exist_in_config_and_env_example -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml src/policy_runtime/infrastructure/config.py .env.example tests/runtime/test_integration_stubs_import.py
git commit -m "feat: add runtime crawling config defaults"
```

## Task 2: Add Runtime-Owned Crawling Models and Migration

**Files:**
- Create: `src/policy_runtime/infrastructure/db/models/crawling.py`
- Modify: `src/policy_runtime/infrastructure/db/models/__init__.py`
- Create: `src/policy_runtime/infrastructure/db/alembic/versions/20260517_01_runtime_crawling_tables.py`
- Test: `tests/runtime/test_runtime_crawling_models.py`

- [ ] **Step 1: Write the failing model contract test**

```python
from policy_runtime.infrastructure.db.models.crawling import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeDispatchLeaseModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)


def test_runtime_crawling_models_expose_expected_table_names():
    assert RuntimeSourceModel.__tablename__ == "runtime_sources"
    assert RuntimeCrawlRunModel.__tablename__ == "runtime_crawl_runs"
    assert RuntimeRawContentModel.__tablename__ == "runtime_raw_contents"
    assert RuntimeArticleModel.__tablename__ == "runtime_articles"
    assert RuntimeDispatchLeaseModel.__tablename__ == "runtime_dispatch_leases"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawling_models.py -q`
Expected: FAIL because the new model module does not exist yet.

- [ ] **Step 3: Create the runtime crawling models**

```python
class RuntimeSourceModel(Base):
    __tablename__ = "runtime_sources"
    __table_args__ = {"schema": "policy_runtime"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    country: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_tier: Mapped[str] = mapped_column(Text, nullable=False, default="")
    crawl_method: Mapped[str] = mapped_column(Text, nullable=False)
    crawl_interval_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    crawl_config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_crawl_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_crawl_status: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_crawl_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
```

- [ ] **Step 4: Add the remaining crawl-run, raw-content, article, and lease models**

```python
class RuntimeCrawlRunModel(Base):
    __tablename__ = "runtime_crawl_runs"
    __table_args__ = {"schema": "policy_runtime"}

class RuntimeRawContentModel(Base):
    __tablename__ = "runtime_raw_contents"
    __table_args__ = {"schema": "policy_runtime"}

class RuntimeArticleModel(Base):
    __tablename__ = "runtime_articles"
    __table_args__ = {"schema": "policy_runtime"}

class RuntimeDispatchLeaseModel(Base):
    __tablename__ = "runtime_dispatch_leases"
    __table_args__ = {"schema": "policy_runtime"}
```

- [ ] **Step 5: Export the new models**

```python
from policy_runtime.infrastructure.db.models.crawling import (
    RuntimeArticleModel,
    RuntimeCrawlRunModel,
    RuntimeDispatchLeaseModel,
    RuntimeRawContentModel,
    RuntimeSourceModel,
)
```

- [ ] **Step 6: Add the Alembic migration**

```python
def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS policy_runtime")
    op.create_table(
        "runtime_sources",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_tier", sa.Text(), nullable=False, server_default=""),
        sa.Column("crawl_method", sa.Text(), nullable=False),
        schema="policy_runtime",
    )
```

- [ ] **Step 7: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawling_models.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/policy_runtime/infrastructure/db/models/crawling.py src/policy_runtime/infrastructure/db/models/__init__.py src/policy_runtime/infrastructure/db/alembic/versions/20260517_01_runtime_crawling_tables.py tests/runtime/test_runtime_crawling_models.py
git commit -m "feat: add runtime owned crawling tables"
```

## Task 3: Build Runtime Source Registry and Due-Source Scheduler

**Files:**
- Create: `src/policy_runtime/domains/crawling/contracts.py`
- Create: `src/policy_runtime/domains/crawling/source_repository.py`
- Create: `src/policy_runtime/domains/crawling/scheduler.py`
- Test: `tests/runtime/test_runtime_crawl_scheduler.py`

- [ ] **Step 1: Write the failing scheduler behavior test**

```python
def test_list_due_sources_marks_elapsed_interval_sources_due():
    source = RuntimeSourceRecord(
        id="src-1",
        name="Reuters Africa",
        crawl_interval_hours=6,
        is_active=True,
        last_crawled_at=datetime(2026, 5, 17, 0, 0, tzinfo=UTC),
        last_crawl_status="succeeded",
    )

    due = list_due_sources([source], as_of=datetime(2026, 5, 17, 7, 0, tzinfo=UTC))

    assert [item.source_id for item in due] == ["src-1"]
    assert due[0].due_reason == "interval_elapsed"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_scheduler.py -q`
Expected: FAIL because the scheduler module and record contract do not exist yet.

- [ ] **Step 3: Add the runtime crawling contracts**

```python
@dataclass(slots=True)
class RuntimeSourceRecord:
    id: str
    name: str
    base_url: str = ""
    country: str = ""
    source_tier: str = ""
    crawl_method: str = "rss"
    crawl_interval_hours: int = 6
    crawl_config: dict[str, object] = field(default_factory=dict)
    is_active: bool = True
    last_crawl_started_at: datetime | None = None
    last_crawled_at: datetime | None = None
    last_crawl_status: str = ""
    last_crawl_error: str = ""
```

- [ ] **Step 4: Implement the minimal due-source logic**

```python
def list_due_sources(records: list[RuntimeSourceRecord], *, as_of: datetime) -> list[DueSource]:
    due: list[DueSource] = []
    for record in records:
        if not record.is_active:
            continue
        if record.last_crawled_at is None:
            due.append(DueSource(source_id=record.id, due_reason="never_crawled"))
            continue
        next_crawl_at = record.last_crawled_at + timedelta(hours=max(record.crawl_interval_hours, 0))
        if next_crawl_at <= as_of:
            due.append(DueSource(source_id=record.id, due_reason="interval_elapsed"))
    return due
```

- [ ] **Step 5: Add the runtime source repository bootstrap interface**

```python
def load_runtime_source_seed() -> list[dict[str, object]]:
    path = Path(__file__).resolve().parents[2] / "app" / "bootstrap" / "default_sources.json"
    return json.loads(path.read_text(encoding="utf-8"))
```

- [ ] **Step 6: Add lease acquisition contract placeholders**

```python
def acquire_dispatch_lease(session: Session, *, lease_key: str, owner: str, expires_at: datetime) -> bool:
    existing = session.get(RuntimeDispatchLeaseModel, lease_key)
    if existing is not None and existing.expires_at > datetime.now(UTC):
        return False
    session.merge(RuntimeDispatchLeaseModel(lease_key=lease_key, owner=owner, acquired_at=datetime.now(UTC), expires_at=expires_at))
    session.commit()
    return True
```

- [ ] **Step 7: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_scheduler.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/policy_runtime/domains/crawling/contracts.py src/policy_runtime/domains/crawling/source_repository.py src/policy_runtime/domains/crawling/scheduler.py tests/runtime/test_runtime_crawl_scheduler.py
git commit -m "feat: add runtime due source scheduler"
```

## Task 4: Add Runtime Raw Ingest and Article Normalize

**Files:**
- Create: `src/policy_runtime/domains/crawling/ingest.py`
- Test: `tests/runtime/test_runtime_crawl_ingest.py`

- [ ] **Step 1: Write the failing ingest test**

```python
def test_ingest_raw_content_creates_raw_and_article_records_once():
    result = ingest_crawl_item(
        session=fake_session,
        source_id="src-1",
        crawl_run_id="run-1",
        item=CrawlItemPayload(
            url="https://example.com/a",
            raw_html="<html><body>Hello policy world</body></html>",
            title="Hello",
        ),
    )

    assert result.created is True
    assert result.article_title == "Hello"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_ingest.py -q`
Expected: FAIL because the ingest module does not exist yet.

- [ ] **Step 3: Implement the minimal crawl item ingest path**

```python
def ingest_crawl_item(session: Session, *, source_id: str, crawl_run_id: str, item: CrawlItemPayload) -> IngestResult:
    canonical_url = str(item.canonical_url or item.url)
    content_hash = hashlib.sha256(item.raw_html.encode("utf-8")).hexdigest()
    existing = session.execute(
        sa.select(RuntimeRawContentModel).where(
            RuntimeRawContentModel.source_id == source_id,
            RuntimeRawContentModel.canonical_url == canonical_url,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return IngestResult(created=False, raw_content_id=existing.id, article_id=None, article_title="")
```

- [ ] **Step 4: Create the raw content and normalized article records**

```python
raw = RuntimeRawContentModel(
    source_id=source_id,
    crawl_run_id=crawl_run_id,
    url=item.url,
    canonical_url=canonical_url,
    raw_html=item.raw_html,
    title=item.title or "",
    content_hash=content_hash,
)
session.add(raw)
session.flush()

article = RuntimeArticleModel(
    raw_content_id=raw.id,
    source_id=source_id,
    title=item.title or "",
    clean_text=_normalize_text(item.raw_html),
    published_at=item.published_at,
    is_relevant=True,
    relevance_label="unreviewed",
)
session.add(article)
session.commit()
return IngestResult(created=True, raw_content_id=raw.id, article_id=article.id, article_title=article.title)
```

- [ ] **Step 5: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_ingest.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/domains/crawling/ingest.py tests/runtime/test_runtime_crawl_ingest.py
git commit -m "feat: add runtime raw ingest and article normalize"
```

## Task 5: Migrate Runtime-Owned Crawler Substrate

**Files:**
- Create: `src/policy_runtime/infrastructure/crawlers/base.py`
- Create: `src/policy_runtime/infrastructure/crawlers/rss.py`
- Create: `src/policy_runtime/infrastructure/crawlers/web.py`
- Create: `src/policy_runtime/infrastructure/crawlers/api.py`
- Create: `src/policy_runtime/infrastructure/crawlers/pdf.py`
- Create: `src/policy_runtime/infrastructure/crawlers/__init__.py`
- Test: `tests/runtime/test_runtime_crawler_imports.py`

- [ ] **Step 1: Write the failing runtime crawler import guardrail test**

```python
def test_runtime_crawler_modules_import_without_policy_insight_dependency():
    import importlib

    modules = [
        "policy_runtime.infrastructure.crawlers.base",
        "policy_runtime.infrastructure.crawlers.rss",
        "policy_runtime.infrastructure.crawlers.web",
        "policy_runtime.infrastructure.crawlers.api",
        "policy_runtime.infrastructure.crawlers.pdf",
    ]
    for module in modules:
        loaded = importlib.import_module(module)
        assert loaded is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawler_imports.py -q`
Expected: FAIL because the runtime crawler package does not exist yet.

- [ ] **Step 3: Copy and adapt the crawler base class into runtime**

```python
class BaseCrawler:
    def __init__(self, settings: RuntimeSettings | None = None) -> None:
        resolved = settings or RuntimeSettings.from_env()
        self.timeout = resolved.runtime_crawl_http_timeout_seconds
        self.max_retries = resolved.runtime_crawl_http_max_retries
        self.backoff_seconds = resolved.runtime_crawl_http_backoff_seconds
        self.max_backoff_seconds = resolved.runtime_crawl_http_max_backoff_seconds
```

- [ ] **Step 4: Copy and adapt RSS/Web/API/PDF crawler implementations**

```python
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem


class RSSCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = dict(source.crawl_config)
        feed_url = str(crawl_config.get("feed_url") or source.base_url)
        with self._client() as client:
            response = self._get_with_retries(client, feed_url, context="rss:feed")
        parsed = feedparser.parse(response.content)
        items: list[CrawlItem] = []
        for entry in list(getattr(parsed, "entries", []))[: int(crawl_config.get("max_items", 10))]:
            url = str(entry.get("link") or "").strip()
            if not url:
                continue
            items.append(
                CrawlItem(
                    url=url,
                    raw_html=str(entry.get("summary") or ""),
                    title=str(entry.get("title") or ""),
                    published_at=_to_datetime(entry.get("published_parsed") or entry.get("updated_parsed")),
                    metadata={"feed_url": feed_url},
                )
            )
        return CrawlBatch(items=items)


class WebCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        with self._client() as client:
            response = self._get_with_retries(client, source.base_url, context="web:page")
        return CrawlBatch(
            items=[
                CrawlItem(
                    url=source.base_url,
                    raw_html=response.text,
                    title=source.name,
                    metadata={"content_type": response.headers.get("content-type", "")},
                )
            ]
        )


class APICrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = dict(source.crawl_config)
        api_url = str(crawl_config.get("api_url") or source.base_url)
        with self._client() as client:
            response = self._get_with_retries(client, api_url, context="api:feed")
        payload = response.json()
        records = list(payload.get("articles", [])) if isinstance(payload, dict) else []
        items = [
            CrawlItem(
                url=str(record.get("url") or api_url),
                raw_html=str(record.get("content") or record.get("description") or ""),
                title=str(record.get("title") or ""),
                metadata={"api_url": api_url},
            )
            for record in records
        ]
        return CrawlBatch(items=items)


class PDFCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        with self._client() as client:
            response = self._get_with_retries(client, source.base_url, context="pdf:file")
        return CrawlBatch(
            items=[
                CrawlItem(
                    url=source.base_url,
                    raw_html=response.content.decode("latin-1", errors="ignore"),
                    title=source.name,
                    metadata={"content_type": response.headers.get("content-type", "application/pdf")},
                )
            ]
        )
```

- [ ] **Step 5: Add a runtime crawler resolver**

```python
def resolve_runtime_crawler(source: RuntimeSourceRecord):
    if source.crawl_method == "rss":
        return RSSCrawler()
    if source.crawl_method == "api":
        return APICrawler()
    if source.crawl_method == "pdf":
        return PDFCrawler()
    return WebCrawler()
```

- [ ] **Step 6: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawler_imports.py -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/policy_runtime/infrastructure/crawlers tests/runtime/test_runtime_crawler_imports.py
git commit -m "feat: add runtime native crawlers"
```

## Task 6: Build Runtime Crawl Dispatch and Single-Source Execution Service

**Files:**
- Create: `src/policy_runtime/domains/crawling/service.py`
- Modify: `src/policy_runtime/runtime/operations/service.py`
- Test: `tests/runtime/test_runtime_crawl_service.py`
- Test: `tests/runtime/test_operations_tasks.py`

- [ ] **Step 1: Write the failing dispatch and single-source service tests**

```python
def test_dispatch_due_crawls_returns_queued_source_ids(monkeypatch):
    monkeypatch.setattr(service, "load_due_runtime_sources", lambda session, as_of=None: [DueSource(source_id="src-1", due_reason="interval_elapsed")])
    monkeypatch.setattr(service, "enqueue_runtime_crawl_source", lambda source_id: {"source_id": source_id, "queued": True})
    result = service.dispatch_runtime_due_crawls_native()
    assert result["queued_count"] == 1
    assert result["queued_source_ids"] == ["src-1"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_service.py tests/runtime/test_operations_tasks.py -q`
Expected: FAIL because the runtime-native crawl service does not exist yet.

- [ ] **Step 3: Implement the runtime-native dispatch service**

```python
def dispatch_runtime_due_crawls_native() -> dict[str, object]:
    queued_source_ids: list[str] = []
    with SessionLocal() as session:
        due_sources = load_due_runtime_sources(session)
        for due in due_sources:
            enqueue_runtime_crawl_source(due.source_id)
            queued_source_ids.append(due.source_id)
    return {
        "queued_count": len(queued_source_ids),
        "queued_source_ids": queued_source_ids,
    }
```

- [ ] **Step 4: Implement the single-source crawl path**

```python
def crawl_runtime_source_now(source_id: str) -> dict[str, object]:
    with SessionLocal() as session:
        source = get_runtime_source(session, source_id)
        crawler = resolve_runtime_crawler(source)
        run = start_runtime_crawl_run(session, source)
        batch = crawler.crawl(source)
        created = 0
        duplicates = 0
        for item in batch.items:
            result = ingest_crawl_item(session, source_id=source.id, crawl_run_id=run.id, item=item)
            if result.created:
                created += 1
            else:
                duplicates += 1
        finish_runtime_crawl_run(session, run, fetched_count=len(batch.items), created_count=created, duplicate_count=duplicates)
        return {"source_id": source.id, "fetched_count": len(batch.items), "created_count": created, "duplicate_count": duplicates}
```

- [ ] **Step 5: Rewire `runtime/operations/service.py` dispatch away from legacy adapter**

```python
from policy_runtime.domains.crawling.service import dispatch_runtime_due_crawls_native


def dispatch_runtime_due_crawls() -> dict[str, object]:
    return dispatch_runtime_due_crawls_native()
```

- [ ] **Step 6: Update the task tests from legacy delegation to runtime-native delegation**

```python
monkeypatch.setattr(
    tasks,
    "dispatch_runtime_due_crawls",
    lambda: {"queued_count": 1, "queued_source_ids": ["src-1"]},
    raising=False,
)
assert tasks.run_runtime_crawl_dispatch() == {"queued_count": 1, "queued_source_ids": ["src-1"]}
```

- [ ] **Step 7: Run the targeted tests to verify they pass**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_service.py tests/runtime/test_operations_tasks.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add src/policy_runtime/domains/crawling/service.py src/policy_runtime/runtime/operations/service.py tests/runtime/test_runtime_crawl_service.py tests/runtime/test_operations_tasks.py
git commit -m "feat: add runtime native crawl services"
```

## Task 7: Wire CLI and Celery to Runtime-Native Crawl Tasks

**Files:**
- Modify: `src/policy_runtime/app/workers/tasks.py`
- Modify: `src/policy_runtime/app/workers/runtime_celery.py`
- Modify: `src/policy_runtime/app/cli.py`
- Test: `tests/runtime/test_integration_stubs_import.py`

- [ ] **Step 1: Write the failing task-registration and CLI contract test**

```python
def test_runtime_registers_crawl_source_task_and_cli_command():
    from policy_runtime.app.workers import tasks
    from policy_runtime.app import cli

    registered = tasks.register_tasks()
    assert tasks.run_runtime_crawl_source in registered

    parser = cli._build_parser()
    commands = parser._subparsers._group_actions[0].choices
    assert "crawl-source" in commands
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k crawl_source_task_and_cli_command -q`
Expected: FAIL because the runtime-native crawl-source task and CLI command do not exist yet.

- [ ] **Step 3: Add the runtime crawl-source task wrapper**

```python
def run_runtime_crawl_source(*, source_id: str) -> dict[str, object]:
    return crawl_runtime_source_now(source_id)


@shared_task(name="policy_runtime.runtime.operations.crawl_source")
def crawl_source_task(source_id: str) -> dict[str, object]:
    return run_runtime_crawl_source(source_id=source_id)
```

- [ ] **Step 4: Register the task and beat wiring**

```python
def register_tasks() -> list[object]:
    return [
        send_runtime_notification,
        remind_runtime_notifications,
        expire_runtime_notifications,
        run_runtime_latest_push,
        run_runtime_generated_latest_push,
        run_runtime_crawl_dispatch,
        run_runtime_crawl_source,
        run_runtime_knowledge_rebuild,
        run_runtime_notification_replay,
        run_runtime_bitable_workspace_sync,
        run_runtime_bitable_sync,
        run_runtime_ops_diagnostics,
    ]
```

- [ ] **Step 5: Add the CLI `crawl-source` command**

```python
crawl_source = subparsers.add_parser("crawl-source")
crawl_source.add_argument("--source-id", required=True)

if args.command == "crawl-source":
    print(json.dumps(run_runtime_crawl_source(source_id=args.source_id), ensure_ascii=False))
    return 0
```

- [ ] **Step 6: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k crawl_source_task_and_cli_command -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/policy_runtime/app/workers/tasks.py src/policy_runtime/app/workers/runtime_celery.py src/policy_runtime/app/cli.py tests/runtime/test_integration_stubs_import.py
git commit -m "feat: wire runtime native crawl tasks"
```

## Task 8: Remove Runtime-Time Dependency on Legacy Crawl Adapter

**Files:**
- Modify: `src/policy_runtime/infrastructure/adapters/__init__.py`
- Modify: `src/policy_runtime/infrastructure/adapters/legacy_operations.py`
- Modify: `tests/runtime/test_integration_stubs_import.py`
- Modify: `README.md`

- [ ] **Step 1: Write the failing import hygiene test**

```python
def test_runtime_operations_service_imports_without_legacy_crawl_adapter():
    import inspect
    from policy_runtime.runtime.operations import service

    source = inspect.getsource(service.dispatch_runtime_due_crawls)
    assert "legacy_operations" not in source
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k legacy_crawl_adapter -q`
Expected: FAIL because the runtime crawl dispatch path still references the legacy adapter.

- [ ] **Step 3: Remove crawl dispatch from the legacy adapter surface**

```python
from policy_runtime.domains.crawling.service import dispatch_runtime_due_crawls_native


def dispatch_runtime_due_crawls() -> dict[str, object]:
    return dispatch_runtime_due_crawls_native()
```

and verify that no crawl-path file imports `get_legacy_operations_adapter`:

```bash
rg -n "get_legacy_operations_adapter|legacy_operations" src/policy_runtime/runtime src/policy_runtime/domains/crawling src/policy_runtime/app
```

- [ ] **Step 4: Update the README to state runtime-native crawling**

```markdown
This project reuses stable substrate from `policy-insight-agent` selectively, but owns its runtime control plane and crawling pipeline:

- LLM master-router intent understanding
- hard boundaries
- runtime-native crawl scheduling and ingestion
- tool-first inventory answers
- unified evidence-answer pipeline
```

- [ ] **Step 5: Run the targeted test to verify it passes**

Run: `./.venv/bin/python -m pytest tests/runtime/test_integration_stubs_import.py -k legacy_crawl_adapter -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/infrastructure/adapters/__init__.py src/policy_runtime/infrastructure/adapters/legacy_operations.py tests/runtime/test_integration_stubs_import.py README.md
git commit -m "refactor: remove legacy crawl dispatch dependency"
```

## Task 9: Run Focused Verification for Runtime-Native Crawl Slice

**Files:**
- Test: `tests/runtime/test_runtime_crawling_models.py`
- Test: `tests/runtime/test_runtime_crawl_scheduler.py`
- Test: `tests/runtime/test_runtime_crawl_ingest.py`
- Test: `tests/runtime/test_runtime_crawl_service.py`
- Test: `tests/runtime/test_runtime_crawler_imports.py`
- Test: `tests/runtime/test_operations_tasks.py`
- Test: `tests/runtime/test_integration_stubs_import.py`

- [ ] **Step 1: Run the focused crawl slice test suite**

Run:

```bash
./.venv/bin/python -m pytest \
  tests/runtime/test_runtime_crawling_models.py \
  tests/runtime/test_runtime_crawl_scheduler.py \
  tests/runtime/test_runtime_crawl_ingest.py \
  tests/runtime/test_runtime_crawl_service.py \
  tests/runtime/test_runtime_crawler_imports.py \
  tests/runtime/test_operations_tasks.py \
  tests/runtime/test_integration_stubs_import.py -q
```

Expected: PASS

- [ ] **Step 2: Run the existing runtime smoke tests that should remain green**

Run:

```bash
./.venv/bin/python -m pytest \
  tests/app/test_runtime_api.py \
  tests/app/test_lark_route.py \
  tests/runtime/test_notification_entrypoints.py \
  tests/runtime/test_bitable_sync.py -q
```

Expected: PASS

- [ ] **Step 3: Verify Alembic migration head and import stability**

Run:

```bash
./.venv/bin/python -m alembic upgrade head
./.venv/bin/python -c "import policy_runtime.app.cli; import policy_runtime.app.workers.tasks"
```

Expected:

- Alembic completes without schema conflicts
- Python import exits successfully with code 0

- [ ] **Step 4: Commit**

```bash
git add -A
git commit -m "test: verify runtime native crawling slice"
```
