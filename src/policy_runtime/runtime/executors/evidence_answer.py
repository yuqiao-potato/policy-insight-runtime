from policy_runtime.domains.knowledge.repository import list_confirmed_knowledge_by_event_ids
from policy_runtime.contracts.runtime import RuntimeResult
from inspect import Parameter, signature
from policy_runtime.pipeline.evidence.rank import policy_core_score, rank_events
from policy_runtime.pipeline.evidence.retrieve import retrieve_candidate_events
from policy_runtime.pipeline.evidence.slice import slice_events
from policy_runtime.pipeline.synthesis.knowledge import synthesize_knowledge_from_events
from policy_runtime.pipeline.synthesis.service import (
    build_event_citation,
    synthesize_country_compare_answer,
    synthesize_news_list_answer,
    build_query_aware_knowledge_answer,
    synthesize_answer,
)


def retrieve_candidate_knowledge(query: str, *, source_event_ids: list[str]) -> list[dict]:
    _ = query
    return list_confirmed_knowledge_by_event_ids(source_event_ids)


def _is_bootstrap_placeholder_record(record: dict) -> bool:
    event_id = str(record.get("event_id") or "").strip().lower()
    title = str(record.get("title") or "").strip()
    summary = str(record.get("summary") or "").strip()
    article_title = str(record.get("article_title") or "").strip().lower()
    if event_id.startswith("bootstrap-"):
        return True
    if "已纳入 runtime 只读证据候选" in summary:
        return True
    if title.endswith("最新监管来源更新"):
        return True
    if "source bootstrap" in article_title:
        return True
    return False


def _bootstrap_mode_fallback(answer_mode: str) -> RuntimeResult:
    fallback_answers = {
        "briefing": "当前缺少可直接用于新闻简报的真实事件证据，请换一个更具体的国家、机构或时间范围再试。",
        "factual": "当前缺少可直接用于事实提炼的真实事件证据，请换一个更具体的国家、机构或时间范围再试。",
        "knowledge": "当前缺少可直接用于知识归纳的真实事件证据，请换一个更具体的国家、机构或时间范围再试。",
    }
    return RuntimeResult(
        answer=fallback_answers.get(
            answer_mode,
            "当前无法基于安全且明确的证据回答这个问题。",
        ),
        citations=[],
        trace={"answer_mode": answer_mode, "evidence_quality": "bootstrap_placeholder_only"},
    )


def execute_evidence_answer(
    query: str,
    *,
    answer_mode: str,
    focus_terms: list[str] | None = None,
    country_scope: list[str] | None = None,
    time_scope: str | None = None,
    focus_id: str | None = None,
    policy_subtype: str | None = None,
):
    retrieval_kwargs = {
        "focus_terms": focus_terms,
        "country_scope": country_scope,
        "time_scope": time_scope,
        "policy_subtype": policy_subtype,
    }
    if focus_id:
        retrieval_kwargs["focus_id"] = focus_id
    events = _retrieve_candidate_events_compat(query, **retrieval_kwargs)
    ranked = rank_events(
        events,
        query=query,
        focus_terms=focus_terms,
        time_scope=time_scope,
        policy_subtype=policy_subtype,
    )
    deduplicated = _deduplicate_ranked_events(ranked)
    if _is_country_compare_request(query=query, country_scope=country_scope):
        return synthesize_country_compare_answer(query, deduplicated, country_scope=country_scope or [])
    list_limit = _requested_news_list_limit(query)
    sliced = slice_events(deduplicated, limit=list_limit or 5)
    if sliced and all(_is_bootstrap_placeholder_record(event) for event in sliced):
        return _bootstrap_mode_fallback(answer_mode)
    if answer_mode == "briefing" and list_limit:
        return synthesize_news_list_answer(query, sliced, limit=list_limit)
    if answer_mode == "knowledge":
        query_aware_answer = build_query_aware_knowledge_answer(query, sliced[0]) if sliced else ""
        if query_aware_answer:
            return RuntimeResult(
                answer=query_aware_answer,
                citations=[build_event_citation(sliced[0])] if sliced else [],
                trace={"answer_mode": "knowledge", "knowledge_generation": "query_aware_event_synthesis"},
            )
        knowledge_events = _select_knowledge_events(sliced)
        event_ids = [
            str(event.get("event_id") or "").strip()
            for event in knowledge_events
            if event.get("event_id")
        ]
        knowledge_records = retrieve_candidate_knowledge(query, source_event_ids=event_ids)
        if knowledge_records:
            return synthesize_answer(query, answer_mode, knowledge_records)
        return synthesize_knowledge_from_events(query, knowledge_events)
    return synthesize_answer(query, answer_mode, sliced)


