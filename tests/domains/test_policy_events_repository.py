from policy_runtime.domains.policy_events.repository import (
    _country_codes_from_scope,
    _search_event_by_focus_id,
    _searchable_query_terms,
    normalize_event_record,
    search_policy_events,
)
from policy_runtime.infrastructure.adapters.legacy_substrate import (
    LegacyPolicySubstrateAdapter,
)


class _FakeMappingsResult:
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _SchemaAwareSession:
    def __init__(self, rows: list[dict], *, validate_sql):
        self._rows = rows
        self._validate_sql = validate_sql

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, query, params=None):
        compiled_params = {}
        if hasattr(query, "compile"):
            compiled_params = dict(query.compile().params)
        merged_params = dict(compiled_params)
        merged_params.update(params or {})
        self._validate_sql(str(query), merged_params)
        return _FakeMappingsResult(self._rows)


def test_normalize_event_record_exposes_event_source_article_semantics():
    record = normalize_event_record(
        {
            "event_id": "  evt-123  ",
            "country": "  TZ  ",
            "title": "  Licensing notice  ",
            "summary": "  New licensing rule issued.  ",
            "source_url": " https://regulator.example/tz/licensing ",
            "source_name": "  Tanzania Gaming Board  ",
            "source_tier": "  t1  ",
            "article_title": "  Board notice  ",
        }
    )

    assert record == {
        "event_id": "evt-123",
        "country": "TZ",
        "title": "Licensing notice",
        "summary": "New licensing rule issued.",
        "source_url": "https://regulator.example/tz/licensing",
        "source_name": "Tanzania Gaming Board",
        "source_tier": "t1",
        "article_title": "Board notice",
    }


