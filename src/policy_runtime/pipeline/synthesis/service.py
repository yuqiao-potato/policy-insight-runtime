from datetime import UTC, datetime
import re

from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.domains.policy_events.followup_semantics import (
    EventFollowupSemantics,
    interpret_event_followup,
)


def synthesize_answer(query: str, answer_mode: str, events: list[dict]) -> RuntimeResult:
    if not events:
        return RuntimeResult(
            answer="当前无法基于安全且明确的证据回答这个问题。",
            trace={"answer_mode": answer_mode},
    )
    top = events[0]
    if answer_mode == "briefing":
        answer = f"围绕 {top['country']}，当前最值得关注的是：{_answer_ready_summary(top)}"
    elif answer_mode == "factual":
        answer = _build_factual_answer(query, top)
    else:
        answer = _build_knowledge_answer(top)
    citations = [_build_citation(event) for event in events[:5]]
    return RuntimeResult(
        answer=answer,
        citations=citations,
        trace={"answer_mode": answer_mode},
    )


def synthesize_news_list_answer(query: str, events: list[dict], *, limit: int) -> RuntimeResult:
    if not events:
        return RuntimeResult(
            answer="当前无法基于安全且明确的证据回答这个问题。",
            trace={"answer_mode": "briefing", "presentation_mode": "news_list"},
        )
    visible = events[:limit]
    country = str(visible[0].get("country") or "").strip() or "相关市场"
    lines = [f"{country}最近 {len(visible)} 条可核验博彩新闻如下："]
    for index, event in enumerate(visible, start=1):
        title = str(event.get("article_title") or event.get("title") or "").strip()
        summary = _answer_ready_summary(event)
        published_at = _format_iso_date(str(event.get("published_at") or "").strip())
        date_part = f"{published_at}｜" if published_at else ""
        body = summary or title or "暂无摘要"
        lines.append(f"{index}. {date_part}{title or body}：{body}")
    return RuntimeResult(
        answer="\n".join(lines),
        citations=[_build_citation(event) for event in visible],
        trace={
            "answer_mode": "briefing",
            "presentation_mode": "news_list",
            "list_limit": limit,
            "list_count": len(visible),
            "normalized_query": query,
        },
    )


def synthesize_country_compare_answer(
    query: str,
    events: list[dict],
    *,
    country_scope: list[str],
) -> RuntimeResult:
    _ = query
    expected_countries = [_country_display_name(country) for country in country_scope]
    expected_countries = [country for country in expected_countries if country]
    if not events or not expected_countries:
        return RuntimeResult(
            answer="当前无法基于安全且明确的证据回答这个问题。",
            trace={"answer_mode": "knowledge", "presentation_mode": "country_compare"},
        )

    best_by_country: dict[str, dict] = {}
    for event in events:
        country = _country_display_name(str(event.get("country") or "").strip())
        if country not in expected_countries:
            continue
        current = best_by_country.get(country)
        if current is None or _country_compare_event_score(event) > _country_compare_event_score(current):
            best_by_country[country] = event

    ranked = sorted(
        best_by_country.values(),
        key=lambda event: (_country_compare_event_score(event), _published_timestamp(event)),
        reverse=True,
    )
    if not ranked:
        return RuntimeResult(
            answer="当前无法基于安全且明确的证据回答这个问题。",
            trace={"answer_mode": "knowledge", "presentation_mode": "country_compare"},
        )

    leader = _country_display_name(str(ranked[0].get("country") or "").strip())
    ordered_country_names = [_country_display_name(str(event.get("country") or "").strip()) for event in ranked]
    missing = [country for country in expected_countries if country not in ordered_country_names]
    lines = [
        f"管理层优先关注：{leader}。",
        "排序依据",
    ]
    for index, event in enumerate(ranked, start=1):
        country = _country_display_name(str(event.get("country") or "").strip())
        summary = _answer_ready_summary(event)
        title = str(event.get("article_title") or event.get("title") or "").strip()
        published_at = _format_iso_date(str(event.get("published_at") or "").strip())
        date_part = f"{published_at}，" if published_at else ""
        reason = summary or title or "暂无可读摘要"
        lines.append(f"{index}. {country}：{date_part}{reason}")
    for country in missing:
        lines.append(f"- {country}：当前没有足够可核验证据支撑排序。")
    lines.append("不确定性：这是基于当前可检索证据的相对排序，不等同于正式风险评级。")
    return RuntimeResult(
        answer="\n".join(lines),
        citations=[_build_citation(event) for event in ranked[:5]],
        trace={
            "answer_mode": "knowledge",
            "presentation_mode": "country_compare",
            "country_count": len(expected_countries),
            "compared_country_count": len(ranked),
        },
    )


