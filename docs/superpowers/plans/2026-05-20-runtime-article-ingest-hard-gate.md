# Runtime Article Ingest Hard Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop noisy crawl results from entering `policy_runtime.runtime_articles`, while preserving raw crawl traceability and adding a safe cleanup path for historical polluted article rows.

**Architecture:** Keep the existing runtime-native crawl pipeline and schema. Introduce a deterministic article-materialization decision between raw-content persistence and article creation, then add a cleanup command that removes historically invalid article rows using the same gate semantics. `runtime_raw_contents` stays as the trace layer; `runtime_articles` becomes the evidence-grade article layer.

**Tech Stack:** Python 3.12+, SQLAlchemy ORM/Core, Alembic-managed PostgreSQL schema, pytest, existing runtime crawl/domain modules, CLI/script entrypoints.

---

## File Structure

### New Files

- `src/policy_runtime/domains/crawling/materialization.py`
  Central gate for deciding whether a crawl result may create a `RuntimeArticleModel`.
- `scripts/runtime_article_cleanup.py`
  Dry-run and execute cleanup script for historically polluted `runtime_articles`.
- `tests/runtime/test_runtime_article_materialization.py`
  Gate-specific unit tests for source semantic class, missing publish time, and relevance labels.
- `tests/runtime/test_runtime_article_cleanup.py`
  Cleanup behavior tests for dry-run stats, delete execution, and idempotency.

### Modified Files

- `src/policy_runtime/domains/crawling/ingest.py`
  Persist raw content first, then create article rows only when the new materialization gate allows it.
- `src/policy_runtime/domains/crawling/relevance.py`
  Keep deterministic relevance labels aligned with hard-reject semantics.
- `src/policy_runtime/infrastructure/adapters/legacy_substrate.py`
  Continue treating `runtime_articles` as clean evidence rows and keep read-side filters aligned with ingest gate.
- `tests/runtime/test_runtime_crawl_ingest.py`
  Update ingest expectations to distinguish “raw persisted” from “article materialized”.
- `tests/runtime/test_runtime_crawl_service.py`
  Verify crawl service counts and persistence behavior under blocked inputs.
- `tests/runtime/test_operations_tasks.py`
  Keep latest-push behavior aligned with the cleaned article contract if any fixture assumptions shift.
- `docs/audits/2026-05-19-runtime-article-ingest-audit.zh-CN.md`
  Optional follow-up refresh after cleanup is executed for real; not part of initial code pass.

### Deferred / Not In This Plan

- New schema split for signal/reference feeds
- LLM-assisted crawl relevance
- Legacy product data model redesign

---

## Task 1: Add A Deterministic Article Materialization Gate

**Files:**
- Create: `src/policy_runtime/domains/crawling/materialization.py`
- Test: `tests/runtime/test_runtime_article_materialization.py`

- [ ] **Step 1: Write the failing gate tests**

```python
from policy_runtime.domains.crawling.contracts import RelevanceDiagnostics, RelevanceDecision
from policy_runtime.domains.crawling.materialization import should_materialize_runtime_article


def _decision(*, is_relevant: bool, label: str) -> RelevanceDecision:
    return RelevanceDecision(
        is_relevant=is_relevant,
        relevance_label=label,
        diagnostics=RelevanceDiagnostics(
            reason_codes=[label],
            matched_required_terms=[],
            matched_blocked_terms=[],
            time_semantics="published_at_present",
        ),
    )


def test_should_materialize_runtime_article_rejects_signal_only_source():
    assert should_materialize_runtime_article(
        source_semantic_class="signal_only",
        relevance=_decision(is_relevant=True, label="relevant"),
        published_at_present=True,
    ) is False


def test_should_materialize_runtime_article_rejects_reference_inventory_source():
    assert should_materialize_runtime_article(
        source_semantic_class="reference_inventory",
        relevance=_decision(is_relevant=True, label="relevant"),
        published_at_present=True,
    ) is False


def test_should_materialize_runtime_article_rejects_missing_published_at():
    assert should_materialize_runtime_article(
        source_semantic_class="event_news",
        relevance=_decision(is_relevant=False, label="missing_published_at"),
        published_at_present=False,
    ) is False


def test_should_materialize_runtime_article_accepts_real_event_news_article():
    assert should_materialize_runtime_article(
        source_semantic_class="event_news",
        relevance=_decision(is_relevant=True, label="relevant"),
        published_at_present=True,
    ) is True
```

- [ ] **Step 2: Run the new test file and confirm it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_article_materialization.py -q`

Expected: FAIL because `materialization.py` does not exist yet.

- [ ] **Step 3: Implement the minimal gate**

```python
from policy_runtime.domains.crawling.contracts import RelevanceDecision