def test_search_policy_events_queries_runtime_schema_for_latest_country_news(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Lagos Assembly adopts recommendations",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于市场准入限制。",
            "source_url": "https://example.com/ng/assembly",
            "source_name": "Lagos State House of Assembly",
            "source_tier": "t1",
            "article_title": "LAGOS ASSEMBLY ADOPTS COMM’T RECOMMENDATIONS",
            "published_at": "2026-04-28 16:29:00+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "pe.id::text as event_id" in lowered
        assert "runtime_bridge.title" in lowered
        assert "s.name" in lowered
        assert "runtime_bridge.runtime_canonical_url" in lowered
        assert "policy_runtime.runtime_articles" in lowered
        assert "policy_runtime.runtime_raw_contents" in lowered
        assert "runtime_bridge.clean_text" in lowered
        assert "runtime_bridge.title" in lowered
        assert "runtime_bridge.published_at" in lowered
        assert "regexp_replace" in lowered
        assert "cast(es.source_tier as text)" in lowered or "es.source_tier::text" in lowered
        assert "published_at" in lowered
        assert "cast(runtime_bridge.published_at as text)" in lowered or "runtime_bridge.published_at::text" in lowered
        assert "exists (" in lowered
        assert "unnest(ca.countries)" in lowered
        assert "c.code::text" in lowered or "cast(c.code as text)" in lowered
        assert "runtime_bridge.published_at desc nulls last" in lowered
        assert "coalesce(event_title" not in lowered
        assert "coalesce(article_title" not in lowered
        assert "coalesce(source_name" not in lowered
        assert "raw_url" not in lowered
        assert "NG" in params.values()

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = search_policy_events(
        "尼日利亚最新有什么新闻",
        focus_terms=["尼日利亚", "最新新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert records == expected_rows


def test_search_event_by_focus_id_supports_runtime_article_focus_id(monkeypatch):
    expected_rows = [
        {
            "event_id": "runtime-article:evt-ng-1",
            "country": "NG",
            "title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
            "summary": "这是一篇关于尼日利亚博彩行业增长、治理平衡与市场演进的最新洞察。",
            "source_url": "https://example.com/ng/evolving-gaming-landscape",
            "source_name": "iGaming Afrika Nigeria Gambling News",
            "source_kind": "market_media",
            "institution_role": "market_observer",
            "source_semantic_class": "event_news",
            "source_tier": "t2",
            "article_title": "Gift Tuadibofa on Balancing Growth and Governance: Inside Nigeria’s Evolving Gaming Landscape",
            "published_at": "2026-05-13T14:01:00Z",
        }
    ]

    class _Adapter:
        def get_policy_event_by_focus_id(self, _focus_id: str) -> list[dict]:
            return []

        def get_runtime_article_by_focus_id(self, focus_id: str) -> list[dict]:
            assert focus_id == "runtime-article:evt-ng-1"
            return expected_rows

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = _search_event_by_focus_id("runtime-article:evt-ng-1")

    assert records == expected_rows


def test_searchable_query_terms_strip_generic_latest_news_wrappers():
    assert _searchable_query_terms(
        ["尼日利亚最新有什么新闻", "尼日利亚", "最新新闻"],
        ["NG"],
    ) == []
    assert _searchable_query_terms(
        ["坦桑尼亚最近有哪些监管动态", "坦桑尼亚", "监管", "动态"],
        ["TZ"],
    ) == ["监管"]
    assert _searchable_query_terms(
        ["根据坦桑尼亚最近的博彩动态，可以归纳出什么知识结论", "坦桑尼亚", "博彩", "动态"],
        ["TZ"],
    ) == ["博彩"]
    assert _searchable_query_terms(
        [
            "请根据坦桑尼亚监管机构最近的博彩动态，给我一个知识结论",
            "监管机构",
            "博彩",
            "监管",
        ],
        ["TZ"],
    ) == ["监管机构", "博彩", "监管"]
    assert _searchable_query_terms(
        [
            "尼日利亚最近新闻里能提炼出什么认知",
            "尼日利亚",
            "最近新闻",
            "认知提炼",
        ],
        ["NG"],
    ) == []
    assert _searchable_query_terms(
        [
            "尼日利亚最近公开事件的 factual answer 给我",
            "factual",
            "answer",
            "给我",
        ],
        ["NG"],
    ) == []
    assert _searchable_query_terms(
        ["肯尼亚最近政策更新的核心事实是什么", "肯尼亚", "政策更新"],
        ["KE"],
    ) == []


def test_country_codes_from_scope_accepts_codes_and_names():
    assert _country_codes_from_scope(["NG"]) == ["NG"]
    assert _country_codes_from_scope(["尼日利亚"]) == ["NG"]
    assert _country_codes_from_scope(["nigeria"]) == ["NG"]


def test_search_policy_events_returns_bootstrap_records_with_realistic_source_contract():
    records = search_policy_events("坦桑尼亚最近有哪些监管动态")

    assert records
    assert any(record["country"] == "TZ" for record in records)
    assert all(record["event_id"] for record in records)
    assert all(record["summary"] for record in records)
    assert all(record["source_url"].startswith("https://") for record in records)
    assert all(record["source_name"] for record in records)


def test_search_policy_events_prefers_focus_terms_and_country_scope_in_bootstrap_records(monkeypatch):
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append("search")
            return []

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )
    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository._bootstrap_policy_event_records",
        lambda *_args, **_kwargs: [
            {
                "event_id": "bootstrap-tz-1",
                "country": "TZ",
                "title": "Bootstrap record",
                "summary": "坦桑尼亚政府政策来源 bootstrap 已纳入 runtime 只读证据候选。",
                "source_url": "https://bootstrap.example/tz",
                "source_name": "Bootstrap",
                "article_title": "Bootstrap source bootstrap",
            }
        ],
    )

    records = search_policy_events(
        "最近有什么动态",
        focus_terms=["牌照", "监管"],
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert records == []
    assert calls == ["search"]


def test_search_policy_events_uses_country_scope_real_event_fallback_when_terms_are_too_abstract(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-knowledge-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "Central gaming bill",
            "published_at": "2026-03-10 10:05:58+00:00",
        }
    ]

    calls: list[dict[str, object]] = []

    class _FallbackSession(_SchemaAwareSession):
        def execute(self, query, params=None):
            compiled_params = {}
            if hasattr(query, "compile"):
                compiled_params = dict(query.compile().params)
            merged_params = dict(compiled_params)
            merged_params.update(params or {})
            calls.append({"sql": str(query).lower(), "params": merged_params})
            return _FakeMappingsResult(expected_rows)

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _FallbackSession(expected_rows, validate_sql=lambda _sql, _params: None),
    )

    records = search_policy_events(
        "尼日利亚最近新闻里能提炼出什么认知",
        focus_terms=["尼日利亚", "最近新闻", "认知提炼"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert records == expected_rows
    assert calls
    assert any("match_score" in call["sql"] for call in calls)


def test_search_policy_events_uses_recent_country_fallback_for_generic_term_when_primary_query_has_no_rows(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ug-1",
            "country": "UG",
            "title": "Uganda regulator update",
            "summary": "乌干达 博彩政策事件：综合 1 个来源判断，此事件属于监管动态。",
            "source_url": "https://example.com/ug/regulator-update",
            "source_name": "Uganda Regulator",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_tier": "t1",
            "article_title": "Uganda regulator update",
            "published_at": "2026-05-18T10:00:00Z",
        }
    ]
    calls: list[tuple[str, object]] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append(("search", searchable_terms))
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("recent", country_codes))
            return expected_rows

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "乌干达最近有什么合规相关新闻",
        focus_terms=["乌干达", "合规", "新闻"],
        country_scope=["乌干达"],
        time_scope="recent",
    )

    assert records == expected_rows
    assert calls == [("search", ["合规"]), ("recent", ["UG"])]


