# Runtime Evidence Gate Convergence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 收敛 runtime 证据准入、legacy 桥接与 recent fallback 语义，消除 duplicate 绕门、桥接重复和具体问题漂移回答。

**Architecture:** 以 `runtime_articles` 作为唯一证据文章层，`runtime_raw_contents` 作为抓取痕迹层。ingest 统一决定 article 物化，legacy bridge 只桥接已物化 article，repository fallback 只在 generic recent query 下触发。

**Tech Stack:** Python, SQLAlchemy, pytest, PostgreSQL-compatible SQL, runtime crawl pipeline

---

### Task 1: 锁死 duplicate 分支的 article 准入

**Files:**
- Modify: `src/policy_runtime/domains/crawling/ingest.py`
- Test: `tests/runtime/test_runtime_crawl_ingest.py`

- [ ] **Step 1: 写 duplicate 不得补建 article 的失败测试**

```python
def test_ingest_duplicate_raw_without_article_does_not_backfill_article(tmp_path: Path) -> None:
    session = _build_crawl_session(tmp_path)
    source = _create_source(
        session,
        crawl_config_json=json.dumps(
            {
                "required_terms": ["gaming board"],
                "source_semantic_class": "event_news",
            }
        ),
    )
    crawl_run = _create_crawl_run(session, source_id=source.id)

    first = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/market-update",
            raw_html="<html><body><p>General market update.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={},
        ),
    )

    duplicate = ingest_crawl_item(
        session=session,
        source_id=source.id,
        crawl_run_id=crawl_run.id,
        item=CrawlItemPayload(
            url="https://example.com/articles/market-update",
            raw_html="<html><body><p>General market update.</p></body></html>",
            published_at=datetime(2026, 5, 18, 10, 30, tzinfo=UTC),
            crawl_metadata={},
        ),
    )

    article_rows = session.scalars(select(RuntimeArticleModel)).all()

    assert first.rejected is True
    assert duplicate.created is False
    assert duplicate.article_id == ""
    assert article_rows == []
```

- [ ] **Step 2: 跑单测确认当前失败**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_runtime_crawl_ingest.py::test_ingest_duplicate_raw_without_article_does_not_backfill_article -v`
Expected: FAIL，当前 duplicate 分支会错误补建 article 或返回非空 `article_id`

- [ ] **Step 3: 用最小实现锁死 duplicate 逻辑**

```python
def _build_duplicate_result(..., effective_metadata: dict[str, Any], ...) -> IngestResult:
    existing_article = session.scalar(
        select(RuntimeArticleModel)
        .where(RuntimeArticleModel.raw_content_id == raw_content.id)
        .limit(1)
    )
    if existing_article is None:
        return IngestResult(
            created=False,
            raw_content_id=raw_content.id,
            article_id="",
            title=raw_content.title,
            canonical_url=canonical_url,
            content_hash=raw_content.content_hash,
            rejected=True,
            rejection_reason="duplicate_raw_without_article",
        )
    return IngestResult(
        created=False,
        raw_content_id=raw_content.id,
        article_id=existing_article.id,
        title=existing_article.title,
        canonical_url=canonical_url,
        content_hash=raw_content.content_hash,
    )
```

- [ ] **Step 4: 跑 ingest 相关测试确认通过**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_runtime_crawl_ingest.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/domains/crawling/ingest.py tests/runtime/test_runtime_crawl_ingest.py
git commit -m "fix: prevent duplicate ingest from bypassing article gate"
```

### Task 2: 收紧 legacy bridge，避免 URL 桥接 fan-out

**Files:**
- Modify: `src/policy_runtime/infrastructure/adapters/legacy_substrate.py`
- Test: `tests/domains/test_policy_events_repository.py`

- [ ] **Step 1: 写 bridge 只选一条 runtime article 的失败测试**

```python
def test_search_policy_events_sql_uses_single_runtime_bridge_row(monkeypatch):
    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "join lateral (" in lowered
        assert "order by ra.published_at desc nulls last" in lowered
        assert "limit 1" in lowered
        assert "join policy_runtime.runtime_articles ra" in lowered

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession([], validate_sql=validate_sql),
    )

    LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )
```

