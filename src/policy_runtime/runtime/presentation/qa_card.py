from __future__ import annotations

import re
from typing import Literal, TypedDict
from urllib.parse import urlparse

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.infrastructure.config import RuntimeSettings


class QAHeaderTitle(TypedDict):
    tag: Literal["plain_text"]
    content: str


class QAHeader(TypedDict):
    title: QAHeaderTitle
    template: str


class QAMarkdownElement(TypedDict):
    tag: Literal["markdown"]
    content: str


class QAConfig(TypedDict):
    wide_screen_mode: bool
    enable_forward: bool


class QACardPayload(TypedDict):
    config: QAConfig
    header: QAHeader
    elements: list[QAMarkdownElement]


_KNOWLEDGE_PREFIX = "基于当前事件证据，可初步判断："
_MODE_TAGS = {
    "briefing": "Briefing",
    "news_list": "Briefing",
    "factual": "Factual",
    "knowledge": "Knowledge",
    "inventory": "Inventory",
    "ops": "Ops",
    "capability": "Capability",
    "dispatch": "Dispatch",
}
_COUNTRY_TAGS = {
    "TZ": "坦桑尼亚",
    "NG": "尼日利亚",
    "KE": "肯尼亚",
    "UG": "乌干达",
}
_HAS_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_NO_EVIDENCE_PATTERNS = (
    "当前无法基于安全且明确的证据回答这个问题。",
    "当前缺少可直接用于知识归纳的真实事件证据",
    "当前缺少可直接用于新闻简报的真实事件证据",
)
_TRANSLATION_POLICY_TYPES = {
    "briefing": "博彩动态",
    "factual": "事实问答",
    "knowledge": "知识归纳",
}
_LOCALIZABLE_PREFIXES = (
    "围绕 尼日利亚，当前最值得关注的是：",
    "围绕 坦桑尼亚，当前最值得关注的是：",
    "围绕 肯尼亚，当前最值得关注的是：",
    "围绕 乌干达，当前最值得关注的是：",
    "当前最值得关注的是：",
    "核心事实是：",
)


def _citation_label(citation: dict) -> str:
    article_title = str(citation.get("article_title") or citation.get("title") or "").strip()
    if article_title:
        return article_title

    source_name = str(citation.get("source_name") or "").strip()
    if source_name:
        return source_name

    return "相关来源"


def _citation_url(citation: dict) -> str:
    raw_url = str(citation.get("source_url") or "").strip()
    if not raw_url:
        return ""

    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"}:
        return ""
    if not parsed.netloc:
        return ""

    return raw_url


def _build_source_block(citations: list[dict]) -> str:
    normalized = []
    for citation in citations:
        url = _citation_url(citation)
        if not url:
            continue

        label = _citation_label(citation)
        normalized.append(f"- [{label}]({url})")

    if not normalized:
        return ""

    visible = normalized[:3]
    overflow = len(normalized) - len(visible)
    body = ["**来源**", *visible]
    if overflow > 0:
        body.append(f"- 还有 {overflow} 条相关来源")

    return "\n".join(body)


def _looks_like_no_evidence_answer(answer: str) -> bool:
    normalized = answer.strip()
    return any(pattern in normalized for pattern in _NO_EVIDENCE_PATTERNS)


def _ensure_sentence_end(text: str) -> str:
    normalized = text.strip()
    if not normalized:
        return normalized
    if normalized[-1] in "。！？.!?":
        return normalized
    return f"{normalized}。"


def _contains_cjk(value: str | None) -> bool:
    return bool(value and _HAS_CJK_RE.search(value))


def _should_try_body_localization(text: str) -> bool:
    normalized = text.strip()
    if not normalized:
        return False
    if not re.search(r"[A-Za-z]", normalized):
        return False
    if not _contains_cjk(normalized):
        return True

    ascii_tokens = re.findall(r"[A-Za-z][A-Za-z0-9’'`:/&(),.-]*", normalized)
    if not ascii_tokens:
        return False

    long_ascii_tokens = [token for token in ascii_tokens if len(token) >= 6]
    if len(long_ascii_tokens) >= 4:
        return True

    ascii_letters = len(re.findall(r"[A-Za-z]", normalized))
    cjk_chars = len(_HAS_CJK_RE.findall(normalized))
    return ascii_letters >= max(24, cjk_chars * 2)


