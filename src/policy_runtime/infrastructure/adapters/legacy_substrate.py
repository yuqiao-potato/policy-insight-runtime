from __future__ import annotations

from functools import lru_cache

import sqlalchemy as sa

from policy_runtime.infrastructure.db.session import SessionLocal

_LEGACY_POLICY_SCHEMA = "policy_insight"
_EVENT_NEWS_SOURCE_KINDS = {"official_regulator", "government_body"}
_EVENT_NEWS_INSTITUTION_ROLES = {
    "regulator",
    "legislature",
    "tax_authority",
    "central_bank",
    "aml_authority",
    "data_protection",
}
_NON_EVENT_SOURCE_KINDS = {
    "reference_inventory",
    "signal_only",
    "aggregator",
}
_NON_EVENT_INSTITUTION_ROLES = {
    "inventory",
    "news_aggregator",
}
_REFERENCE_INVENTORY_HINTS = (
    "directory",
    "index",
    "inventory",
    "registry",
    "register",
    "source reference",
    "policy directory",
)
_POLICY_SIGNAL_HINTS = (
    "aml",
    "betting",
    "bill",
    "博彩",
    "casino",
    "compliance",
    "directive",
    "enforcement",
    "gambling",
    "gaming",
    "guideline",
    "license",
    "licence",
    "licensing",
    "lottery",
    "market entry",
    "monitoring",
    "operator",
    "policy",
    "regulation",
    "regulatory",
    "tax",
    "合规",
    "市场准入",
    "执法",
    "监管",
    "牌照",
    "税务",
    "立法",
    "法案",
)


def _table(name: str) -> str:
    return f"{_LEGACY_POLICY_SCHEMA}.{name}"


def _normalized_runtime_text() -> sa.ColumnElement:
    return sa.func.regexp_replace(
        sa.func.coalesce(sa.literal_column("runtime_bridge.clean_text"), ""),
        r"\s+",
        " ",
        "g",
    )


def _runtime_summary_text() -> sa.ColumnElement:
    return sa.func.nullif(sa.func.left(_normalized_runtime_text(), 600), "")


def _legacy_event_summary_text() -> sa.ColumnElement:
    return sa.func.coalesce(sa.literal_column("pe.summary_zh"), sa.literal_column("pe.summary_en"), "")


def _policy_event_columns() -> dict[str, sa.ColumnElement]:
    runtime_summary = _runtime_summary_text()
    event_summary = _legacy_event_summary_text()
    article_summary = sa.func.coalesce(runtime_summary, "")
    article_title = sa.func.coalesce(sa.literal_column("runtime_bridge.title"), "")
    article_text = sa.func.coalesce(_normalized_runtime_text(), "")
    source_name = sa.func.coalesce(sa.literal_column("s.name"), "")
    source_url = sa.func.coalesce(
        sa.literal_column("runtime_bridge.runtime_canonical_url"),
        sa.literal_column("runtime_bridge.source_canonical_url"),
        sa.literal_column("runtime_bridge.source_url"),
        "",
    )
    source_kind = sa.func.coalesce(sa.text("s.crawl_config->>'source_kind'"), "")
    institution_role = sa.func.coalesce(sa.text("s.crawl_config->>'institution_role'"), "")
    source_semantic_class = sa.func.coalesce(sa.text("s.crawl_config->>'source_semantic_class'"), "")
    country_value = sa.func.coalesce(sa.literal_column("country_hint.country_code"), "")
    source_tier = sa.func.coalesce(sa.cast(sa.literal_column("es.source_tier"), sa.Text), "")
    published_at = sa.cast(sa.literal_column("runtime_bridge.published_at"), sa.Text)
    return {
        "event_summary": event_summary,
        "article_summary": article_summary,
        "article_title": article_title,
        "article_text": article_text,
        "source_name": source_name,
        "source_url": source_url,
        "source_kind": source_kind,
        "institution_role": institution_role,
        "source_semantic_class": source_semantic_class,
        "country_value": country_value,
        "source_tier": source_tier,
        "published_at": published_at,
    }