def test_search_policy_events_uses_recent_country_fallback_for_cjk_domain_term_when_primary_query_has_no_rows(
    monkeypatch,
):
    expected_rows = [
        {
            "event_id": "evt-real-tz-1",
            "country": "TZ",
            "title": "GBT licensing suspension",
            "summary": "坦桑尼亚 博彩政策事件：综合 1 个来源判断，此事件属于牌照暂停。",
            "source_url": "https://example.com/tz/licensing-suspension",
            "source_name": "Gaming Board of Tanzania",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_tier": "t1",
            "article_title": "GBT licensing suspension",
            "published_at": "2026-04-10T00:00:00Z",
        }
    ]
    calls: list[tuple[str, object]] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append(("search", searchable_terms))
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("recent", country_codes))
            return expected_rows

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "坦桑尼亚最近有哪些博彩动态",
        country_scope=["TZ"],
        time_scope="latest",
    )

    assert records == expected_rows
    assert calls == [("search", ["博彩"]), ("recent", ["TZ"])]


def test_search_policy_events_does_not_fallback_for_specific_recent_query(monkeypatch):
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append("search")
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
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


def test_search_policy_events_prefers_adapter_backed_records_over_bootstrap(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-adapter-1",
            "country": "NG",
            "title": "Federal gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 2 个来源判断，此事件属于市场准入限制。",
            "source_url": "https://example.com/ng/bill",
            "source_name": "Nigeria Gaming Authority",
            "source_tier": "t1",
            "article_title": "Federal gaming bill",
            "published_at": "2026-05-01T10:00:00Z",
        }
    ]
    bootstrap_rows = [
        {
            "event_id": "bootstrap-ng-1",
            "country": "NG",
            "title": "Bootstrap record",
            "summary": "尼日利亚政府政策来源 bootstrap 已纳入 runtime 只读证据候选。",
            "source_url": "https://bootstrap.example/ng",
            "source_name": "Bootstrap",
            "article_title": "Bootstrap source bootstrap",
        }
    ]
    captured: dict[str, object] = {}

    class _Adapter:
        def get_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
            captured["focus_id"] = focus_id
            return []

        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            captured["searchable_terms"] = searchable_terms
            captured["country_codes"] = country_codes
            captured["time_scope"] = time_scope
            captured["limit"] = limit
            return expected_rows

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            raise AssertionError("generic recent fallback should not run when primary adapter search returns rows")

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )
    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository._bootstrap_policy_event_records",
        lambda *_args, **_kwargs: bootstrap_rows,
    )

    records = search_policy_events(
        "尼日利亚最新有什么新闻",
        focus_terms=["尼日利亚", "最新新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert records == expected_rows
    assert captured == {
        "searchable_terms": [],
        "country_codes": ["NG"],
        "time_scope": "latest",
        "limit": 20,
    }


def test_search_policy_events_supplements_sparse_runtime_bridge_with_vetted_legacy_rows(monkeypatch):
    runtime_rows = [
        {
            "event_id": "evt-runtime-ng-1",
            "country": "NG",
            "title": "THE CENTRAL GAMING BILL",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/central-gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26T10:40:56Z",
        }
    ]
    legacy_rows = [
        {
            "event_id": "evt-runtime-ng-1",
            "country": "NG",
            "title": "THE CENTRAL GAMING BILL",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/central-gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26T10:40:56Z",
        },
        {
            "event_id": "evt-legacy-ng-2",
            "country": "NG",
            "title": "Nigeria removes VAT on betting stakes under new tax law - Focus Gaming News",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；Tier-1 影响评级为中；关键词包括 nigeria, ng, betting, vat。",
            "source_url": "https://example.com/ng/remove-vat-betting",
            "source_name": "FocusGN Africa",
            "source_kind": "industry_media",
            "institution_role": "trade_publication",
            "source_tier": "t1",
            "article_title": "Nigeria removes VAT on betting stakes under new tax law - Focus Gaming News",
            "published_at": "2026-01-15T08:00:00Z",
        },
        {
            "event_id": "evt-noise-ng-3",
            "country": "NG",
            "title": "Industrial chemical may trigger hormone-sensitive cancers",
            "summary": "The source reports a Nigerian researcher calling for stronger regulation of PFOS due to health risks, but it does not describe any gambling-related policy change.",
            "source_url": "https://example.com/ng/pfos",
            "source_name": "Vanguard Nigeria",
            "source_kind": "industry_media",
            "institution_role": "trade_publication",
            "source_tier": "t2",
            "article_title": "Industrial chemical may trigger hormone-sensitive cancers",
            "published_at": "2026-05-10T10:05:58Z",
        },
    ]
    calls: list[tuple[str, object]] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append(("search", searchable_terms, country_codes, time_scope, limit))
            return runtime_rows

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            raise AssertionError("generic recent fallback should not run when sparse runtime rows already exist")

        def list_legacy_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("legacy", country_codes, limit))
            return legacy_rows

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最近有什么新闻",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert [record["event_id"] for record in records] == ["evt-runtime-ng-1", "evt-legacy-ng-2"]
    assert calls == [
        ("search", [], ["NG"], "latest", 20),
        ("legacy", ["NG"], 20),
    ]


def test_search_policy_events_supplements_sparse_runtime_bridge_with_recent_runtime_article_rows(monkeypatch):
    runtime_rows = [
        {
            "event_id": "evt-runtime-ng-1",
            "country": "NG",
            "title": "THE CENTRAL GAMING BILL",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/central-gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "article_text": "Nigeria central gaming bill remains under close watch.",
            "published_at": "2026-01-26T10:40:56Z",
        }
    ]
    recent_runtime_rows = [
        {
            "event_id": "runtime-article-ng-2",
            "country": "NG",
            "title": "The Lagos State Lotteries and Gaming Authority (LSLGA) Names 59 Illegal Gaming Operators in the Country",
            "summary": "LSLGA named 59 illegal gaming operators and signalled stricter market enforcement in Nigeria.",
            "source_url": "https://example.com/ng/illegal-operators",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "The Lagos State Lotteries and Gaming Authority (LSLGA) Names 59 Illegal Gaming Operators in the Country",
            "article_text": "The Lagos State Lotteries and Gaming Authority published a notice naming 59 illegal gaming operators and warning the market about enforcement.",
            "published_at": "2026-04-23T09:00:00Z",
        }
    ]
    calls: list[tuple[str, object]] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append(("search", searchable_terms, country_codes, time_scope, limit))
            return runtime_rows

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            raise AssertionError("generic recent fallback should not run when sparse runtime rows already exist")

        def list_recent_runtime_articles_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("runtime_recent", country_codes, limit))
            return recent_runtime_rows

        def list_legacy_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("legacy", country_codes, limit))
            return []

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最近的新闻",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert [record["event_id"] for record in records] == ["evt-runtime-ng-1", "runtime-article-ng-2"]
    assert calls == [
        ("search", [], ["NG"], "recent", 20),
        ("runtime_recent", ["NG"], 20),
        ("legacy", ["NG"], 20),
    ]