def _localize_english_tail_after_known_prefix(
    text: str,
    *,
    answer_mode: str,
    trace: dict,
    citations: list[dict],
) -> str:
    normalized = text.strip()
    for prefix in _LOCALIZABLE_PREFIXES:
        if not normalized.startswith(prefix):
            continue
        tail = normalized[len(prefix) :].strip()
        if not tail or _contains_cjk(tail):
            return normalized
        if not re.search(r"[A-Za-z]", tail):
            return normalized
        translated_tail = _translate_body_text_to_zh(
            tail,
            answer_mode=answer_mode,
            trace=trace,
            citations=citations,
        )
        if translated_tail == tail or not _contains_cjk(translated_tail):
            return normalized
        if translated_tail.startswith(prefix):
            return translated_tail
        return f"{prefix}{translated_tail}"
    return normalized


def _first_citation(citations: list[dict]) -> dict:
    for citation in citations:
        if isinstance(citation, dict):
            return citation
    return {}


def _first_citation_title(citations: list[dict]) -> str:
    return _citation_label(_first_citation(citations)).strip()


def _first_citation_source_name(citations: list[dict]) -> str:
    return str(_first_citation(citations).get("source_name") or "").strip()


def _strip_prefix(text: str, prefix: str) -> str:
    normalized = text.strip()
    if normalized.startswith(prefix):
        return normalized[len(prefix) :].strip()
    return normalized


def _split_answer_clauses(answer: str) -> list[str]:
    return [segment.strip() for segment in re.split(r"[；;]", answer) if segment.strip()]


def _split_on_marker(text: str, markers: tuple[str, ...]) -> tuple[str, str]:
    match_index: int | None = None
    for marker in markers:
        index = text.find(marker)
        if index <= 0:
            continue
        if match_index is None or index < match_index:
            match_index = index

    if match_index is None:
        return text.strip(), ""

    return text[:match_index].strip(), text[match_index:].strip()


def _strip_uncertainty_tail(text: str) -> str:
    basis, _ = _split_on_marker(text, ("但", "不过", "仍需", "还需", "尚需", "有待"))
    return basis.strip().rstrip("，,；;：:")
def _first_grounded_citation(citations: list[dict]) -> dict:
    for citation in citations:
        if not isinstance(citation, dict):
            continue
        if _citation_url(citation):
            return citation
    return {}


def _grounded_citation_title(citations: list[dict]) -> str:
    grounded = _first_grounded_citation(citations)
    if not grounded:
        return ""
    return _citation_label(grounded).strip()


def _grounded_citation_source_name(citations: list[dict]) -> str:
    grounded = _first_grounded_citation(citations)
    if not grounded:
        return ""
    return str(grounded.get("source_name") or "").strip()


def _translate_body_text_to_zh(text: str, *, answer_mode: str, trace: dict, citations: list[dict]) -> str:
    normalized = text.strip()
    if not _should_try_body_localization(normalized):
        return normalized

    try:
        from policy_insight.integrations.llm import LLMClient
    except Exception:
        return normalized

    question = str(trace.get("normalized_query") or trace.get("question") or trace.get("query") or "").strip()
    issuing_body = _grounded_citation_source_name(citations) or "相关监管机构"
    policy_type = _TRANSLATION_POLICY_TYPES.get(answer_mode, "博彩问答")

    try:
        response = LLMClient().summarize_event_text_zh(
            {
                "question": question or policy_type,
                "text": normalized[:500],
                "policy_type": policy_type,
                "issuing_body": issuing_body,
                "language": "zh-CN",
            }
        )
    except Exception:
        return normalized

    translated = str(response.get("summary_zh") or "").strip()
    if not translated or not _contains_cjk(translated):
        return normalized
    return translated