def _legacy_policy_event_columns() -> dict[str, sa.ColumnElement]:
    event_summary = _legacy_event_summary_text()
    article_summary = sa.func.coalesce(sa.literal_column("ca.semantic_summary"), sa.literal_column("ca.clean_text"), "")
    article_title = sa.func.coalesce(sa.literal_column("ca.title"), "")
    article_text = sa.func.coalesce(sa.literal_column("ca.clean_text"), "")
    source_name = sa.func.coalesce(sa.literal_column("s.name"), "")
    source_url = sa.func.coalesce(
        sa.literal_column("rc.canonical_url"),
        sa.literal_column("rc.url"),
        "",
    )
    source_kind = sa.func.coalesce(sa.text("s.crawl_config->>'source_kind'"), "")
    institution_role = sa.func.coalesce(sa.text("s.crawl_config->>'institution_role'"), "")
    source_semantic_class = sa.func.coalesce(sa.text("s.crawl_config->>'source_semantic_class'"), "")
    country_value = sa.func.coalesce(sa.literal_column("country_hint.country_code"), "")
    source_tier = sa.func.coalesce(sa.cast(sa.literal_column("es.source_tier"), sa.Text), "")
    published_at = sa.cast(sa.literal_column("ca.published_at"), sa.Text)
    return {
        "event_summary": event_summary,
        "article_summary": article_summary,
        "article_title": article_title,
        "article_text": article_text,
        "source_name": source_name,
        "source_url": source_url,
        "source_kind": source_kind,
        "institution_role": institution_role,
        "source_semantic_class": source_semantic_class,
        "country_value": country_value,
        "source_tier": source_tier,
        "published_at": published_at,
    }


def _legacy_policy_event_from_clause() -> sa.TextClause:
    return sa.text(
        f"""
        {_table("policy_events")} pe
        join {_table("event_sources")} es on es.event_id = pe.id
        join {_table("cleaned_articles")} ca on ca.id = es.article_id
        join {_table("sources")} s on s.id = es.source_id
        join {_table("raw_contents")} rc on rc.id = ca.raw_content_id
        left join lateral (
            select unnest(ca.countries)::text as country_code
            limit 1
        ) country_hint on true
        """
    )


def _normalized_sql_url(expression: str) -> str:
    return f"nullif(regexp_replace(lower({expression}), '/+$', '', 'g'), '')"


def _policy_event_from_clause() -> sa.TextClause:
    runtime_canonical_url = _normalized_sql_url("coalesce(rrc.canonical_url, '')")
    legacy_canonical_url = _normalized_sql_url("coalesce(rc.canonical_url, rc.url, '')")
    return sa.text(
        f"""
        {_table("policy_events")} pe
        join {_table("event_sources")} es on es.event_id = pe.id
        join {_table("cleaned_articles")} ca on ca.id = es.article_id
        join {_table("sources")} s on s.id = es.source_id
        join {_table("raw_contents")} rc on rc.id = ca.raw_content_id
        join lateral (
            select
                ra.title as title,
                ra.clean_text as clean_text,
                ra.published_at as published_at,
                ra.is_relevant as is_relevant,
                ra.raw_content_id as raw_content_id,
                ra.id as id,
                rrc.canonical_url as runtime_canonical_url,
                rc.canonical_url as source_canonical_url,
                rc.url as source_url
            from policy_runtime.runtime_raw_contents rrc
            join policy_runtime.runtime_articles ra on ra.raw_content_id = rrc.id
            where {runtime_canonical_url} is not null
              and {legacy_canonical_url} is not null
              and {runtime_canonical_url} = {legacy_canonical_url}
            order by ra.published_at desc nulls last, rrc.collected_at desc nulls last, ra.id desc
            limit 1
        ) runtime_bridge on true
        left join lateral (
            select unnest(ca.countries)::text as country_code
            limit 1
        ) country_hint on true
        """
    )