def test_search_policy_events_runtime_recent_supplement_rejects_cross_country_rows_with_only_body_mentions(
    monkeypatch,
):
    runtime_rows = [
        {
            "event_id": "evt-runtime-ng-1",
            "country": "NG",
            "title": "THE CENTRAL GAMING BILL",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/central-gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "article_text": "Nigeria central gaming bill remains under close watch.",
            "published_at": "2026-01-26T10:40:56Z",
        }
    ]
    noisy_runtime_rows = [
        {
            "event_id": "runtime-article-ng-cross-1",
            "country": "NG",
            "title": "Could South Africa lead the continent's crypto gambling revolution?",
            "summary": "A South Africa market article that briefly compares payment costs with Nigeria.",
            "source_url": "https://example.com/za/crypto-gambling-revolution",
            "source_name": "iGaming Business",
            "source_kind": "industry_media",
            "institution_role": "trade_publication",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "Could South Africa lead the continent's crypto gambling revolution?",
            "article_text": "South Africa is the focus market. One paragraph briefly notes Nigeria payment costs.",
            "published_at": "2026-05-21T10:56:44Z",
        }
    ]

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            return runtime_rows

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            raise AssertionError("generic recent fallback should not run when sparse runtime rows already exist")

        def list_recent_runtime_articles_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            return noisy_runtime_rows

        def list_legacy_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            return []

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最近的新闻",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert [record["event_id"] for record in records] == ["evt-runtime-ng-1"]