def _localize_body_text(text: str, *, answer_mode: str, trace: dict, citations: list[dict]) -> str:
    normalized = text.strip()
    if not normalized:
        return normalized
    localized_tail = _localize_english_tail_after_known_prefix(
        normalized,
        answer_mode=answer_mode,
        trace=trace,
        citations=citations,
    )
    if localized_tail != normalized:
        return localized_tail
    return _translate_body_text_to_zh(
        normalized,
        answer_mode=answer_mode,
        trace=trace,
        citations=citations,
    )


def _looks_like_thin_factual_summary(answer: str) -> bool:
    normalized = answer.strip()
    return normalized.startswith("核心事实是：") and any(
        pattern in normalized for pattern in ("综合 1 个来源判断", "此事件属于", "影响评级")
    )


def _is_generic_factual_clause(text: str) -> bool:
    normalized = text.strip()
    if not normalized:
        return True
    generic_markers = (
        "政策事件",
        "综合 1 个来源判断",
        "此事件属于",
        "影响评级",
        "关键词包括",
    )
    return any(marker in normalized for marker in generic_markers)
def _effective_answer_mode(trace: dict) -> str:
    presentation_mode = str(trace.get("presentation_mode") or "").strip().lower()
    if presentation_mode in {"briefing", "factual", "knowledge", "inventory", "ops", "capability", "dispatch", "default"}:
        return presentation_mode

    answer_mode = str(trace.get("answer_mode") or "").strip().lower()
    if answer_mode in {"briefing", "factual", "knowledge", "inventory", "ops"}:
        return answer_mode

    resolved_domain = str(trace.get("resolved_domain") or "").strip().lower()
    if resolved_domain == "inventory":
        return "inventory"
    if resolved_domain == "ops_status":
        return "ops"

    decision_type = str(trace.get("decision_type") or "").strip().lower()
    if decision_type == "inventory_qa":
        return "inventory"
    if decision_type == "ops_status_qa":
        return "ops"
    if decision_type == "capability_intro":
        return "capability"
    if decision_type == "daily_briefing_dispatch":
        return "dispatch"

    return "default"


def _normalize_knowledge_answer(answer: str) -> str:
    normalized = answer.strip()
    if normalized.startswith("基于当前事件证据，可初步判断"):
        return normalized
    return f"{_KNOWLEDGE_PREFIX}{normalized}"


def _sanitize_product_text(text: str) -> str:
    normalized = str(text or "")
    for marker in ("PotatoPotato", "Potato"):
        normalized = normalized.replace(marker, "")
    return normalized.strip()


def _trace_tags(trace: dict, *, answer_mode: str) -> list[str]:
    tags: list[str] = []

    mode_tag = _MODE_TAGS.get(answer_mode)
    if mode_tag:
        tags.append(mode_tag)

    country_scope = trace.get("country_scope")
    if isinstance(country_scope, list):
        for country_code in country_scope:
            normalized_code = str(country_code or "").strip().upper()
            if not normalized_code:
                continue
            tags.append(_COUNTRY_TAGS.get(normalized_code, normalized_code))
            break

    raw_time_scope = str(trace.get("time_scope") or "").strip()
    normalized_time_scope = raw_time_scope.lower()
    if normalized_time_scope == "recent":
        tags.append("最近")
    elif raw_time_scope and normalized_time_scope != "none":
        tags.append(raw_time_scope)

    return tags[:3]


def _render_capability_sections(answer: str) -> list[dict[str, str]]:
    normalized = answer.strip()
    if any(term in normalized for term in ("不会自动自我学习", "自我纠错", "记住上下文", "自动长期学习")):
        return [
            {
                "tag": "markdown",
                "content": "\n".join(["**回答结论**", normalized]),
            },
            {
                "tag": "markdown",
                "content": "\n".join(
                    [
                        "**你可以继续这样问**",
                        "- 现在的记忆模式是怎样的？",
                        "- 你有自我纠错机制吗？",
                    ]
                ),
            },
        ]
    coverage_marker = "重点覆盖国家包括"
    summary = normalized
    coverage = ""
    if coverage_marker in normalized:
        summary, coverage = normalized.split(coverage_marker, 1)
        summary = summary.strip()
        coverage = coverage.strip().lstrip("：:").strip().rstrip("。")
        coverage = coverage.replace("和", "、")
    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**当前支持**", summary]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**覆盖国家**", coverage or "尼日利亚、肯尼亚、坦桑尼亚、乌干达"]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(
                [
                    "**你可以继续这样问**",
                    "- 坦桑尼亚最近有哪些博彩动态？",
                    "- 乌干达有哪些监管机构？",
                ]
            ),
        },
    ]