def _build_citation(top: dict) -> dict:
    article_title = str(top.get("article_title") or "").strip()
    if not article_title:
        article_title = str(top.get("event_title") or "").strip()
    citation = {
        "source_url": top.get("source_url", ""),
        "source_name": top.get("source_name", ""),
        "article_title": article_title,
    }
    if top.get("knowledge_id"):
        citation.update(
            {
                "event_id": top.get("source_event_id", ""),
                "knowledge_id": top["knowledge_id"],
                "source_event_id": top.get("source_event_id", ""),
                "topic": top.get("topic", ""),
            }
        )
        return citation

    citation["event_id"] = top.get("event_id", "")
    return citation


def _country_display_name(country: str) -> str:
    normalized = str(country or "").strip()
    upper = normalized.upper()
    return {
        "NG": "尼日利亚",
        "KE": "肯尼亚",
        "TZ": "坦桑尼亚",
        "UG": "乌干达",
        "NIGERIA": "尼日利亚",
        "KENYA": "肯尼亚",
        "TANZANIA": "坦桑尼亚",
        "UGANDA": "乌干达",
    }.get(upper, normalized)


def _country_compare_event_score(event: dict) -> int:
    haystack = " ".join(
        str(event.get(field) or "").strip().lower()
        for field in ("title", "summary", "article_title", "source_name")
    )
    score = 0
    high_signal_terms = (
        "暂停",
        "suspension",
        "license",
        "licence",
        "licensing",
        "牌照",
        "许可证",
        "tax",
        "税",
        "advertising",
        "广告",
        "enforcement",
        "执法",
        "penalty",
        "处罚",
        "regulatory",
        "监管",
        "mou",
        "谅解备忘录",
    )
    for term in high_signal_terms:
        if term in haystack:
            score += 2
    if "博彩政策事件" in haystack:
        score += 4
    low_signal_terms = ("conference", "会议", "访谈", "观点", "market", "growth", "award")
    for term in low_signal_terms:
        if term in haystack:
            score -= 1
    return score


def _published_timestamp(event: dict) -> float:
    value = str(event.get("published_at") or "").strip()
    if not value:
        return 0.0
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        parsed = parsed.astimezone(UTC)
    return parsed.timestamp()


def build_event_citation(record: dict) -> dict:
    return _build_citation(record)


def _build_factual_answer(query: str, top: dict) -> str:
    if _is_actor_query(query):
        actor = _resolve_actor_name(top)
        if actor:
            return f"这条来自：{actor}"
    if _is_time_query(query):
        time_fact = _resolve_time_fact(top)
        if time_fact:
            return f"这条动态的时间点是：{time_fact}。"
    if _is_classification_query(query):
        classification = _resolve_event_classification(top)
        semantics = interpret_event_followup(query)
        market_vs_regulatory = {"market_intelligence", "regulatory_action"}.issubset(
            set(semantics.candidate_labels)
        )
        if market_vs_regulatory:
            if classification in {"税务", "牌照", "广告", "执法"}:
                return f"这条动态更偏监管动作，具体是{_classification_display_name(classification)}。"
            return "这条动态更偏市场情报/行业观察，不是明确的监管动作。"
        if _is_advertising_vs_enforcement_query(semantics) and classification == "广告":
            return "这条动态主要属于广告/营销合规监管，不是执法处罚。"
        if classification == "牌照":
            return "这条动态属于牌照类调整，不是税务调整。"
        if classification == "税务":
            return "这条动态属于税务类调整，不是牌照调整。"
        if classification == "广告":
            return "这条动态主要属于广告/营销合规监管，不是税务调整，也不是牌照调整。"
        if classification == "行业治理/市场发展":
            return "这条动态不属于税务调整，也不属于牌照调整；更接近行业治理/市场发展动态。"
        if classification:
            return f"这条动态更接近{classification}类调整。"
        return "这条动态不属于税务调整，也不属于牌照调整；更接近行业治理/市场发展动态。"
    core_fact = _resolve_core_fact(top)
    if core_fact:
        return f"核心事实是：{core_fact}"
    return f"核心事实是：{top['title']}"