def test_search_policy_events_legacy_supplement_accepts_market_intelligence_rows_with_gambling_context_in_article_text(
    monkeypatch,
):
    runtime_rows = [
        {
            "event_id": "evt-runtime-ng-1",
            "country": "NG",
            "title": "THE CENTRAL GAMING BILL",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/central-gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_kind": "government_body",
            "institution_role": "regulator",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "article_text": "Nigeria central gaming bill remains under close watch.",
            "published_at": "2026-01-26T10:40:56Z",
        }
    ]
    legacy_rows = [
        {
            "event_id": "evt-legacy-ng-market-2",
            "country": "NG",
            "title": "Beyond the Premier League: Why Hyper-Local Content is Africa’s Growth Engine — Insights from WinWinBet",
            "summary": "这是一篇关于尼日利亚博彩市场增长与本地化策略的行业洞察。",
            "source_url": "https://example.com/ng/hyper-local-content",
            "source_name": "FocusGN Africa",
            "source_kind": "industry_media",
            "institution_role": "trade_publication",
            "source_semantic_class": "event_news",
            "source_tier": "t1",
            "article_title": "Beyond the Premier League: Why Hyper-Local Content is Africa’s Growth Engine — Insights from WinWinBet",
            "article_text": "The article examines Nigeria betting operators, sportsbook growth, and hyper-local content strategy in the gaming market.",
            "published_at": "2026-05-08T08:00:00Z",
        }
    ]
    calls: list[tuple[str, object]] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append(("search", searchable_terms, country_codes, time_scope, limit))
            return runtime_rows

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            raise AssertionError("generic recent fallback should not run when sparse runtime rows already exist")

        def list_recent_runtime_articles_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("runtime_recent", country_codes, limit))
            return []

        def list_legacy_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append(("legacy", country_codes, limit))
            return legacy_rows

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最近的新闻",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
    )

    assert [record["event_id"] for record in records] == ["evt-runtime-ng-1", "evt-legacy-ng-market-2"]
    assert calls == [
        ("search", [], ["NG"], "recent", 20),
        ("runtime_recent", ["NG"], 20),
        ("legacy", ["NG"], 20),
    ]