- [ ] **Step 2: 跑单测确认当前失败**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/domains/test_policy_events_repository.py::test_search_policy_events_sql_uses_single_runtime_bridge_row -v`
Expected: FAIL，当前 SQL 还是直接 join runtime raw/article

- [ ] **Step 3: 改 bridge SQL 为 lateral 单条桥接**

```python
def _policy_event_from_clause() -> sa.TextClause:
    return sa.text(
        f"""
        {_table("policy_events")} pe
        join {_table("event_sources")} es on es.event_id = pe.id
        join {_table("cleaned_articles")} ca on ca.id = es.article_id
        join {_table("sources")} s on s.id = es.source_id
        join {_table("raw_contents")} rc on rc.id = ca.raw_content_id
        join lateral (
            select rrc.canonical_url as runtime_canonical_url,
                   ra.raw_content_id as runtime_raw_content_id,
                   ra.title as runtime_title,
                   ra.clean_text as runtime_clean_text,
                   ra.published_at as runtime_published_at,
                   ra.is_relevant as runtime_is_relevant
            from policy_runtime.runtime_raw_contents rrc
            join policy_runtime.runtime_articles ra on ra.raw_content_id = rrc.id
            where regexp_replace(lower(coalesce(rrc.canonical_url, '')), '/+$', '', 'g')
                = regexp_replace(lower(coalesce(rc.canonical_url, rc.url, '')), '/+$', '', 'g')
            order by ra.published_at desc nulls last, rrc.collected_at desc nulls last, ra.id desc
            limit 1
        ) runtime_bridge on true
        """
    )
```

- [ ] **Step 4: 跑 repository 相关测试确认通过**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/domains/test_policy_events_repository.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/infrastructure/adapters/legacy_substrate.py tests/domains/test_policy_events_repository.py
git commit -m "fix: make runtime legacy bridge deterministic"
```

### Task 3: 把 recent-country fallback 收紧到 generic recent query

**Files:**
- Modify: `src/policy_runtime/domains/policy_events/repository.py`
- Test: `tests/domains/test_policy_events_repository.py`

- [ ] **Step 1: 写具体问题不得 fallback 的失败测试**

```python
def test_search_policy_events_does_not_fallback_for_specific_recent_query(monkeypatch):
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(self, **kwargs) -> list[dict]:
            calls.append("search")
            return []

        def list_recent_policy_events_by_countries(self, **kwargs) -> list[dict]:
            calls.append("recent")
            return [{"event_id": "evt-1"}]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚博彩税调整这条动态的核心事实是什么",
        country_scope=["NG"],
        time_scope="recent",
    )

    assert records == []
    assert calls == ["search"]
```

- [ ] **Step 2: 跑单测确认当前失败**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/domains/test_policy_events_repository.py::test_search_policy_events_does_not_fallback_for_specific_recent_query -v`
Expected: FAIL，当前逻辑仍会调用 `recent`

- [ ] **Step 3: 实现 generic recent query 判定**

```python
_GENERIC_RECENT_QUERY_TERMS = (
    "最近",
    "最新",
    "动态",
    "新闻",
    "监管动向",
)


def _is_generic_recent_query(query_terms: list[str]) -> bool:
    joined = " ".join(str(term or "").strip().lower() for term in query_terms)
    if not joined:
        return False
    has_recent = any(term in joined for term in ("最近", "最新", "recent", "latest"))
    has_generic_target = any(term in joined for term in ("动态", "新闻", "动向", "news"))
    has_specific_referent = any(term in joined for term in ("核心事实", "知识结论", "影响", "要求", "法案"))
    return has_recent and has_generic_target and not has_specific_referent


def _should_retry_recent_country_lookup(..., query_terms: list[str], ...) -> bool:
    if time_scope not in {"recent", "latest"}:
        return False
    if not country_codes:
        return False
    return _is_generic_recent_query(query_terms)
```

- [ ] **Step 4: 跑 repository 测试确认通过**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/domains/test_policy_events_repository.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/domains/policy_events/repository.py tests/domains/test_policy_events_repository.py
git commit -m "fix: restrict recent fallback to generic queries"
```

