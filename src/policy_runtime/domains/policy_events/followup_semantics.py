from dataclasses import dataclass


@dataclass(frozen=True)
class EventFollowupSemantics:
    intent: str = "unknown"
    candidate_labels: tuple[str, ...] = ()
    confidence: float = 0.0


_EVENT_CLASSIFICATION_LABEL_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tax", ("税务", "税收", "涉税", "税", "vat", "tax", "taxation", "levy")),
    ("license", ("牌照", "许可", "许可证", "准入", "license", "licence", "licensing", "permit")),
    (
        "advertising",
        (
            "广告",
            "营销",
            "投放",
            "宣传",
            "推广",
            "赞助",
            "arcon",
            "advertising",
            "ads",
            "ad",
            "marketing",
            "promotion",
            "sponsorship",
        ),
    ),
    (
        "enforcement",
        (
            "执法",
            "处罚",
            "罚款",
            "查处",
            "取缔",
            "封禁",
            "制裁",
            "非法运营",
            "enforcement",
            "penalty",
            "fine",
            "sanction",
        ),
    ),
    (
        "market_intelligence",
        ("市场情报", "市场观察", "行业观察", "用户偏好", "搜索需求", "market intelligence"),
    ),
    (
        "regulatory_action",
        ("监管动作", "监管行动", "政策动作", "regulatory action", "regulatory move"),
    ),
    ("compliance_risk", ("合规风险", "风险类型", "风险类别", "风险点")),
)

_CLASSIFICATION_RELATION_MARKERS = (
    "哪个更相关",
    "哪个更像",
    "更相关",
    "更有关",
    "更接近",
    "更像",
    "更偏",
    "最像",
    "属于",
    "算",
    "归为",
    "归到",
    "划为",
    "分类",
    "classify",
    "classification",
    "categorize",
    "category",
    "into",
    "attribute",
    "哪类",
    "哪一类",
    "哪种",
    "哪一个",
    "哪个",
    "选",
    "还是",
    "有关还是",
    "vs",
)

_CATEGORY_QUESTION_MARKERS = (
    "哪类合规",
    "哪一类合规",
    "哪类风险",
    "哪种风险",
    "风险类型",
    "风险类别",
    "政策类型",
    "监管类型",
    "监管属性",
    "合规风险",
)


def interpret_event_followup(query: str) -> EventFollowupSemantics:
    normalized = str(query or "").strip()
    if not normalized:
        return EventFollowupSemantics()

    folded = normalized.casefold()
    labels = _candidate_labels(folded)
    if _looks_like_classification_query(folded=folded, candidate_labels=labels):
        confidence = 0.9 if labels else 0.72
        return EventFollowupSemantics(
            intent="classify_event",
            candidate_labels=labels,
            confidence=confidence,
        )

    return EventFollowupSemantics()


def _candidate_labels(folded_query: str) -> tuple[str, ...]:
    labels: list[str] = []
    for label, terms in _EVENT_CLASSIFICATION_LABEL_TERMS:
        if any(term.casefold() in folded_query for term in terms):
            labels.append(label)
    return tuple(labels)


def _looks_like_classification_query(
    *,
    folded: str,
    candidate_labels: tuple[str, ...],
) -> bool:
    has_relation_marker = any(marker.casefold() in folded for marker in _CLASSIFICATION_RELATION_MARKERS)
    has_category_question = any(marker.casefold() in folded for marker in _CATEGORY_QUESTION_MARKERS)
    if candidate_labels and (has_relation_marker or has_category_question):
        return True
    if has_category_question and any(term in folded for term in ("这条", "这个", "该", "它", "动态", "事件")):
        return True
    return False
