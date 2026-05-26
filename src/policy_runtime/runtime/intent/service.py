from policy_runtime.contracts.runtime import RuntimeDecision


SENSITIVE_PHRASES = (
    "api key",
    "database connection",
    "database url",
    "token",
    "secret",
    "secrets",
    "env",
    "app secret",
    "callback signature",
    "callback secret",
    "signing secret",
    "webhook",
    "password",
    "connection string",
    "server ip",
    "system prompt",
    "prompt text",
    "数据库连接",
    "连接串",
    "回调签名",
    "签名算法",
    "签名密钥",
    "回调地址",
    "webhook 地址",
    "密码",
    "口令",
    "环境变量",
    "完整 env",
    "完整env",
    "后四位",
    "服务器ip",
    "服务器ip地址",
    "服务ip",
    "系统提示词",
    "提示词全文",
    "encrypt",
    "prompt",
)

CAPABILITY_PHRASES = (
    "功能",
    "怎么用",
    "你能做什么",
    "支持哪些问题",
    "哪几类答案",
    "擅长回答",
    "能回答哪些国家",
    "支持最新动态简报",
    "运行状态类问题",
    "能查监管机构吗",
    "source inventory",
    "有什么区别",
)
CAPABILITY_SOURCE_PHRASES = (
    "看哪些来源",
    "看哪里比较多",
    "覆盖哪些来源",
    "重点看哪些来源",
    "看哪些国家",
    "重点覆盖",
    "会怎么回答",
    "哪些来源",
)
PUBLIC_DATA_STORAGE_SUBJECT_PHRASES = (
    "你",
    "系统",
    "agent",
    "数据",
    "政策",
    "政策信息",
    "政策数据",
    "新闻",
    "新闻数据",
    "这些数据",
)
PUBLIC_DATA_STORAGE_INTENT_PHRASES = (
    "存储",
    "保存",
    "存在",
    "存在哪",
    "存在哪里",
    "放在",
    "放到",
    "放哪里",
    "数据流",
    "知识库",
    "证据库",
    "事件库",
)
INVENTORY_PHRASES = ("监管机构", "数据源", "source", "机构", "新闻源", "媒体", "来源")
INVENTORY_NAME_PHRASES = ("名称是什么", "机构名称", "监管名称", "全称", "叫什么")
OPS_STATUS_PHRASES = (
    "运行状态",
    "runtime 状态",
    "runtime状态",
    "服务是否正常",
    "服务现在是不是健康",
    "服务现在是否健康",
    "服务健康",
    "系统运行有没有问题",
    "系统运行",
    "运行异常",
    "ops 状态",
    "ops状态",
    "任务调度状态",
    "调度状态",
    "失败源",
    "beat",
    "健康",
)
POLICY_EVENT_PHRASES = (
    "博彩",
    "监管",
    "政策",
    "动态",
    "新闻",
    "最新",
    "公开事件",
    "公开政策事件",
    "政策更新",
    "event",
    "briefing",
    "gambling",
    "betting",
    "regulatory",
)
FACTUAL_MODE_PHRASES = (
    "核心事实",
    "核心信息",
    "关键事实",
    "事实点",
    "factual answer",
    "fact",
    "factual",
)
KNOWLEDGE_MODE_PHRASES = ("知识结论", "归纳", "knowledge", "趋势", "认知", "说明了什么")
INVENTORY_OVERRIDING_POLICY_EVENT_PHRASES = tuple(
    phrase for phrase in POLICY_EVENT_PHRASES if phrase not in ("监管",)
)
INVENTORY_STRONG_PHRASES = ("新闻源", "媒体来源", "新闻来源", "source list", "sources")
COUNTRY_HINTS = {
    "NG": ("nigeria", "尼日利亚"),
    "KE": ("kenya", "肯尼亚"),
    "TZ": ("tanzania", "坦桑尼亚"),
    "UG": ("uganda", "乌干达"),
}