### Task 4: 回归 evidence-answer 去重与稳定性

**Files:**
- Modify: `src/policy_runtime/runtime/executors/evidence_answer.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`

- [ ] **Step 1: 补一条跨 bridge 重复 URL 仍稳定选 top1 的测试**

```python
def test_evidence_answer_pipeline_keeps_latest_record_after_bridge_dedup(monkeypatch):
    monkeypatch.setattr(
        evidence_answer,
        "retrieve_candidate_events",
        lambda _query, **_kwargs: [
            {
                "event_id": "evt-old",
                "country": "尼日利亚",
                "title": "Older record",
                "summary": "较早旧记录。",
                "source_url": "https://example.com/ng/latest",
                "published_at": "2026-05-01T08:00:00Z",
            },
            {
                "event_id": "evt-new",
                "country": "尼日利亚",
                "title": "Latest record",
                "summary": "最新记录。",
                "source_url": "https://example.com/ng/latest/",
                "published_at": "2026-05-15T08:00:00Z",
            },
        ],
    )

    result = evidence_answer.execute_evidence_answer(
        "尼日利亚最近有什么新闻",
        answer_mode="briefing",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert "最新记录" in result.answer
    assert result.citations[0]["event_id"] == "evt-new"
```

- [ ] **Step 2: 跑单测确认当前行为**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/pipeline/test_evidence_answer_pipeline.py::test_evidence_answer_pipeline_keeps_latest_record_after_bridge_dedup -v`
Expected: 根据当前实现决定 pass/fail；若 fail，则作为本任务保护网

- [ ] **Step 3: 必要时按发布时间稳定 dedup**

```python
ranked = rank_events(...)
deduplicated = _deduplicate_ranked_events(ranked)
deduplicated.sort(
    key=lambda event: str(event.get("published_at") or ""),
    reverse=True,
)
sliced = slice_events(deduplicated, limit=5)
```

- [ ] **Step 4: 跑 pipeline 测试确认通过**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py -v`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add src/policy_runtime/runtime/executors/evidence_answer.py tests/pipeline/test_evidence_answer_pipeline.py
git commit -m "test: stabilize evidence answer dedup ordering"
```

### Task 5: 全链路回归验证

**Files:**
- Modify: `docs/runtime-business-flow.md`
- Test: `tests/runtime/test_runtime_crawl_ingest.py`
- Test: `tests/domains/test_policy_events_repository.py`
- Test: `tests/pipeline/test_evidence_answer_pipeline.py`
- Test: `tests/runtime/test_runtime_crawl_service.py`

- [ ] **Step 1: 同步业务流程文档中的语义**

```markdown
- `runtime_raw_contents`：抓取痕迹层，可保留被拒绝物化的内容。
- `runtime_articles`：唯一证据文章层，只接收通过 hard gate 的文章。
- `recent fallback`：仅适用于 generic recent query，不适用于具体 referential 问题。
```

- [ ] **Step 2: 跑 targeted regression**

Run: `cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/pytest tests/runtime/test_runtime_crawl_ingest.py tests/domains/test_policy_events_repository.py tests/pipeline/test_evidence_answer_pipeline.py tests/pipeline/test_knowledge_answer_pipeline.py tests/runtime/test_runtime_crawl_service.py -v`
Expected: PASS

- [ ] **Step 3: 如有真实环境，补跑一轮典型查询**

Run:
`cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/python -m policy_runtime.app.cli query "坦桑尼亚最近有哪些博彩动态"`
`cd /Users/yuqiao/policy-insight-runtime && ./.venv/bin/python -m policy_runtime.app.cli query "这条动态的核心事实是什么"`

Expected:
- 第一条返回该国 recent 结果
- 第二条在缺 referent 时不错误跳到别国或同国另一条无关新闻

- [ ] **Step 4: 提交**

```bash
cd /Users/yuqiao/policy-insight-runtime
git add docs/runtime-business-flow.md
git commit -m "docs: align runtime evidence gate flow"
```