def _is_actor_query(query: str) -> bool:
    normalized = str(query or "").strip()
    actor_terms = (
        "谁发的",
        "谁发布的",
        "哪个机构发的",
        "哪家机构发的",
        "哪个机构发布的",
        "哪家机构发布的",
        "哪个机构发布出来的",
        "哪家机构发布出来的",
        "这条是哪个机构发布的",
        "发布方",
        "发布机构",
        "牵头机构",
    )
    return any(term in normalized for term in actor_terms)


def _is_time_query(query: str) -> bool:
    normalized = str(query or "").strip()
    time_terms = (
        "时间点",
        "什么时候",
        "何时",
        "哪天",
        "发布日期",
        "发布时间",
        "生效时间",
        "生效日期",
        "开始时间",
        "开始日期",
    )
    return any(term in normalized for term in time_terms)


def _resolve_actor_name(record: dict) -> str:
    source_name = str(record.get("source_name") or "").strip()
    if source_name:
        return source_name
    summary = str(record.get("summary") or "").strip()
    for marker in ("主要发布/牵头机构为", "主要发布机构为", "牵头机构为"):
        if marker not in summary:
            continue
        actor = summary.split(marker, 1)[1]
        for delimiter in ("；", ";", "。", ".", "，", ","):
            if delimiter in actor:
                actor = actor.split(delimiter, 1)[0]
                break
        actor = actor.strip()
        if actor:
            return actor
    return ""


def _resolve_time_fact(record: dict) -> str:
    for field in ("effective_date", "published_at"):
        formatted = _format_iso_date(str(record.get(field) or "").strip())
        if formatted:
            return formatted

    summary = str(record.get("summary") or "").strip()
    summary_match = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", summary)
    if summary_match:
        year, month, day = summary_match.groups()
        return f"{year}年{int(month)}月{int(day)}日"
    return ""


def _resolve_core_fact(record: dict) -> str:
    summary = _answer_ready_summary(record)
    if summary:
        if "；" in summary:
            return summary.split("；", 1)[0].strip()
        if ";" in summary:
            return summary.split(";", 1)[0].strip()
        if "。" in summary:
            return summary.split("。", 1)[0].strip() + "。"
        return summary
    return str(record.get("title") or "").strip()