def _render_inventory_sections(answer: str) -> list[dict[str, str]]:
    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**清单概览**", answer.strip()]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(
                [
                    "**你可以继续这样问**",
                    "- 这个国家有哪些新闻源？",
                    "- 当前跟踪的数据源类型概览是什么？",
                ]
            ),
        },
    ]


def _render_ops_sections(answer: str) -> list[dict[str, str]]:
    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**运行状态**", answer.strip()]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(
                [
                    "**你可以继续这样问**",
                    "- 服务现在是不是健康？",
                    "- 任务调度状态怎么样？",
                ]
            ),
        },
    ]


def _render_dispatch_sections(answer: str, trace: dict) -> list[dict[str, str]]:
    target_ids = [str(target_id).strip() for target_id in list(trace.get("target_ids") or []) if str(target_id).strip()]
    item_count = int(trace.get("item_count") or 0)
    generated_at = str(trace.get("generated_at") or "").strip() or "未知"
    message_id = str(trace.get("message_id") or "").strip() or "未知"
    target_summary = [f"默认日报群：{len(target_ids)} 个"]
    if target_ids:
        target_summary.extend(f"- {target_id}" for target_id in target_ids)

    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**执行结果**", answer.strip()]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**发送目标**", "\n".join(target_summary)]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**生成摘要**", f"本次生成 {item_count} 条内容\n生成时间：{generated_at}"]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**消息引用**", message_id]),
        },
    ]


def _render_briefing_sections(answer: str, citations: list[dict], trace: dict) -> list[dict[str, str]]:
    conclusion = _localize_body_text(answer.strip(), answer_mode="briefing", trace=trace, citations=citations)
    clauses = _split_answer_clauses(conclusion)
    signal = ""
    why_it_matters = ""

    if len(clauses) >= 2:
        signal = _localize_body_text(clauses[1], answer_mode="briefing", trace=trace, citations=citations)
    else:
        citation_title = _grounded_citation_title(citations)
        citation_source_name = _grounded_citation_source_name(citations)
        if citation_title:
            signal = f"当前可直接核验的信号是：{citation_title}"
        elif citation_source_name:
            signal = f"当前可直接核验的信号来自：{citation_source_name}"
        else:
            signal = "当前可直接核验的公开信号还不够充分"

    if len(clauses) >= 3:
        why_it_matters = _localize_body_text(clauses[2], answer_mode="briefing", trace=trace, citations=citations)
    elif len(clauses) >= 2:
        why_it_matters = "这条动态已经进入值得持续跟踪的范围。"
    else:
        why_it_matters = "这条动态已经进入值得持续跟踪的范围。"

    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**一句结论**", conclusion]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**关键信号**", _ensure_sentence_end(signal or conclusion)]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**为什么重要**", _ensure_sentence_end(why_it_matters)]),
        },
    ]


def _render_news_list_sections(answer: str, citations: list[dict], trace: dict) -> list[dict[str, str]]:
    lines = [line.strip() for line in str(answer or "").splitlines() if line.strip()]
    lead = lines[0] if lines else "当前没有可展示的新闻列表。"
    body = lines[1:]
    sections = [
        {
            "tag": "markdown",
            "content": "\n".join(["**最近 10 条新闻**", lead]),
        }
    ]
    if body:
        sections.append(
            {
                "tag": "markdown",
                "content": "\n".join(["**列表内容**", "\n".join(body)]),
            }
        )
    source_block = _build_source_block(citations)
    if source_block:
        sections.append({"tag": "markdown", "content": source_block})
    return sections