_HARD_REJECT_RELEVANCE_LABELS = {
    "homepage",
    "list_page",
    "static_reference_page",
    "blocked_terms",
    "missing_required_terms",
    "missing_published_at",
    "non_daily_insight",
}
_NON_ARTICLE_SOURCE_CLASSES = {"signal_only", "reference_inventory"}


def should_materialize_runtime_article(
    *,
    source_semantic_class: str,
    relevance: RelevanceDecision,
    published_at_present: bool,
) -> bool:
    semantic_class = str(source_semantic_class or "").strip().lower()
    if semantic_class in _NON_ARTICLE_SOURCE_CLASSES:
        return False
    if not published_at_present:
        return False
    if not relevance.is_relevant:
        return False
    if str(relevance.relevance_label or "").strip() in _HARD_REJECT_RELEVANCE_LABELS:
        return False
    return True
```

- [ ] **Step 4: Run the targeted gate tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_article_materialization.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/domains/crawling/materialization.py tests/runtime/test_runtime_article_materialization.py
git commit -m "feat: add runtime article materialization gate"
```

---

## Task 2: Gate Article Creation In Ingest While Keeping Raw Content

**Files:**
- Modify: `src/policy_runtime/domains/crawling/ingest.py`
- Modify: `tests/runtime/test_runtime_crawl_ingest.py`
- Modify: `tests/runtime/test_runtime_crawl_service.py`

- [ ] **Step 1: Write the failing ingest tests**

```python
def test_ingest_crawl_item_persists_raw_but_skips_article_for_signal_only_source(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        crawl_config={"source_semantic_class": "signal_only"},
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/news/noisy",
            title="Industry conference roundup",
            raw_html="<html><body><p>Conference update.</p></body></html>",
            published_at=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
            crawl_metadata={"source_semantic_class": "signal_only"},
        ),
    )

    assert result.created is True
    assert session.get(RuntimeRawContentModel, result.raw_content_id) is not None
    assert result.article_id == ""
    assert session.scalars(select(RuntimeArticleModel)).all() == []
```

```python
def test_ingest_crawl_item_persists_raw_but_skips_article_for_missing_published_at(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        crawl_config={"source_semantic_class": "event_news"},
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    result = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/news/no-published-at",
            title="Regulator notice without time",
            raw_html="<html><body><p>Notice body.</p></body></html>",
            crawl_metadata={"source_semantic_class": "event_news"},
        ),
    )

    assert result.created is True
    assert session.get(RuntimeRawContentModel, result.raw_content_id) is not None
    assert result.article_id == ""
```

- [ ] **Step 2: Run the targeted ingest tests and confirm they fail**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_ingest.py -q`

Expected: FAIL because ingest currently always creates an article row after raw persistence.

- [ ] **Step 3: Implement minimal ingest gating**

```python
from sqlalchemy import select

from policy_runtime.domains.crawling.materialization import should_materialize_runtime_article
from policy_runtime.domains.crawling.validation import resolve_source_semantic_class
from policy_runtime.infrastructure.db.models import RuntimeArticleModel, RuntimeRawContentModel, RuntimeSourceModel


def _source_semantic_class(session: Session, *, source_id: str, crawl_metadata: dict[str, Any]) -> str:
    metadata_value = str(crawl_metadata.get("source_semantic_class") or "").strip()
    if metadata_value:
        return metadata_value
    source = session.get(RuntimeSourceModel, source_id)
    if source is None:
        return ""
    crawl_config = json.loads(source.crawl_config_json or "{}")
    return resolve_source_semantic_class(crawl_config, {"name": source.name})
```

```python
raw_content = RuntimeRawContentModel(...)
session.add(raw_content)
session.flush()

semantic_class = _source_semantic_class(session, source_id=source_id, crawl_metadata=item.crawl_metadata)
should_materialize = should_materialize_runtime_article(
    source_semantic_class=semantic_class,
    relevance=relevance,
    published_at_present=item.published_at is not None,
)
if not should_materialize:
    return IngestResult(
        created=True,
        raw_content_id=raw_content.id,
        article_id="",
        title=title,
        canonical_url=canonical_url,
        content_hash=content_hash,
    )

article = RuntimeArticleModel(...)
```

- [ ] **Step 4: Run the targeted ingest and crawl-service tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/policy_runtime/domains/crawling/ingest.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py
git commit -m "feat: gate runtime article materialization"
```

---

## Task 3: Add Historical Cleanup Dry-Run And Execute Modes

**Files:**
- Create: `scripts/runtime_article_cleanup.py`
- Create: `tests/runtime/test_runtime_article_cleanup.py`

- [ ] **Step 1: Write the failing cleanup tests**