def _format_iso_date(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return ""
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        parsed = parsed.astimezone(UTC)
    return f"{parsed.year}年{parsed.month}月{parsed.day}日"


def _build_knowledge_answer(top: dict) -> str:
    return _build_query_agnostic_knowledge_answer(top)


def build_query_aware_knowledge_answer(query: str, top: dict) -> str:
    if _is_impact_query(query):
        impact = _resolve_operator_impact(top)
        if impact:
            return impact
    if _is_market_entry_query(query):
        watch_items = _resolve_market_entry_watch(top)
        if watch_items:
            return watch_items
    return ""


def _build_query_agnostic_knowledge_answer(top: dict) -> str:
    knowledge_value = str(top.get("current_value") or "").strip()
    summary = _answer_ready_summary(top)
    if knowledge_value and summary and knowledge_value != summary:
        return f"基于当前事件证据，可初步判断：{summary}"
    if summary:
        return f"基于当前事件证据，可初步判断：{summary}"
    return "基于当前事件证据，可初步判断相关博彩监管出现了新的政策动向。"


def _is_classification_query(query: str) -> bool:
    return interpret_event_followup(query).intent == "classify_event"


def _is_advertising_vs_enforcement_query(semantics: EventFollowupSemantics) -> bool:
    labels = set(semantics.candidate_labels)
    return "advertising" in labels and "enforcement" in labels and labels <= {"advertising", "enforcement"}


def _classification_display_name(classification: str) -> str:
    display_names = {
        "税务": "税务类调整",
        "牌照": "牌照类调整",
        "广告": "广告/营销合规监管",
        "执法": "执法/处罚类监管",
    }
    return display_names.get(classification, classification)


def _is_impact_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return any(
        marker in normalized
        for marker in (
            "最直接的影响",
            "对运营商最直接的影响",
            "对运营商有什么影响",
            "对业务有什么影响",
            "直接影响是什么",
            "影响最大的是",
        )
    )


def _is_market_entry_query(query: str) -> bool:
    normalized = str(query or "").strip()
    return (
        any(
            marker in normalized
            for marker in (
                "进入当地市场",
                "进入这个市场",
                "进入该市场",
                "准备进入当地市场",
                "准备进入这个市场",
            )
        )
        and any(marker in normalized for marker in ("关注什么", "看什么", "需要关注什么", "重点关注什么"))
    )


def _resolve_event_classification(record: dict) -> str:
    summary = _answer_ready_summary(record).lower()
    title = str(record.get("title") or "").strip().lower()
    haystack = f"{summary} {title}"
    if any(term in haystack for term in ("此事件属于牌照", "属于牌照", "牌照调整")):
        return "牌照"
    if any(term in haystack for term in ("此事件属于税务", "属于税务", "税务调整")):
        return "税务"
    if any(term in haystack for term in ("此事件属于广告", "广告监管", "广告审批", "advertising regulation")):
        return "广告"
    if any(term in haystack for term in ("广告", "advertising", "marketing", "promotion", "arcon")):
        return "广告"
    if any(term in haystack for term in ("执法", "处罚", "罚款", "查处", "取缔", "enforcement", "penalty", "fine")):
        return "执法"
    if any(term in haystack for term in ("治理", "governance", "growth", "market", "市场")):
        return "行业治理/市场发展"
    if any(term in haystack for term in ("牌照", "license", "licence", "licensing", "许可证")):
        return "牌照"
    if any(term in haystack for term in ("税务", "tax", "taxation", "levy")):
        return "税务"
    return ""


def _resolve_operator_impact(record: dict) -> str:
    summary = _answer_ready_summary(record)
    normalized = summary.lower()
    if (
        "广告" in summary
        or "advertising" in normalized
        or "arcon" in normalized
        or (
            any(term in normalized for term in ("marketing", "promotion"))
            and any(term in normalized for term in ("regulation", "compliance", "approval"))
        )
        or (
            any(term in summary for term in ("营销", "推广"))
            and any(term in summary for term in ("监管", "合规", "审批"))
        )
    ):
        return "对运营商最直接的影响是：广告审批和投放合规要求可能趋于统一，后续营销素材、渠道投放和合规审查节奏都要提前适配。"
    if "暂停" in summary and any(term in summary for term in ("新申请人", "新申请", "发放", "牌照", "许可证")):
        return "对运营商最直接的影响是：新申请人短期内无法获得新的老虎机/路线经营牌照。"
    if "暂停" in summary and any(term in summary for term in ("牌照", "许可证")):
        return "对运营商最直接的影响是：相关牌照发放或准入节奏短期收紧，新增业务进入会被直接延后。"
    if any(term in summary for term in ("税", "税务")) or "tax" in normalized:
        return "对运营商最直接的影响是：税负或合规成本可能上升，具体仍要看后续正式规则。"
    return "当前证据不能确认这条动态已经形成对运营商的直接合规影响；更适合作为市场/行业观察继续跟踪，暂不建议把它解读成牌照、税务、广告或执法要求变化。"


def _resolve_market_entry_watch(record: dict) -> str:
    summary = _answer_ready_summary(record)
    if "暂停" in summary and any(term in summary for term in ("牌照", "许可证")):
        return "如果准备进入当地市场，优先要关注牌照暂停是否解除、电子监控系统建设进度以及新的准入时间表。"
    if any(term in summary for term in ("税", "税务", "tax")):
        return "如果准备进入当地市场，优先要关注正式税率安排、适用主体范围以及落地执行时间。"
    return ""


def _answer_ready_summary(record: dict) -> str:
    summary = str(record.get("summary") or "").strip()
    if not summary:
        return str(record.get("title") or "").strip()
    if _looks_like_page_chrome_summary(summary):
        return str(record.get("title") or record.get("article_title") or "").strip() or summary
    return summary


def _looks_like_page_chrome_summary(summary: str) -> bool:
    normalized = str(summary or "").strip().lower()
    if not normalized:
        return False
    chrome_markers = (
        "home/",
        "send an email",
        "share via email",
        "facebook",
        "twitter",
        "linkedin",
        "whatsapp",
        "telegram",
        "minutes read",
        "latest stories",
        "related posts",
    )
    marker_hits = sum(1 for marker in chrome_markers if marker in normalized)
    return normalized.startswith("home/") or marker_hits >= 2