def _knowledge_from_clause() -> sa.TextClause:
    runtime_canonical_url = _normalized_sql_url("coalesce(rrc.canonical_url, '')")
    legacy_canonical_url = _normalized_sql_url("coalesce(rc.canonical_url, rc.url, '')")
    return sa.text(
        f"""
        {_table("knowledge_base")} kb
        left join {_table("policy_events")} pe on pe.id = kb.source_event_id
        left join {_table("event_sources")} es on es.event_id = pe.id
        left join {_table("cleaned_articles")} ca on ca.id = es.article_id
        left join {_table("sources")} s on s.id = es.source_id
        left join {_table("raw_contents")} rc on rc.id = ca.raw_content_id
        left join lateral (
            select
                ra.title as title,
                ra.clean_text as clean_text,
                ra.published_at as published_at,
                ra.is_relevant as is_relevant,
                ra.raw_content_id as raw_content_id,
                ra.id as id,
                rrc.canonical_url as runtime_canonical_url,
                rc.canonical_url as source_canonical_url,
                rc.url as source_url
            from policy_runtime.runtime_raw_contents rrc
            join policy_runtime.runtime_articles ra on ra.raw_content_id = rrc.id
            where {runtime_canonical_url} is not null
              and {legacy_canonical_url} is not null
              and {runtime_canonical_url} = {legacy_canonical_url}
            order by ra.published_at desc nulls last, rrc.collected_at desc nulls last, ra.id desc
            limit 1
        ) runtime_bridge on true
        """
    )


def _knowledge_columns() -> dict[str, sa.ColumnElement]:
    knowledge_id = sa.cast(sa.literal_column("kb.id"), sa.Text)
    country = sa.cast(sa.literal_column("kb.country"), sa.Text)
    topic = sa.func.coalesce(sa.literal_column("kb.topic"), "")
    current_value = sa.func.coalesce(sa.literal_column("kb.current_value"), "")
    value_type = sa.cast(sa.literal_column("kb.value_type"), sa.Text)
    effective_date = sa.cast(sa.literal_column("kb.effective_date"), sa.Text)
    source_event_id = sa.cast(sa.literal_column("kb.source_event_id"), sa.Text)
    source_url = sa.func.coalesce(
        sa.literal_column("runtime_bridge.runtime_canonical_url"),
        sa.literal_column("runtime_bridge.source_canonical_url"),
        sa.literal_column("runtime_bridge.source_url"),
        "",
    )
    source_name = sa.func.coalesce(sa.literal_column("s.name"), "")
    event_title = sa.func.coalesce(
        sa.literal_column("runtime_bridge.title"),
        sa.literal_column("ca.title"),
        "",
    )
    summary = sa.func.coalesce(
        _runtime_summary_text(),
        sa.literal_column("pe.summary_zh"),
        sa.literal_column("pe.summary_en"),
        "",
    )
    updated_at = sa.literal_column("kb.updated_at")
    return {
        "knowledge_id": knowledge_id,
        "country": country,
        "topic": topic,
        "current_value": current_value,
        "value_type": value_type,
        "effective_date": effective_date,
        "source_event_id": source_event_id,
        "source_url": source_url,
        "source_name": source_name,
        "event_title": event_title,
        "summary": summary,
        "updated_at": updated_at,
    }


def _runtime_recent_article_summary_text() -> sa.ColumnElement:
    return sa.func.nullif(
        sa.func.left(
            sa.func.regexp_replace(
                sa.func.coalesce(sa.literal_column("ra.clean_text"), ""),
                r"\s+",
                " ",
                "g",
            ),
            600,
        ),
        "",
    )


def _runtime_recent_article_columns() -> dict[str, sa.ColumnElement]:
    article_summary = sa.func.coalesce(_runtime_recent_article_summary_text(), "")
    article_title = sa.func.coalesce(sa.literal_column("ra.title"), "")
    article_text = sa.func.coalesce(sa.literal_column("ra.clean_text"), "")
    source_name = sa.func.coalesce(sa.literal_column("rs.name"), "")
    source_url = sa.func.coalesce(
        sa.literal_column("rrc.canonical_url"),
        sa.literal_column("rrc.url"),
        "",
    )
    source_kind = sa.func.coalesce(sa.text("cast(rs.crawl_config_json as jsonb)->>'source_kind'"), "")
    institution_role = sa.func.coalesce(sa.text("cast(rs.crawl_config_json as jsonb)->>'institution_role'"), "")
    source_semantic_class = sa.func.coalesce(
        sa.text("cast(rs.crawl_config_json as jsonb)->>'source_semantic_class'"),
        "",
    )
    country_value = sa.func.coalesce(
        sa.text("(select value from jsonb_array_elements_text(cast(ra.country_hints_json as jsonb)) limit 1)"),
        sa.func.upper(sa.func.coalesce(sa.literal_column("rs.country"), "")),
        "",
    )
    source_tier = sa.func.coalesce(sa.cast(sa.literal_column("rs.source_tier"), sa.Text), "")
    published_at = sa.cast(sa.literal_column("ra.published_at"), sa.Text)
    return {
        "article_summary": article_summary,
        "article_title": article_title,
        "article_text": article_text,
        "source_name": source_name,
        "source_url": source_url,
        "source_kind": source_kind,
        "institution_role": institution_role,
        "source_semantic_class": source_semantic_class,
        "country_value": country_value,
        "source_tier": source_tier,
        "published_at": published_at,
    }