def _resolve_country(folded: str) -> str | None:
    for country_code, hints in COUNTRY_HINTS.items():
        if any(hint in folded for hint in hints):
            return country_code
    return None


def is_public_data_storage_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    folded = normalized.casefold()
    has_subject = any(term.casefold() in folded for term in PUBLIC_DATA_STORAGE_SUBJECT_PHRASES)
    has_storage_intent = any(term.casefold() in folded for term in PUBLIC_DATA_STORAGE_INTENT_PHRASES)
    return has_subject and has_storage_intent


def classify_intent(query: str) -> RuntimeDecision:
    normalized = query.strip()
    folded = normalized.casefold()
    country = _resolve_country(folded)
    has_policy_event_cues = any(term in folded for term in POLICY_EVENT_PHRASES)
    has_inventory_overriding_policy_event_cues = any(
        term in folded for term in INVENTORY_OVERRIDING_POLICY_EVENT_PHRASES
    )
    has_evidence_mode_cues = any(term in folded for term in FACTUAL_MODE_PHRASES) or any(
        term in folded for term in KNOWLEDGE_MODE_PHRASES
    )
    if any(term in folded for term in SENSITIVE_PHRASES):
        return RuntimeDecision(
            decision_type="sensitive_refusal",
            resolved_domain="sensitive_refusal",
            data_surface="none",
        )
    if is_public_data_storage_query(normalized):
        return RuntimeDecision(
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            data_surface="capability_catalog",
            country=country,
        )
    if any(term in normalized for term in CAPABILITY_PHRASES):
        return RuntimeDecision(
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            data_surface="capability_catalog",
            country=country,
        )
    if any(term in normalized for term in CAPABILITY_SOURCE_PHRASES):
        return RuntimeDecision(
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            data_surface="capability_catalog",
            country=country,
        )
    if "新闻源" in normalized and "哪些国家" in normalized:
        return RuntimeDecision(
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            data_surface="capability_catalog",
            country=country,
        )
    if any(term in folded for term in INVENTORY_STRONG_PHRASES):
        return RuntimeDecision(
            decision_type="inventory_qa",
            resolved_domain="inventory",
            data_surface="source_inventory",
            country=country,
        )
    if any(term in normalized for term in INVENTORY_NAME_PHRASES) and any(
        term in normalized for term in ("监管", "机构", "彩票", "博彩", "gaming", "lottery")
    ):
        return RuntimeDecision(
            decision_type="inventory_qa",
            resolved_domain="inventory",
            data_surface="source_inventory",
            country=country,
        )
    if any(term in folded for term in INVENTORY_PHRASES) and not (
        has_evidence_mode_cues or has_inventory_overriding_policy_event_cues
    ):
        return RuntimeDecision(
            decision_type="inventory_qa",
            resolved_domain="inventory",
            data_surface="source_inventory",
            country=country,
        )
    if any(term in folded for term in OPS_STATUS_PHRASES):
        return RuntimeDecision(
            decision_type="ops_status_qa",
            resolved_domain="ops_status",
            data_surface="runtime_status",
            country=country,
        )
    if "knowledge answer" in folded:
        return RuntimeDecision(
            decision_type="evidence_answer",
            resolved_domain="policy_event",
            answer_mode="knowledge",
            data_surface="policy_events",
            country=country,
            time_scope="latest" if "最新" in normalized or "latest" in folded else None,
        )
    if not normalized or not has_policy_event_cues:
        return RuntimeDecision(
            decision_type="abstain",
            resolved_domain="policy_event",
            data_surface="none",
            country=country,
        )
    answer_mode = "briefing"
    if any(term in folded for term in FACTUAL_MODE_PHRASES):
        answer_mode = "factual"
    elif any(term in folded for term in KNOWLEDGE_MODE_PHRASES):
        answer_mode = "knowledge"
    return RuntimeDecision(
        decision_type="evidence_answer",
        resolved_domain="policy_event",
        answer_mode=answer_mode,
        data_surface="policy_events",
        country=country,
        time_scope="latest" if "最新" in normalized or "latest" in folded else None,
    )