def test_search_policy_events_does_not_fall_back_to_bootstrap_for_recent_queries(monkeypatch):
    bootstrap_rows = [
        {
            "event_id": "bootstrap-tz-1",
            "country": "TZ",
            "title": "Bootstrap record",
            "summary": "坦桑尼亚政府政策来源 bootstrap 已纳入 runtime 只读证据候选。",
            "source_url": "https://bootstrap.example/tz",
            "source_name": "Bootstrap",
            "article_title": "Bootstrap source bootstrap",
        }
    ]
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append("search")
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append("recent")
            return []

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )
    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository._bootstrap_policy_event_records",
        lambda *_args, **_kwargs: bootstrap_rows,
    )

    records = search_policy_events(
        "坦桑尼亚最近有哪些博彩动态",
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert records == []
    assert calls == ["search", "recent"]


def test_list_recent_policy_events_by_countries_filters_unpublished_and_non_relevant_rows(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-tz-1",
            "country": "TZ",
            "title": "Tanzania licensing notice",
            "summary": "坦桑尼亚发布新的牌照动态。",
            "source_url": "https://example.com/tz/licensing",
            "source_name": "Gaming Board of Tanzania",
            "source_tier": "t1",
            "article_title": "Tanzania licensing notice",
            "published_at": "2026-05-18 10:00:00+00:00",
            "match_score": 0,
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "policy_runtime.runtime_articles" in lowered
        assert "policy_runtime.runtime_raw_contents" in lowered
        assert "runtime_bridge.published_at is not null" in lowered
        assert "coalesce(runtime_bridge.is_relevant, false) is true" in lowered
        assert "ca.deleted_at is null" in lowered
        assert "runtime_bridge.published_at desc nulls last" in lowered
        assert "regexp_replace" in lowered
        assert params["country_code_0"] == "TZ"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().list_recent_policy_events_by_countries(
        country_codes=["TZ"],
        limit=5,
    )

    assert records == expected_rows


def test_search_policy_events_filters_out_reference_inventory_and_signal_only_sources(monkeypatch):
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
                    "event_id": "evt-ref-1",
                    "country": "NG",
                    "title": "Directory listing",
                    "summary": "A source directory entry.",
                    "source_url": "https://example.com/directory",
                    "source_name": "Policy Directory",
                    "source_kind": "reference_inventory",
                    "institution_role": "inventory",
                    "published_at": "2026-05-18T09:00:00Z",
                },
                {
                    "event_id": "evt-signal-1",
                    "country": "NG",
                    "title": "Newsletter mention",
                    "summary": "A signal-only media mention.",
                    "source_url": "https://example.com/newsletter",
                    "source_name": "Industry Signal Weekly",
                    "source_kind": "signal_only",
                    "institution_role": "trade_publication",
                    "published_at": "2026-05-18T10:00:00Z",
                },
                {
                    "event_id": "evt-news-1",
                    "country": "NG",
                    "title": "Federal gaming bill",
                    "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于市场准入限制。",
                    "source_url": "https://example.com/ng/bill",
                    "source_name": "National Assembly of Nigeria",
                    "source_kind": "government_body",
                    "institution_role": "legislature",
                    "published_at": "2026-05-18T11:00:00Z",
                },
            ]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最新有什么新闻",
        focus_terms=["尼日利亚", "最新新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert [record["event_id"] for record in records] == ["evt-news-1"]


def test_search_policy_events_filters_out_non_daily_insight_articles(monkeypatch):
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
                    "event_id": "evt-noisy-1",
                    "country": "NG",
                    "title": "Responsible gaming awareness campaign",
                    "summary": "A community campaign with a workshop and collaboration event.",
                    "source_url": "https://example.com/noisy",
                    "source_name": "Industry Media Weekly",
                    "source_kind": "signal_only",
                    "institution_role": "trade_publication",
                    "published_at": "2026-05-18T10:00:00Z",
                },
                {
                    "event_id": "evt-good-1",
                    "country": "NG",
                    "title": "Federal gaming bill",
                    "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于市场准入限制。",
                    "source_url": "https://example.com/ng/bill",
                    "source_name": "Lagos State Lotteries and Gaming Authority",
                    "source_kind": "government_body",
                    "institution_role": "regulator",
                    "published_at": "2026-05-18T11:00:00Z",
                },
            ]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "尼日利亚最新有什么新闻",
        focus_terms=["尼日利亚", "最新新闻"],
        country_scope=["NG"],
        time_scope="latest",
    )

    assert [record["event_id"] for record in records] == ["evt-good-1"]