def _runtime_recent_article_from_clause() -> sa.TextClause:
    return sa.text(
        """
        policy_runtime.runtime_articles ra
        join policy_runtime.runtime_raw_contents rrc on rrc.id = ra.raw_content_id
        join policy_runtime.runtime_sources rs on rs.id = ra.source_id
        """
    )


def source_is_event_news(record: dict) -> bool:
    semantic_class = str(record.get("source_semantic_class") or "").strip().lower()
    if semantic_class:
        return semantic_class == "event_news"

    source_kind = str(record.get("source_kind") or "").strip().lower()
    institution_role = str(record.get("institution_role") or "").strip().lower()
    source_name = str(record.get("source_name") or "").strip().lower()
    source_url = str(record.get("source_url") or "").strip().lower()
    haystack = f"{source_name} {source_url}"

    if source_kind in _NON_EVENT_SOURCE_KINDS or institution_role in _NON_EVENT_INSTITUTION_ROLES:
        return False
    if any(hint in haystack for hint in _REFERENCE_INVENTORY_HINTS):
        return False
    if source_kind in _EVENT_NEWS_SOURCE_KINDS or institution_role in _EVENT_NEWS_INSTITUTION_ROLES:
        return True
    if _record_has_policy_signal(record):
        return True
    if any(
        hint in haystack
        for hint in (
            "parliament",
            "assembly",
            "revenue authority",
            "tax authority",
            "inland revenue",
            "regulatory authority",
            "gaming board",
            "lotteries and gaming authority",
            "ministry",
            "commission",
            "central bank",
            "/news",
            "/notice",
            "/notices",
            "/press",
            "/bill",
            "/bills",
            "/directive",
            "/directives",
            "/law",
            "/laws",
            "/gazette",
            "/announcements",
        )
    ):
        return True
    return False


def _record_has_policy_signal(record: dict) -> bool:
    haystack = " ".join(
        str(record.get(field) or "").strip().lower()
        for field in ("title", "summary", "article_title", "article_text", "source_url", "source_name")
    )
    return any(fragment in haystack for fragment in _POLICY_SIGNAL_HINTS)