```python
def test_runtime_article_cleanup_dry_run_groups_polluted_rows(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    create_runtime_article_fixture(
        session,
        source_semantic_class="signal_only",
        title="Signal item",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
    )
    create_runtime_article_fixture(
        session,
        source_semantic_class="reference_inventory",
        title="Reference page",
        published_at=datetime(2026, 5, 20, 9, 5, tzinfo=UTC),
        relevance_label="relevant",
    )
    create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Missing published time row",
        published_at=None,
        relevance_label="missing_published_at",
    )
    report = build_runtime_article_cleanup_report(session)
    assert report["totals"]["signal_only"] == 1
    assert report["totals"]["reference_inventory"] == 1
    assert report["totals"]["missing_published_at"] == 1
    assert report["totals"]["delete_candidates"] == 3
```

```python
def test_runtime_article_cleanup_execute_deletes_only_article_rows(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    create_runtime_article_fixture(
        session,
        source_semantic_class="signal_only",
        title="Signal item",
        published_at=datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        relevance_label="relevant",
    )
    create_runtime_article_fixture(
        session,
        source_semantic_class="reference_inventory",
        title="Reference page",
        published_at=datetime(2026, 5, 20, 9, 5, tzinfo=UTC),
        relevance_label="relevant",
    )
    create_runtime_article_fixture(
        session,
        source_semantic_class="event_news",
        title="Missing published time row",
        published_at=None,
        relevance_label="missing_published_at",
    )
    deleted = execute_runtime_article_cleanup(session)
    assert deleted == 3
    assert session.scalars(select(RuntimeArticleModel)).all() == []
    assert len(session.scalars(select(RuntimeRawContentModel)).all()) == 3
```

- [ ] **Step 2: Run the cleanup test file and confirm it fails**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_article_cleanup.py -q`

Expected: FAIL because cleanup helpers do not exist yet.

- [ ] **Step 3: Implement the cleanup helpers and CLI script**

```python
def classify_runtime_article_for_cleanup(row: dict) -> str | None:
    if row["source_semantic_class"] == "signal_only":
        return "signal_only"
    if row["source_semantic_class"] == "reference_inventory":
        return "reference_inventory"
    if not row["published_at"]:
        return "missing_published_at"
    if row["relevance_label"] in _HARD_REJECT_RELEVANCE_LABELS:
        return "hard_relevance_reject"
    return None
```

```python
def execute_runtime_article_cleanup(session: Session) -> int:
    rows = _candidate_rows(session)
    ids = [row["article_id"] for row in rows if classify_runtime_article_for_cleanup(row)]
    if ids:
        session.execute(
            sa.delete(RuntimeArticleModel).where(RuntimeArticleModel.id.in_(ids))
        )
    return len(ids)
```

```python
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    with SessionLocal() as session:
        if args.execute:
            deleted = execute_runtime_article_cleanup(session)
            session.commit()
            print(json.dumps({"mode": "execute", "deleted": deleted}, ensure_ascii=False))
        else:
            report = build_runtime_article_cleanup_report(session)
            print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
```

- [ ] **Step 4: Run the cleanup tests again**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_article_cleanup.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/runtime_article_cleanup.py tests/runtime/test_runtime_article_cleanup.py
git commit -m "feat: add runtime article cleanup script"
```

---

## Task 4: Verify Full Runtime Contract Still Holds

**Files:**
- Modify: `tests/domains/test_policy_events_repository.py`
- Modify: `tests/runtime/test_operations_tasks.py`
- Modify: `src/policy_runtime/infrastructure/adapters/legacy_substrate.py` (only if test drift shows a gap)

- [ ] **Step 1: Add or update contract tests**

```python
def test_recent_query_contract_only_reads_materialized_article_rows(monkeypatch):
    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            return [
                {
                    "event_id": "evt-good-1",
                    "country": "NG",
                    "title": "Federal gaming bill",
                    "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于市场准入限制。",
                    "source_url": "https://example.com/ng/bill",
                    "source_name": "Nigeria Gaming Authority",
                    "source_kind": "government_body",
                    "institution_role": "regulator",
                    "source_semantic_class": "event_news",
                    "published_at": "2026-05-20T09:00:00Z",
                },
                {
                    "event_id": "evt-bad-1",
                    "country": "NG",
                    "title": "Industry conference roundup",
                    "summary": "Conference and awards recap.",
                    "source_url": "https://example.com/ng/conference",
                    "source_name": "Industry Signal Weekly",
                    "source_kind": "signal_only",
                    "institution_role": "trade_publication",
                    "source_semantic_class": "signal_only",
                    "published_at": "2026-05-20T08:00:00Z",
                },
            ]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )
    records = search_policy_events(
        "尼日利亚最新有什么新闻",
        country_scope=["NG"],
        time_scope="latest",
    )
    assert [record["event_id"] for record in records] == ["evt-good-1"]
```