def test_search_policy_events_keeps_trade_publication_policy_signal_rows(monkeypatch):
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
                    "event_id": "evt-media-1",
                    "country": "UG",
                    "title": "Regional forum advances harmonized gaming regulation",
                    "summary": "乌干达博彩监管机构推动统一监管、牌照协调与税务合规。",
                    "source_url": "https://example.com/ug/regulation-forum",
                    "source_name": "iGaming Afrika",
                    "source_kind": "industry_media",
                    "institution_role": "trade_publication",
                    "published_at": "2026-05-18T10:00:00Z",
                }
            ]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "乌干达最近有哪些博彩动态",
        focus_terms=["乌干达", "博彩动态"],
        country_scope=["UG"],
        time_scope="latest",
    )

    assert [record["event_id"] for record in records] == ["evt-media-1"]


def test_search_policy_events_does_not_fallback_for_deictic_recent_query(monkeypatch):
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append("search")
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append("recent")
            return [{"event_id": "evt-1"}]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "这条动态的核心事实是什么",
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert records == []
    assert calls == ["search"]


def test_search_policy_events_does_not_fallback_for_specific_recent_impact_or_bill_query(monkeypatch):
    calls: list[str] = []

    class _Adapter:
        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            calls.append("search")
            return []

        def list_recent_policy_events_by_countries(self, *, country_codes: list[str], limit: int) -> list[dict]:
            calls.append("recent")
            return [{"event_id": "evt-1"}]

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    impact_records = search_policy_events(
        "某事件对牌照有什么影响",
        country_scope=["TZ"],
        time_scope="latest",
    )
    bill_records = search_policy_events(
        "某法案可以归纳出什么知识结论",
        country_scope=["NG"],
        time_scope="recent",
    )

    assert impact_records == []
    assert bill_records == []
    assert calls == ["search", "search"]


def test_search_policy_events_with_focus_id_filters_blocked_sources(monkeypatch):
    class _Adapter:
        def get_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
            return [
                {
                    "event_id": focus_id,
                    "country": "TZ",
                    "title": "Reference listing",
                    "summary": "A reference inventory entry.",
                    "source_url": "https://example.com/reference",
                    "source_name": "Source Reference",
                    "source_kind": "reference_inventory",
                    "institution_role": "inventory",
                    "published_at": "2026-05-18T11:00:00Z",
                }
            ]

        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            raise AssertionError("focus-id lookup should not fall back to generic search")

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "再看这条",
        focus_terms=["坦桑尼亚"],
        country_scope=["TZ"],
        time_scope="recent",
        focus_id="evt-focus-1",
    )

    assert records == []


def test_search_policy_events_with_focus_id_falls_back_to_vetted_legacy_row(monkeypatch):
    class _Adapter:
        def get_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
            return []

        def get_legacy_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
            return [
                {
                    "event_id": focus_id,
                    "country": "NG",
                    "title": "Nigeria removes VAT on betting stakes under new tax law - Focus Gaming News",
                    "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整；Tier-1 影响评级为中；关键词包括 nigeria, ng, betting, vat。",
                    "source_url": "https://example.com/ng/remove-vat-betting",
                    "source_name": "FocusGN Africa",
                    "source_kind": "industry_media",
                    "institution_role": "trade_publication",
                    "source_tier": "t1",
                    "article_title": "Nigeria removes VAT on betting stakes under new tax law - Focus Gaming News",
                    "published_at": "2026-01-15T08:00:00Z",
                }
            ]

        def search_policy_events(
            self,
            *,
            searchable_terms: list[str],
            country_codes: list[str],
            time_scope: str | None,
            limit: int,
        ) -> list[dict]:
            raise AssertionError("focus-id lookup should not fall back to generic search")

    monkeypatch.setattr(
        "policy_runtime.domains.policy_events.repository.get_policy_substrate_adapter",
        lambda: _Adapter(),
        raising=False,
    )

    records = search_policy_events(
        "除了这条，还有没有第二个值得关注的点",
        focus_terms=["尼日利亚", "最近新闻"],
        country_scope=["NG"],
        time_scope="recent",
        focus_id="evt-focus-legacy-1",
    )

    assert [record["event_id"] for record in records] == ["evt-focus-legacy-1"]