class LegacyPolicySubstrateAdapter:
    def search_policy_events(
        self,
        *,
        searchable_terms: list[str],
        country_codes: list[str],
        time_scope: str | None,
        limit: int,
    ) -> list[dict]:
        columns = _policy_event_columns()
        score = sa.literal(0)
        for term in searchable_terms:
            pattern = f"%{term}%"
            article_text_condition = sa.and_(
                sa.not_(columns["article_summary"].ilike(pattern)),
                columns["article_text"].ilike(pattern),
            )
            term_score = (
                sa.case((columns["event_summary"].ilike(pattern), 3), else_=0)
                + sa.case((columns["article_summary"].ilike(pattern), 2), else_=0)
                + sa.case((columns["article_title"].ilike(pattern), 2), else_=0)
                + sa.case((article_text_condition, 1), else_=0)
                + sa.case((columns["source_name"].ilike(pattern), 1), else_=0)
            )
            score = score + term_score

        query = (
            sa.select(
                sa.literal_column("pe.id::text").label("event_id"),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                sa.func.coalesce(
                    columns["event_summary"],
                    columns["article_summary"],
                    columns["article_text"],
                    "",
                ).label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
                score.label("match_score"),
            )
            .select_from(_policy_event_from_clause())
            .where(sa.text("pe.deleted_at is null"))
            .where(sa.text("ca.deleted_at is null"))
            .where(sa.text("runtime_bridge.published_at is not null"))
            .where(sa.text("coalesce(runtime_bridge.is_relevant, false) is true"))
            .order_by(sa.desc("match_score"))
            .order_by(sa.text("runtime_bridge.published_at desc nulls last"))
            .limit(limit)
        )

        if searchable_terms:
            query = query.where(score > 0)
        if country_codes:
            country_filters = [
                sa.text(
                    f"""
                    exists (
                        select 1 from unnest(ca.countries) as c(code)
                        where c.code::text = :country_code_{index}
                    )
                    """
                ).bindparams(sa.bindparam(f"country_code_{index}", country_code))
                for index, country_code in enumerate(country_codes)
            ]
            query = query.where(sa.or_(*country_filters))
        if time_scope in {"latest", "recent"}:
            query = query.order_by(sa.text("pe.first_seen_at desc nulls last"))

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query).mappings().all()]

    def list_recent_policy_events_by_countries(
        self,
        *,
        country_codes: list[str],
        limit: int,
    ) -> list[dict]:
        columns = _policy_event_columns()
        country_filters = [
            sa.text(
                f"""
                exists (
                    select 1 from unnest(ca.countries) as c(code)
                    where c.code::text = :country_code_{index}
                )
                """
            ).bindparams(sa.bindparam(f"country_code_{index}", country_code))
            for index, country_code in enumerate(country_codes)
        ]
        query = (
            sa.select(
                sa.literal_column("pe.id::text").label("event_id"),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                sa.func.coalesce(
                    columns["event_summary"],
                    columns["article_summary"],
                    columns["article_text"],
                    "",
                ).label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
                sa.literal(0).label("match_score"),
            )
            .select_from(_policy_event_from_clause())
            .where(sa.text("pe.deleted_at is null"))
            .where(sa.text("ca.deleted_at is null"))
            .where(sa.text("runtime_bridge.published_at is not null"))
            .where(sa.text("coalesce(runtime_bridge.is_relevant, false) is true"))
            .where(sa.or_(*country_filters))
            .order_by(sa.text("pe.first_seen_at desc nulls last"))
            .order_by(sa.text("runtime_bridge.published_at desc nulls last"))
            .limit(limit)
        )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query).mappings().all()]

    def list_recent_runtime_articles_by_countries(
        self,
        *,
        country_codes: list[str],
        limit: int,
    ) -> list[dict]:
        columns = _runtime_recent_article_columns()
        country_filters = [
            sa.or_(
                sa.text(
                    f"""
                    exists (
                        select 1
                        from jsonb_array_elements_text(cast(ra.country_hints_json as jsonb)) as c(code)
                        where c.code = :country_code_{index}
                    )
                    """
                ).bindparams(sa.bindparam(f"country_code_{index}", country_code)),
                sa.func.upper(sa.func.coalesce(sa.literal_column("rs.country"), "")) == country_code,
            )
            for index, country_code in enumerate(country_codes)
        ]
        query = (
            sa.select(
                sa.func.concat(sa.literal("runtime-article:"), sa.cast(sa.literal_column("ra.id"), sa.Text)).label(
                    "event_id"
                ),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                columns["article_summary"].label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
                sa.literal(0).label("match_score"),
            )
            .select_from(_runtime_recent_article_from_clause())
            .where(sa.text("ra.published_at is not null"))
            .where(sa.text("coalesce(ra.is_relevant, false) is true"))
            .where(sa.text("coalesce(cast(rs.crawl_config_json as jsonb)->>'source_semantic_class', '') <> 'signal_only'"))
            .where(
                sa.text(
                    "coalesce(cast(rs.crawl_config_json as jsonb)->>'source_semantic_class', '') <> 'reference_inventory'"
                )
            )
            .where(sa.or_(*country_filters))
            .order_by(sa.text("ra.published_at desc nulls last"))
            .order_by(sa.text("ra.id desc"))
            .limit(limit)
        )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query).mappings().all()]

    def get_runtime_article_by_focus_id(self, focus_id: str) -> list[dict]:
        normalized_focus_id = str(focus_id or "").strip()
        runtime_article_prefix = "runtime-article:"
        if not normalized_focus_id.startswith(runtime_article_prefix):
            return []
        runtime_article_id = normalized_focus_id[len(runtime_article_prefix) :].strip()
        if not runtime_article_id:
            return []

        columns = _runtime_recent_article_columns()
        query = (
            sa.select(
                sa.func.concat(sa.literal("runtime-article:"), sa.cast(sa.literal_column("ra.id"), sa.Text)).label(
                    "event_id"
                ),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                columns["article_summary"].label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
            )
            .select_from(_runtime_recent_article_from_clause())
            .where(sa.text("ra.published_at is not null"))
            .where(sa.text("coalesce(ra.is_relevant, false) is true"))
            .where(sa.text("coalesce(cast(rs.crawl_config_json as jsonb)->>'source_semantic_class', '') <> 'signal_only'"))
            .where(
                sa.text(
                    "coalesce(cast(rs.crawl_config_json as jsonb)->>'source_semantic_class', '') <> 'reference_inventory'"
                )
            )
            .where(sa.literal_column("ra.id::text") == sa.bindparam("focus_id"))
            .order_by(sa.text("ra.published_at desc nulls last"))
            .order_by(sa.text("ra.id desc"))
            .limit(1)
        )

        with SessionLocal() as session:
            rows = [dict(row) for row in session.execute(query, {"focus_id": runtime_article_id}).mappings().all()]
        return [row for row in rows if source_is_event_news(row)]

    def list_legacy_policy_events_by_countries(
        self,
        *,
        country_codes: list[str],
        limit: int,
    ) -> list[dict]:
        columns = _legacy_policy_event_columns()
        country_filters = [
            sa.text(
                f"""
                exists (
                    select 1 from unnest(ca.countries) as c(code)
                    where c.code::text = :country_code_{index}
                )
                """
            ).bindparams(sa.bindparam(f"country_code_{index}", country_code))
            for index, country_code in enumerate(country_codes)
        ]
        query = (
            sa.select(
                sa.literal_column("pe.id::text").label("event_id"),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                sa.func.coalesce(
                    columns["event_summary"],
                    columns["article_summary"],
                    columns["article_text"],
                    "",
                ).label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
                sa.literal(0).label("match_score"),
            )
            .select_from(_legacy_policy_event_from_clause())
            .where(sa.text("pe.deleted_at is null"))
            .where(sa.text("ca.deleted_at is null"))
            .where(sa.text("ca.published_at is not null"))
            .where(sa.text("coalesce(ca.is_relevant, false) is true"))
            .where(sa.or_(*country_filters))
            .order_by(sa.text("pe.first_seen_at desc nulls last"))
            .order_by(sa.text("ca.published_at desc nulls last"))
            .limit(limit)
        )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query).mappings().all()]

    def get_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
        columns = _policy_event_columns()
        query = (
            sa.select(
                sa.literal_column("pe.id::text").label("event_id"),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                sa.func.coalesce(
                    columns["event_summary"],
                    columns["article_summary"],
                    columns["article_text"],
                    "",
                ).label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
            )
            .select_from(_policy_event_from_clause())
            .where(sa.text("pe.deleted_at is null"))
            .where(sa.text("ca.deleted_at is null"))
            .where(sa.text("runtime_bridge.published_at is not null"))
            .where(sa.text("coalesce(runtime_bridge.is_relevant, false) is true"))
            .where(sa.literal_column("pe.id::text") == sa.bindparam("focus_id"))
            .order_by(sa.text("runtime_bridge.published_at desc nulls last"))
            .limit(1)
        )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query, {"focus_id": focus_id}).mappings().all()]

    def get_legacy_policy_event_by_focus_id(self, focus_id: str) -> list[dict]:
        columns = _legacy_policy_event_columns()
        query = (
            sa.select(
                sa.literal_column("pe.id::text").label("event_id"),
                columns["country_value"].label("country"),
                columns["article_title"].label("title"),
                sa.func.coalesce(
                    columns["event_summary"],
                    columns["article_summary"],
                    columns["article_text"],
                    "",
                ).label("summary"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["source_kind"].label("source_kind"),
                columns["institution_role"].label("institution_role"),
                columns["source_semantic_class"].label("source_semantic_class"),
                columns["source_tier"].label("source_tier"),
                columns["article_title"].label("article_title"),
                columns["article_text"].label("article_text"),
                columns["published_at"].label("published_at"),
            )
            .select_from(_legacy_policy_event_from_clause())
            .where(sa.text("pe.deleted_at is null"))
            .where(sa.text("ca.deleted_at is null"))
            .where(sa.text("ca.published_at is not null"))
            .where(sa.text("coalesce(ca.is_relevant, false) is true"))
            .where(sa.literal_column("pe.id::text") == sa.bindparam("focus_id"))
            .order_by(sa.text("ca.published_at desc nulls last"))
            .limit(1)
        )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query, {"focus_id": focus_id}).mappings().all()]

    def list_confirmed_knowledge_by_event_ids(
        self,
        *,
        source_event_ids: list[str],
        limit: int,
    ) -> list[dict]:
        columns = _knowledge_columns()
        query = (
            sa.select(
                columns["knowledge_id"].label("knowledge_id"),
                columns["country"].label("country"),
                columns["topic"].label("topic"),
                columns["current_value"].label("current_value"),
                columns["value_type"].label("value_type"),
                columns["effective_date"].label("effective_date"),
                columns["source_event_id"].label("source_event_id"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["event_title"].label("event_title"),
                columns["summary"].label("summary"),
            )
            .select_from(_knowledge_from_clause())
            .where(sa.text("kb.is_confirmed is true"))
            .where(sa.text("kb.source_event_id::text = any(:source_event_ids)"))
            .params(source_event_ids=source_event_ids)
            .order_by(sa.desc(columns["updated_at"]))
            .limit(limit)
        )

        with SessionLocal() as session:
            rows = [dict(row) for row in session.execute(query).mappings().all()]
        return [row for row in rows if source_is_event_news(row)]

    def search_knowledge_entries(
        self,
        *,
        query_terms: list[str],
        country_code: str,
        topic_prefixes: list[str],
        limit: int,
    ) -> list[dict]:
        columns = _knowledge_columns()

        score = None
        for term in query_terms:
            pattern = f"%{term}%"
            term_score = (
                sa.case((columns["current_value"].ilike(pattern), 4), else_=0)
                + sa.case((columns["topic"].ilike(pattern), 3), else_=0)
                + sa.case((columns["summary"].ilike(pattern), 2), else_=0)
                + sa.case((columns["event_title"].ilike(pattern), 2), else_=0)
                + sa.case((columns["source_name"].ilike(pattern), 1), else_=0)
            )
            score = term_score if score is None else score + term_score

        if score is None:
            return []

        query = (
            sa.select(
                columns["knowledge_id"].label("knowledge_id"),
                columns["country"].label("country"),
                columns["topic"].label("topic"),
                columns["current_value"].label("current_value"),
                columns["value_type"].label("value_type"),
                columns["effective_date"].label("effective_date"),
                columns["source_event_id"].label("source_event_id"),
                columns["source_url"].label("source_url"),
                columns["source_name"].label("source_name"),
                columns["event_title"].label("event_title"),
                columns["summary"].label("summary"),
                score.label("match_score"),
            )
            .select_from(_knowledge_from_clause())
            .where(score > 0)
            .order_by(sa.desc("match_score"))
            .limit(limit)
        )

        if country_code:
            query = query.where(sa.text("kb.country::text = :country_code")).params(
                country_code=country_code
            )
        if topic_prefixes:
            query = query.where(
                sa.or_(
                    *[
                        sa.text("kb.topic like :topic_prefix_" + str(index)).bindparams(
                            sa.bindparam(f"topic_prefix_{index}", f"{prefix}%")
                        )
                        for index, prefix in enumerate(topic_prefixes)
                    ]
                )
            )

        with SessionLocal() as session:
            return [dict(row) for row in session.execute(query).mappings().all()]


@lru_cache(maxsize=1)
def get_policy_substrate_adapter() -> LegacyPolicySubstrateAdapter:
    return LegacyPolicySubstrateAdapter()