```python
def test_generate_runtime_latest_push_ignores_rows_that_would_fail_cleanup(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.operations.service.get_policy_substrate_adapter",
        lambda: type(
            "_Adapter",
            (),
            {
                "list_recent_policy_events_by_countries": staticmethod(
                    lambda *, country_codes, limit: [
                        {
                            "event_id": "evt-good-1",
                            "country": "NG",
                            "title": "Federal gaming bill",
                            "summary": "宣布新的博彩牌照规则调整。",
                            "source_url": "https://example.com/ng/bill",
                            "source_name": "Nigeria Gaming Authority",
                            "source_kind": "government_body",
                            "institution_role": "regulator",
                            "source_semantic_class": "event_news",
                            "published_at": "2026-05-20T09:00:00Z",
                        },
                        {
                            "event_id": "evt-bad-1",
                            "country": "NG",
                            "title": "Conference roundup",
                            "summary": "行业会议与颁奖活动。",
                            "source_url": "https://example.com/ng/conference",
                            "source_name": "Industry Signal Weekly",
                            "source_kind": "signal_only",
                            "institution_role": "trade_publication",
                            "source_semantic_class": "signal_only",
                            "published_at": "2026-05-20T08:00:00Z",
                        },
                    ]
                )
            },
        )()
    )
    monkeypatch.setattr(
        "policy_runtime.runtime.operations.service.build_notification_service",
        lambda: type(
            "_Service",
            (),
            {
                "send_notification": staticmethod(
                    lambda request: type(
                        "_Result",
                        (),
                        {"notification_id": "n1", "group_message_id": "m1"},
                    )()
                )
            },
        )()
    )
    result = generate_runtime_latest_push(chat_id="oc_test")
    assert result["item_count"] == 1
```

- [ ] **Step 2: Run the contract-focused test subset and confirm any failure shape**

Run: `./.venv/bin/python -m pytest tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: Either PASS immediately or fail on fixture assumptions that still rely on polluted article semantics.

- [ ] **Step 3: Apply the minimal code adjustment only if needed**

```python
# Keep read-side filters aligned with ingest hard gate, but do not broaden behavior.
```

- [ ] **Step 4: Re-run the contract subset**

Run: `./.venv/bin/python -m pytest tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py src/policy_runtime/infrastructure/adapters/legacy_substrate.py
git commit -m "test: align runtime evidence consumers with article gate"
```

---

## Task 5: Run End-To-End Verification And Prepare Cleanup Execution Notes

**Files:**
- Modify: `docs/audits/2026-05-19-runtime-article-ingest-audit.zh-CN.md` (only after real cleanup execution)
- Optional output: terminal report from `scripts/runtime_article_cleanup.py --dry-run`

- [ ] **Step 1: Run the full targeted verification suite**

Run: `./.venv/bin/python -m pytest tests/runtime/test_runtime_article_materialization.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py tests/runtime/test_runtime_article_cleanup.py tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py -q`

Expected: PASS.

- [ ] **Step 2: Run cleanup in dry-run mode against the real runtime database**

Run: `./.venv/bin/python scripts/runtime_article_cleanup.py`

Expected: Prints grouped counts for `signal_only`, `reference_inventory`, `missing_published_at`, and total delete candidates without mutating data.

- [ ] **Step 3: Review dry-run output against the audit baseline**

Expected:
- delete candidates should be close to the audit baseline of 162 polluted article rows
- no evidence of valid `event_news + published_at + relevant` rows being targeted

- [ ] **Step 4: Execute cleanup only after manual confirmation**

Run: `./.venv/bin/python scripts/runtime_article_cleanup.py --execute`

Expected: Deletes only polluted `runtime_articles` rows; `runtime_raw_contents` remain intact.

- [ ] **Step 5: Re-run the dry-run command to verify idempotency**

Run: `./.venv/bin/python scripts/runtime_article_cleanup.py`

Expected: Zero delete candidates or only rows newly created after the code change.

- [ ] **Step 6: Commit**

```bash
git add src/policy_runtime/domains/crawling/materialization.py src/policy_runtime/domains/crawling/ingest.py scripts/runtime_article_cleanup.py tests/runtime/test_runtime_article_materialization.py tests/runtime/test_runtime_crawl_ingest.py tests/runtime/test_runtime_crawl_service.py tests/runtime/test_runtime_article_cleanup.py tests/domains/test_policy_events_repository.py tests/runtime/test_operations_tasks.py
git commit -m "feat: hard gate runtime article ingest and add cleanup path"
```