def test_search_policy_events_sql_enforces_runtime_article_gate(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26 10:40:56+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "runtime_bridge.title" in lowered
        assert "runtime_bridge.runtime_canonical_url" in lowered
        assert "join lateral (" in lowered
        assert "from policy_runtime.runtime_raw_contents rrc" in lowered
        assert "regexp_replace" in lowered
        assert "order by ra.published_at desc nulls last, rrc.collected_at desc nulls last, ra.id desc" in lowered
        assert "runtime_bridge.published_at is not null" in lowered
        assert "coalesce(runtime_bridge.is_relevant, false) is true" in lowered
        assert "runtime_bridge.clean_text" in lowered
        assert "runtime_bridge.published_at desc nulls last" in lowered
        assert params["country_code_0"] == "NG"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )

    assert records == expected_rows


def test_search_policy_events_sql_uses_single_runtime_bridge_row(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26 10:40:56+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        import re

        lowered = sql.lower()
        assert re.search(
            r"join lateral\s*\(.*?select\s+ra\.title\s+as\s+title.*?rrc\.canonical_url\s+as\s+runtime_canonical_url.*?order by ra\.published_at desc nulls last, rrc\.collected_at desc nulls last, ra\.id desc.*?limit 1.*?\)\s+runtime_bridge\s+on true",
            lowered,
            re.S,
        )
        assert "runtime_bridge.runtime_canonical_url" in lowered
        assert "runtime_bridge.title" in lowered
        assert params["country_code_0"] == "NG"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )

    assert records == expected_rows


def test_search_policy_events_sql_rejects_blank_url_bridge(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26 10:40:56+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        import re

        lowered = sql.lower()
        assert re.search(
            r"nullif\s*\(\s*regexp_replace\s*\(\s*lower\s*\(\s*coalesce\s*\(\s*rrc\.canonical_url,\s*''\s*\)\s*\)\s*,\s*'/\+\$'\s*,\s*''\s*,\s*'g'\s*\)\s*,\s*''\s*\)\s+is\s+not\s+null",
            lowered,
            re.S,
        )
        assert re.search(
            r"nullif\s*\(\s*regexp_replace\s*\(\s*lower\s*\(\s*coalesce\s*\(\s*rc\.canonical_url,\s*rc\.url,\s*''\s*\)\s*\)\s*,\s*'/\+\$'\s*,\s*''\s*,\s*'g'\s*\)\s*,\s*''\s*\)\s+is\s+not\s+null",
            lowered,
            re.S,
        )
        assert params["country_code_0"] == "NG"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )

    assert records == expected_rows


def test_search_policy_events_sql_preserves_legacy_event_summary(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26 10:40:56+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "coalesce(pe.summary_zh, pe.summary_en" in lowered
        assert "runtime_bridge.clean_text" in lowered
        assert params["country_code_0"] == "NG"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )

    assert records == expected_rows


def test_search_policy_events_sql_avoids_double_counting_runtime_summary(monkeypatch):
    expected_rows = [
        {
            "event_id": "evt-real-ng-1",
            "country": "NG",
            "title": "Central gaming bill",
            "summary": "尼日利亚 博彩政策事件：综合 1 个来源判断，此事件属于税务调整。",
            "source_url": "https://example.com/ng/gaming-bill",
            "source_name": "Lagos State Lotteries and Gaming Authority",
            "source_tier": "t1",
            "article_title": "THE CENTRAL GAMING BILL",
            "published_at": "2026-01-26 10:40:56+00:00",
        }
    ]

    def validate_sql(sql: str, params: dict) -> None:
        lowered = sql.lower()
        assert "case when" in lowered
        assert "runtime_bridge.clean_text" in lowered
        assert " not like lower(" in lowered
        assert "and lower(coalesce(regexp_replace(coalesce(runtime_bridge.clean_text" in lowered
        assert params["country_code_0"] == "NG"

    monkeypatch.setattr(
        "policy_runtime.infrastructure.adapters.legacy_substrate.SessionLocal",
        lambda: _SchemaAwareSession(expected_rows, validate_sql=validate_sql),
    )

    records = LegacyPolicySubstrateAdapter().search_policy_events(
        searchable_terms=["博彩"],
        country_codes=["NG"],
        time_scope="latest",
        limit=5,
    )

    assert records == expected_rows
