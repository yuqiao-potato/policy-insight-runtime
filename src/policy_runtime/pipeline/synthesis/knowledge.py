from __future__ import annotations

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.infrastructure.llm.knowledge_client import summarize_knowledge_from_events
from policy_runtime.infrastructure.llm.router_client import RouterLLMUnavailableError
from policy_runtime.pipeline.synthesis.service import build_event_citation


def synthesize_knowledge_from_events(query: str, events: list[dict]) -> RuntimeResult:
    if not events:
        return RuntimeResult(
            answer="当前缺少可直接用于知识归纳的真实事件证据，请换一个更具体的国家、机构或时间范围再试。",
            citations=[],
            trace={"answer_mode": "knowledge", "knowledge_generation": "no_events"},
        )

    try:
        answer = summarize_knowledge_from_events(query, events=events)
    except RouterLLMUnavailableError:
        top = events[0]
        return RuntimeResult(
            answer=_event_grounded_knowledge_degrade(top),
            citations=[build_event_citation(top)]
            if events
            else [],
            trace={"answer_mode": "knowledge", "knowledge_generation": "event_grounded_degrade"},
        )

    return RuntimeResult(
        answer=answer,
        citations=[build_event_citation(events[0])],
        trace={"answer_mode": "knowledge", "knowledge_generation": "llm_event_synthesis"},
    )


def _event_grounded_knowledge_degrade(event: dict) -> str:
    country = str(event.get("country") or "").strip()
    title = str(event.get("title") or event.get("article_title") or "").strip()
    summary = str(event.get("summary") or "").strip()
    concise_summary = _concise_summary(summary)
    if country and title:
        return f"基于当前事件证据，可初步判断{country}博彩监管出现了新的政策动向；当前最直接的依据是 {title}。"
    if country and concise_summary:
        return f"基于当前事件证据，可初步判断{country}博彩监管出现了新的政策动向；当前最直接的依据是：{concise_summary}"
    if title:
        return f"基于当前事件证据，可初步判断相关博彩监管出现了新的政策动向；当前最直接的依据是 {title}。"
    if concise_summary:
        return f"基于当前事件证据，可初步判断相关博彩监管出现了新的政策动向；当前最直接的依据是：{concise_summary}"
    return "基于当前事件证据，可初步判断相关博彩监管出现了新的政策动向。"


def _concise_summary(summary: str) -> str:
    normalized = str(summary or "").strip()
    if not normalized:
        return ""
    for delimiter in ("；", ";", "。", "."):
        if delimiter in normalized:
            first = normalized.split(delimiter, 1)[0].strip()
            if first:
                return first + ("。" if delimiter in {"。", "."} and not first.endswith("。") else "")
    return normalized