def _requested_news_list_limit(query: str) -> int | None:
    normalized = str(query or "").strip()
    if not normalized:
        return None
    if not any(term in normalized for term in ("新闻", "动态", "博彩")):
        return None
    match = __import__("re").search(r"(?:最近|最新|前)?\s*的?\s*(\d{1,2})\s*条", normalized)
    if not match and any(term in normalized for term in ("列出", "清单")):
        return 10
    if not match:
        return None
    limit = int(match.group(1))
    if limit < 2:
        return None
    return min(limit, 10)


def _retrieve_candidate_events_compat(query: str, **kwargs) -> list[dict]:
    parameters = signature(retrieve_candidate_events).parameters
    if any(parameter.kind == Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return retrieve_candidate_events(query, **kwargs)
    supported_parameters = set(parameters)
    compatible_kwargs = {
        key: value
        for key, value in kwargs.items()
        if key in supported_parameters
    }
    return retrieve_candidate_events(query, **compatible_kwargs)


def _is_country_compare_request(*, query: str, country_scope: list[str] | None) -> bool:
    if len(country_scope or []) < 2:
        return False
    normalized = str(query or "").strip()
    compare_markers = (
        "哪个",
        "哪国",
        "哪一个",
        "排序",
        "排名",
        "更值得",
        "最值得",
        "比较",
        "对比",
        "比",
        "进日报",
        "管理层盯",
    )
    return any(marker in normalized for marker in compare_markers)


def _select_knowledge_events(events: list[dict]) -> list[dict]:
    if not events:
        return []
    top_score = policy_core_score(events[0])
    if top_score <= 0:
        return events[:1]
    selected = [
        event
        for event in events
        if policy_core_score(event) >= max(top_score - 2, 1)
    ]
    return selected or events[:1]


def _deduplicate_ranked_events(events: list[dict]) -> list[dict]:
    deduplicated: list[dict] = []
    seen_positions: dict[str, int] = {}
    for event in events:
        dedup_key = _event_dedup_key(event)
        if dedup_key in seen_positions:
            existing_index = seen_positions[dedup_key]
            existing = deduplicated[existing_index]
            deduplicated[existing_index] = _prefer_event_for_qa(existing, event)
            continue
        seen_positions[dedup_key] = len(deduplicated)
        deduplicated.append(event)
    return deduplicated


def _event_dedup_key(event: dict) -> str:
    source_url = _normalize_event_source_url(str(event.get("source_url") or ""))
    if source_url:
        return f"url:{source_url}"
    event_id = str(event.get("event_id") or "").strip()
    if event_id:
        return f"event:{event_id}"
    title = str(event.get("title") or "").strip().casefold()
    country = str(event.get("country") or "").strip().casefold()
    return f"title:{country}:{title}"


def _normalize_event_source_url(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized:
        return ""
    return normalized.rstrip("/")


def _prefer_event_for_qa(existing: dict, candidate: dict) -> dict:
    if _qa_record_quality_score(candidate) > _qa_record_quality_score(existing):
        return candidate
    return existing


def _qa_record_quality_score(event: dict) -> int:
    summary = str(event.get("summary") or "").strip()
    title = str(event.get("title") or "").strip()
    score = 0
    if "博彩政策事件：综合 1 个来源判断" in summary:
        score -= 4
    if any(term in summary for term in ("暂时暂停", "暂停向新申请人发放", "宣布，自", "宣布自", "自202", "自 202")):
        score += 5
    if any(term in summary for term in ("新申请人", "发放", "牌照", "许可证")):
        score += 3
    if title and title == summary:
        score -= 1
    return score