def _render_knowledge_sections(answer: str, citations: list[dict], trace: dict) -> list[dict[str, str]]:
    conclusion = _normalize_knowledge_answer(
        _localize_body_text(answer, answer_mode="knowledge", trace=trace, citations=citations)
    )
    uncertainty_markers = ("但", "不过", "仍需", "还需", "尚需", "有待")
    _, uncertainty = _split_on_marker(conclusion, uncertainty_markers)

    if not uncertainty:
        uncertainty = "当前还需要更多后续公告或执行信号来确认这条判断。"

    basis = ""
    for marker in ("当前最直接的依据是：", "当前最直接的依据是 ", "当前最直接的依据是", "直接依据是：", "直接依据是"):
        if marker not in conclusion:
            continue
        basis = _strip_uncertainty_tail(conclusion.split(marker, 1)[1].strip())
        break

    if not basis:
        citation_title = _grounded_citation_title(citations)
        citation_source_name = _grounded_citation_source_name(citations)
        if citation_title and citation_source_name:
            basis = f"当前最直接的依据是：{citation_title}；发布机构为 {citation_source_name}"
        elif citation_title:
            basis = f"当前最直接的依据是：{citation_title}"
        elif citation_source_name:
            basis = f"当前可核验的公开来源是：{citation_source_name}"
        else:
            basis = "当前回答主要基于已有事件证据做初步归纳。"

    return [
        {
            "tag": "markdown",
            "content": "\n".join(["**一句结论**", conclusion]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**判断依据**", _ensure_sentence_end(basis)]),
        },
        {
            "tag": "markdown",
            "content": "\n".join(["**当前不确定性**", _ensure_sentence_end(uncertainty)]),
        },
    ]


def _render_factual_sections(answer: str, citations: list[dict], trace: dict) -> list[dict[str, str]]:
    normalized_answer = answer.strip()

    if _looks_like_thin_factual_summary(normalized_answer):
        citation_title = _grounded_citation_title(citations)
        citation_source_name = _grounded_citation_source_name(citations)
        sections = []
        stripped_answer = _strip_prefix(normalized_answer, "核心事实是：")
        first_clause = _split_answer_clauses(stripped_answer)[0] if stripped_answer else ""
        if citation_title and _is_generic_factual_clause(first_clause):
            sections.append(
                {
                    "tag": "markdown",
                    "content": "\n".join(
                        [
                            "**核心事实**",
                            f"当前能确认的硬信息是：{_ensure_sentence_end(citation_title)}",
                        ]
                    ),
                }
            )
        elif first_clause:
            sections.append(
                {
                    "tag": "markdown",
                    "content": "\n".join(
                        [
                            "**核心事实**",
                            _ensure_sentence_end(
                                _localize_body_text(
                                    first_clause,
                                    answer_mode="factual",
                                    trace=trace,
                                    citations=citations,
                                )
                            ),
                        ]
                    ),
                }
            )
        else:
            sections.append({"tag": "markdown", "content": "\n".join(["**核心事实**", normalized_answer])})
        if citation_source_name:
            sections.append(
                {
                    "tag": "markdown",
                    "content": "\n".join(["**补充事实**", f"发布机构：{citation_source_name}"]),
                }
            )
        return sections

    core_fact = _strip_prefix(normalized_answer, "核心事实是：")
    core_fact = _ensure_sentence_end(
        _localize_body_text(
            core_fact or normalized_answer,
            answer_mode="factual",
            trace=trace,
            citations=citations,
        )
    )
    supplemental_parts: list[str] = []
    citation_title = _grounded_citation_title(citations)
    citation_source_name = _grounded_citation_source_name(citations)
    if citation_title and citation_title not in core_fact:
        supplemental_parts.append(f"来源标题：{_ensure_sentence_end(citation_title)}")
    if citation_source_name:
        supplemental_parts.append(f"发布机构：{citation_source_name}")

    sections = [{"tag": "markdown", "content": "\n".join(["**核心事实**", core_fact])}]
    if supplemental_parts:
        sections.append({"tag": "markdown", "content": "\n".join(["**补充事实**", "\n".join(supplemental_parts)])})
    return sections


def _render_body_sections(answer: str, *, answer_mode: str, citations: list[dict], trace: dict) -> list[dict[str, str]]:
    normalized_answer = answer.strip()

    if answer_mode == "briefing":
        if str(trace.get("presentation_mode") or "").strip().lower() == "news_list":
            return _render_news_list_sections(normalized_answer, citations, trace)
        if _looks_like_no_evidence_answer(normalized_answer):
            return [
                {
                    "tag": "markdown",
                    "content": "\n".join(["**当前结论**", normalized_answer]),
                },
                {
                    "tag": "markdown",
                    "content": "\n".join(["**建议下一步**", "请换一个更具体的国家、机构、时间范围或事件再试。"]),
                },
            ]
        return _render_briefing_sections(normalized_answer, citations, trace)
    if answer_mode == "knowledge":
        if _looks_like_no_evidence_answer(normalized_answer):
            return [
                {
                    "tag": "markdown",
                    "content": "\n".join(["**当前结论**", "当前还不能稳定产出知识结论。"]),
                },
                {
                    "tag": "markdown",
                    "content": "\n".join(["**原因说明**", normalized_answer]),
                },
            ]
        return _render_knowledge_sections(normalized_answer, citations, trace)
    if answer_mode == "factual":
        return _render_factual_sections(normalized_answer, citations, trace)
    if answer_mode == "dispatch":
        return _render_dispatch_sections(normalized_answer, trace)
    if answer_mode == "inventory":
        return _render_inventory_sections(normalized_answer)
    if answer_mode == "ops":
        return _render_ops_sections(normalized_answer)
    if answer_mode == "capability" or str(trace.get("decision_type") or "").strip().lower() == "capability_intro":
        return _render_capability_sections(normalized_answer)
    return [{"tag": "markdown", "content": "\n".join(["**回答**", normalized_answer])}]


def _test_trace_footer(trace: dict) -> str:
    trace_id = str(trace.get("trace_id") or trace.get("request_id") or "unknown").strip() or "unknown"
    message_id = str(trace.get("message_id") or trace.get("lark_message_id") or "unknown").strip() or "unknown"
    route = str(trace.get("decision_type") or trace.get("resolved_domain") or "unknown").strip() or "unknown"
    mode = _effective_answer_mode(trace)
    duplicate = str(bool(trace.get("duplicate", False))).lower()
    return f"trace: {trace_id} | msg: {message_id} | route: {route} | mode: {mode} | duplicate={duplicate}"


def build_qa_card_payload(
    result: RuntimeResult,
    *,
    channel_type: str,
    settings: RuntimeSettings | None = None,
) -> QACardPayload:
    normalized_channel_type = channel_type.strip().lower()
    enable_forward = normalized_channel_type != "private"
    source_block = _build_source_block(result.citations)
    trace = result.trace if isinstance(result.trace, dict) else {}
    resolved_settings = settings or RuntimeSettings()
    answer_mode = _effective_answer_mode(trace)
    sanitized_result = result.model_copy(update={"answer": _sanitize_product_text(result.answer)})
    elements: list[QAMarkdownElement] = []
    tags = _trace_tags(trace, answer_mode=answer_mode)
    if answer_mode == "dispatch":
        tags = ["Dispatch", "每日简报"]
    if tags:
        elements.append({"tag": "markdown", "content": " ".join(f"`{tag}`" for tag in tags)})
    elements.extend(
        _render_body_sections(
            sanitized_result.answer,
            answer_mode=answer_mode,
            citations=sanitized_result.citations,
            trace=trace,
        )
    )
    if source_block:
        elements.append({"tag": "markdown", "content": source_block})
    if (
        resolved_settings.runtime_test_mode
        and resolved_settings.runtime_test_trace_footer_enabled
    ):
        elements.append({"tag": "markdown", "content": _test_trace_footer(trace)})

    return {
        "config": {
            "wide_screen_mode": True,
            "enable_forward": enable_forward,
        },
        "header": {
            "title": {"tag": "plain_text", "content": "QA问答"},
            "template": "blue",
        },
        "elements": elements,
    }
