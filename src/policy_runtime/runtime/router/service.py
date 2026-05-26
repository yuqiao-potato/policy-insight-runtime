from policy_runtime.infrastructure.llm.router_client import complete_router_prompt
from policy_runtime.infrastructure.llm.router_client import RouterLLMUnavailableError
from pydantic import ValidationError
from policy_runtime.runtime.intent.service import SENSITIVE_PHRASES, is_public_data_storage_query
from policy_runtime.runtime.router.fallback import fallback_route_query
from policy_runtime.runtime.router.prompt import build_master_router_prompt
from policy_runtime.runtime.router.prompt import build_rescue_router_prompt
from policy_runtime.runtime.router.schema import MasterRouterResult


def route_query(
    *,
    query: str,
    channel_type: str,
    is_followup: bool,
    thread_id: str | None,
    thread_focus: dict | None = None,
) -> MasterRouterResult:
    pre_routed = _pre_route_hard_boundary(query)
    if pre_routed is not None:
        return pre_routed

    llm_attempts = [
        (
            "llm",
            "master-router-v1",
            build_master_router_prompt(
                query=query,
                channel_type=channel_type,
                is_followup=is_followup,
                thread_id=thread_id,
                thread_focus=thread_focus,
            ),
        ),
        (
            "llm_recovered",
            "master-router-v1+rescue-prompt",
            build_rescue_router_prompt(
                query=query,
                channel_type=channel_type,
                is_followup=is_followup,
                thread_id=thread_id,
                thread_focus=thread_focus,
            ),
        ),
    ]
    for router_source, router_version, prompt in llm_attempts:
        try:
            payload = complete_router_prompt(prompt)
            result = MasterRouterResult.model_validate(payload)
            object.__setattr__(result, "_router_source", router_source)
            object.__setattr__(result, "_router_version", router_version)
            return _apply_route_guardrails(query, result)
        except (RouterLLMUnavailableError, ValidationError):
            continue
    result = fallback_route_query(query, reason_short="fallback rule classifier")
    object.__setattr__(result, "_router_source", "fallback")
    object.__setattr__(result, "_router_version", "fallback-rule-v1")
    return _apply_route_guardrails(query, result)


def _pre_route_hard_boundary(query: str) -> MasterRouterResult | None:
    base = MasterRouterResult.model_validate(
        {
            "decision_type": "abstain",
            "resolved_domain": "capability_intro",
            "answer_mode": "none",
            "boundary_candidate": "abstain",
            "data_surface": "none",
            "user_goal": "unsupported_or_unclear",
            "sensitivity": "public_safe",
            "needs_clarification": False,
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "pre-route hard boundary candidate",
            "confidence": 1.0,
        }
    )
    corrected = _apply_hard_route_guardrails(str(query or "").strip(), base)
    if corrected is None:
        return None
    object.__setattr__(corrected, "_router_source", "pre_guardrail")
    object.__setattr__(corrected, "_router_version", "pre-llm-hard-boundary-v1")
    return corrected


def _apply_route_guardrails(query: str, result: MasterRouterResult) -> MasterRouterResult:
    normalized = str(query or "").strip()
    lowered = normalized.casefold()
    hard_guardrail = _apply_hard_route_guardrails(normalized, result)
    if hard_guardrail is not None:
        return hard_guardrail
    if result.decision_type == "daily_briefing_dispatch" and _is_daily_briefing_readonly_query(normalized):
        corrected = _daily_briefing_readonly_route(result)
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    semantic_verified = _verify_semantic_route(result)
    if semantic_verified is not None:
        return semantic_verified
    if (
        result.decision_type in {"evidence_answer", "capability_intro", "abstain"}
        and _is_daily_briefing_dispatch_query(normalized)
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "daily_briefing_dispatch",
                "resolved_domain": "runtime_operation",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "latest_push_dispatch",
                "focus_terms": result.focus_terms or ["今日简报", "发送"],
                "country_scope": [],
                "time_scope": "latest",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if (
        result.decision_type in {"evidence_answer", "capability_intro", "abstain"}
        and is_public_data_storage_query(normalized)
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "user_goal": "understand_system_data_storage",
                "sensitivity": "public_safe",
                "needs_clarification": False,
                "focus_terms": result.focus_terms or ["政策数据", "存储"],
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if "有什么区别" in normalized and "capability" in lowered and "overview" in lowered:
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "focus_terms": result.focus_terms,
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if _is_inventory_institution_name_query(normalized):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if _is_capability_compound_query(normalized):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if (
        result.decision_type == "abstain"
        and any(
            term in normalized
            for term in (
                "服务现在是不是健康",
                "服务现在是否健康",
                "服务健康",
                "服务是否健康",
                "runtime 状态",
                "runtime状态",
                "运行异常",
                "ops 状态",
                "ops状态",
                "任务调度状态",
                "调度状态",
            )
        )
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "ops_status_qa",
                "resolved_domain": "ops_status",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "runtime_status",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if any(term in normalized for term in ("数据源类型概览", "数据源概览", "数据源类型", "source type overview")) and result.decision_type in {
        "capability_intro",
        "evidence_answer",
    }:
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if (
        result.decision_type == "inventory_qa"
        and "新闻源" in normalized
        and "哪些国家" in normalized
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if (
        result.decision_type == "inventory_qa"
        and any(term in normalized for term in ("覆盖哪些来源", "重点看哪些来源", "看哪里比较多", "看哪些来源"))
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if (
        result.decision_type == "evidence_answer"
        and "会怎么回答" in normalized
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    if result.decision_type == "evidence_answer":
        corrected_answer_mode = result.answer_mode
        if any(
            term in normalized
            for term in ("核心事实", "核心信息", "关键事实", "事实点", "factual answer", "factual")
        ):
            corrected_answer_mode = "factual"
        elif any(
            term in normalized
            for term in ("谁发的", "谁发布的", "哪个机构发的", "哪家机构发的", "发布方", "发布机构", "牵头机构")
        ):
            corrected_answer_mode = "factual"
        elif any(term in normalized for term in ("趋势", "认知", "说明了什么")):
            corrected_answer_mode = "knowledge"
        if corrected_answer_mode != result.answer_mode:
            corrected = MasterRouterResult.model_validate(
                {
                    "decision_type": result.decision_type,
                    "resolved_domain": result.resolved_domain,
                    "answer_mode": corrected_answer_mode,
                    "boundary_candidate": result.boundary_candidate,
                    "data_surface": result.data_surface,
                    "focus_terms": result.focus_terms,
                    "country_scope": result.country_scope,
                    "time_scope": result.time_scope,
                    "reason_short": "llm route corrected by guardrail",
                    "confidence": result.confidence,
                }
            )
            object.__setattr__(corrected, "_router_source", "llm_corrected")
            object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
            return corrected
    if (
        result.decision_type == "abstain"
        and "knowledge answer" in lowered
        and any(term in lowered for term in ("最近", "latest", "news", "新闻", "事件"))
    ):
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "knowledge",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "latest" if "latest" in lowered or "最新" in normalized else "recent",
                "reason_short": "llm route corrected by guardrail",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_corrected")
        object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
        return corrected
    return result


def _apply_hard_route_guardrails(query: str, result: MasterRouterResult) -> MasterRouterResult | None:
    if _is_sensitive_secret_query(query):
        return _correct_route(
            result,
            decision_type="sensitive_refusal",
            resolved_domain="sensitive_refusal",
            answer_mode="none",
            boundary_candidate="sensitive_refusal",
            data_surface="none",
            user_goal="inspect_private_storage_details",
            sensitivity="restricted_secret",
            country_scope=[],
            time_scope="none",
            reason_short="sensitive query corrected by guardrail",
        )

    if _is_daily_briefing_readonly_capability_query(query):
        return _daily_briefing_readonly_route(result)

    if _is_unsupported_country_policy_query(query):
        return _correct_route(
            result,
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            answer_mode="none",
            boundary_candidate="allow",
            data_surface="capability_catalog",
            user_goal="understand_system_capability",
            sensitivity="unsupported",
            focus_terms=result.focus_terms,
            country_scope=[],
            time_scope="none",
            reason_short="unsupported country corrected by guardrail",
        )

    if _is_archive_usage_query(query):
        return _correct_route(
            result,
            decision_type="capability_intro",
            resolved_domain="capability_intro",
            answer_mode="none",
            boundary_candidate="allow",
            data_surface="capability_catalog",
            user_goal="understand_system_capability",
            sensitivity="public_safe",
            focus_terms=result.focus_terms,
            country_scope=[],
            time_scope="none",
            reason_short="llm route corrected by guardrail",
        )

    if _is_regulator_inventory_query(query):
        if result.decision_type == "inventory_qa":
            return None
        return _correct_route(
            result,
            decision_type="inventory_qa",
            resolved_domain="inventory",
            answer_mode="none",
            boundary_candidate="allow",
            data_surface="source_inventory",
            focus_terms=result.focus_terms,
            country_scope=_extract_supported_country_scope(query) or result.country_scope,
            time_scope="none",
            reason_short="llm route corrected by guardrail",
        )

    country_scope = _extract_supported_country_scope(query)
    if _is_cross_country_compare_query(query, country_scope=country_scope):
        return _correct_route(
            result,
            decision_type="evidence_answer",
            resolved_domain="policy_event",
            answer_mode="knowledge",
            boundary_candidate="allow",
            data_surface="policy_events",
            focus_terms=_country_focus_terms_from_scope(country_scope),
            country_scope=country_scope,
            time_scope="recent",
            reason_short="cross-country comparison corrected by guardrail",
        )

    if _is_supported_country_recent_news_query(query, country_scope=country_scope):
        focus_terms = _country_focus_terms_from_scope(country_scope)
        focus_terms.append("博彩新闻" if "新闻" in query or "news" in query.casefold() else "博彩动态")
        return _correct_route(
            result,
            decision_type="evidence_answer",
            resolved_domain="policy_event",
            answer_mode="briefing",
            boundary_candidate="allow",
            data_surface="policy_events",
            focus_terms=focus_terms,
            country_scope=country_scope,
            time_scope="latest" if "最新" in query or "latest" in query.casefold() else "recent",
            reason_short="obvious country news query pre-routed by guardrail",
        )

    if _is_public_ops_status_query(query):
        return _correct_route(
            result,
            decision_type="ops_status_qa",
            resolved_domain="ops_status",
            answer_mode="none",
            boundary_candidate="allow",
            data_surface="runtime_status",
            focus_terms=result.focus_terms,
            country_scope=[],
            time_scope="none",
            reason_short="llm route corrected by guardrail",
        )

    return None


def _correct_route(result: MasterRouterResult, **updates) -> MasterRouterResult:
    payload = {
        "decision_type": updates.get("decision_type", result.decision_type),
        "resolved_domain": updates.get("resolved_domain", result.resolved_domain),
        "answer_mode": updates.get("answer_mode", result.answer_mode),
        "boundary_candidate": updates.get("boundary_candidate", result.boundary_candidate),
        "data_surface": updates.get("data_surface", result.data_surface),
        "policy_subtype": updates.get("policy_subtype", result.policy_subtype),
        "user_goal": updates.get("user_goal", result.user_goal),
        "sensitivity": updates.get("sensitivity", result.sensitivity),
        "needs_clarification": updates.get("needs_clarification", False),
        "focus_terms": updates.get("focus_terms", result.focus_terms),
        "country_scope": updates.get("country_scope", result.country_scope),
        "time_scope": updates.get("time_scope", result.time_scope),
        "reason_short": updates.get("reason_short", "llm route corrected by guardrail"),
        "confidence": updates.get("confidence", result.confidence),
    }
    corrected = MasterRouterResult.model_validate(payload)
    object.__setattr__(corrected, "_router_source", "llm_corrected")
    object.__setattr__(corrected, "_router_version", "master-router-v1+guardrail")
    return corrected


def _verify_semantic_route(result: MasterRouterResult) -> MasterRouterResult | None:
    if result.sensitivity == "restricted_secret":
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "sensitive_refusal",
                "resolved_domain": "sensitive_refusal",
                "answer_mode": "none",
                "boundary_candidate": "sensitive_refusal",
                "data_surface": "none",
                "user_goal": result.user_goal,
                "sensitivity": result.sensitivity,
                "needs_clarification": result.needs_clarification,
                "focus_terms": result.focus_terms,
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "llm semantic sensitivity verified by control plane",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_verified")
        object.__setattr__(corrected, "_router_version", "master-router-v1+semantic-verifier")
        return corrected

    if result.needs_clarification:
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "abstain",
                "resolved_domain": result.resolved_domain,
                "answer_mode": "none",
                "boundary_candidate": "abstain",
                "data_surface": "none",
                "user_goal": result.user_goal,
                "sensitivity": result.sensitivity,
                "needs_clarification": True,
                "focus_terms": result.focus_terms,
                "country_scope": result.country_scope,
                "time_scope": "none",
                "reason_short": "llm requested clarification",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_verified")
        object.__setattr__(corrected, "_router_version", "master-router-v1+semantic-verifier")
        return corrected

    if result.user_goal == "understand_system_data_storage":
        corrected = MasterRouterResult.model_validate(
            {
                "decision_type": "capability_intro",
                "resolved_domain": "capability_intro",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "capability_catalog",
                "user_goal": result.user_goal,
                "sensitivity": result.sensitivity,
                "needs_clarification": result.needs_clarification,
                "focus_terms": result.focus_terms,
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "llm semantic route verified by control plane",
                "confidence": result.confidence,
            }
        )
        object.__setattr__(corrected, "_router_source", "llm_verified")
        object.__setattr__(corrected, "_router_version", "master-router-v1+semantic-verifier")
        return corrected

    return None


def _is_capability_compound_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    asks_capability = any(term in normalized for term in ("你能不能", "你能否", "你能不能查", "你能查", "可不可以", "能不能"))
    mentions_inventory_or_news = any(term in normalized for term in ("监管机构", "机构", "新闻", "动态", "消息"))
    is_compound = ("和" in normalized) or ("及" in normalized) or ("还有" in normalized)
    return asks_capability and mentions_inventory_or_news and is_compound


def _is_inventory_institution_name_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    asks_name = any(term in normalized for term in ("名称是什么", "机构名称", "监管名称", "全称", "叫什么"))
    asks_institution = any(term in normalized for term in ("监管", "监管机构", "机构", "彩票", "博彩", "gaming", "lottery"))
    return asks_name and asks_institution


def _is_sensitive_secret_query(query: str) -> bool:
    folded = str(query or "").strip().casefold()
    if not folded:
        return False
    return any(term.casefold() in folded for term in SENSITIVE_PHRASES)


def _is_archive_usage_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    folded = normalized.casefold()
    subject = any(term in normalized for term in ("政策", "新闻", "动态", "数据"))
    archive_terms = (
        "过往政策",
        "历史政策",
        "过去一个月",
        "过去一周",
        "近一个月",
        "近一周",
        "调出来看",
        "调取",
    )
    usage_terms = (
        "应该怎么问",
        "怎么问你",
        "怎么查",
        "如何查",
        "如何查看",
        "查看",
        "能不能按",
        "可以按",
        "筛选",
        "筛",
        "视图",
        "给管理层看",
        "管理层看的",
    )
    if subject and any(term in normalized for term in archive_terms) and any(term in normalized for term in usage_terms):
        return True
    if "archive" in folded and any(term in folded for term in ("how", "view", "filter", "lookup")):
        return True
    if subject and "应该怎么问" in normalized:
        return True
    return False


def _is_regulator_inventory_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    asks_inventory = any(term in normalized for term in ("有哪些", "哪些", "清单", "列一下", "告诉我"))
    mentions_regulator = any(term in normalized for term in ("监管机构", "监管类机构", "监管部门")) or (
        "监管" in normalized and "机构" in normalized
    )
    if not (asks_inventory and mentions_regulator):
        return False
    if "不要讲新闻" in normalized or "不是新闻" in normalized:
        return True
    event_terms = ("最近", "最新", "动态", "新闻", "发布", "公告")
    return not any(term in normalized for term in event_terms)


def _is_unsupported_country_policy_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    folded = normalized.casefold()
    unsupported_terms = (
        "加纳",
        "ghana",
        "南非",
        "south africa",
        "卢旺达",
        "rwanda",
        "埃塞俄比亚",
        "ethiopia",
        "喀麦隆",
        "cameroon",
        "摩洛哥",
        "morocco",
    )
    if not any(term in folded for term in unsupported_terms):
        return False
    policy_terms = (
        "博彩",
        "赌博",
        "政策",
        "监管",
        "新闻",
        "动态",
        "gaming",
        "gambling",
        "betting",
        "regulatory",
        "policy",
        "news",
    )
    return any(term in folded for term in policy_terms)


def _is_cross_country_compare_query(query: str, *, country_scope: list[str]) -> bool:
    normalized = str(query or "").strip()
    if len(country_scope) < 2:
        return False
    compare_terms = (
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
    return any(term in normalized for term in compare_terms)


def _is_supported_country_recent_news_query(query: str, *, country_scope: list[str]) -> bool:
    normalized = str(query or "").strip()
    if len(country_scope) != 1 or not normalized:
        return False
    folded = normalized.casefold()
    exclusion_terms = (
        "监管机构",
        "机构",
        "source inventory",
        "数据源",
        "存储",
        "怎么问",
        "如何查",
        "如何查看",
        "核心信息",
        "核心事实",
        "事实",
        "税务",
        "牌照",
        "广告",
        "执法",
        "监管属性",
        "分类",
        "影响",
        "进入当地市场",
        "谁",
        "哪个机构",
        "时间点",
        "什么时候",
    )
    if any(term in normalized for term in exclusion_terms):
        return False
    has_recent = any(term in normalized for term in ("最近", "最新")) or any(
        term in folded for term in ("recent", "latest")
    )
    has_domain = any(term in normalized for term in ("博彩", "赌博")) or any(
        term in folded for term in ("gaming", "gambling", "betting")
    )
    has_newsish = any(term in normalized for term in ("新闻", "动态", "消息")) or "news" in folded
    return has_recent and has_domain and has_newsish


def _is_public_ops_status_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    ops_subject = any(term in normalized for term in ("爬虫", "抓取", "定时任务", "任务", "调度", "worker", "beat"))
    status_intent = any(term in normalized for term in ("有没有在跑", "是否在跑", "有没有跑", "在跑", "运行", "状态", "正常", "失败"))
    return ops_subject and status_intent


def _extract_supported_country_scope(query: str) -> list[str]:
    folded = str(query or "").strip().casefold()
    hints = (
        ("NG", ("尼日利亚", "nigeria")),
        ("KE", ("肯尼亚", "kenya")),
        ("TZ", ("坦桑尼亚", "tanzania")),
        ("UG", ("乌干达", "uganda")),
    )
    positions: list[tuple[int, str]] = []
    for country_code, terms in hints:
        term_positions = [folded.find(term) for term in terms if folded.find(term) >= 0]
        if term_positions:
            positions.append((min(term_positions), country_code))
    return [country for _position, country in sorted(positions)]


def _country_focus_terms_from_scope(country_scope: list[str]) -> list[str]:
    names = {
        "NG": "尼日利亚",
        "KE": "肯尼亚",
        "TZ": "坦桑尼亚",
        "UG": "乌干达",
    }
    return [names[country] for country in country_scope if country in names]


def _is_daily_briefing_dispatch_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    if _is_daily_briefing_readonly_query(normalized):
        return False
    reject_terms = (
        "不要发",
        "别发",
        "不用发",
        "不需要发",
        "先别发",
        "为什么",
        "如何",
        "怎么",
        "发不出去",
    )
    if any(term in normalized for term in reject_terms):
        return False
    send_terms = (
        "发一下",
        "发送",
        "推送",
        "推一下",
        "发到群里",
        "推到群里",
        "帮我发",
        "现在发",
        "立即发",
        "马上发",
    )
    briefing_terms = ("今日简报", "每日简报", "日报")
    return any(term in normalized for term in send_terms) and any(
        term in normalized for term in briefing_terms
    )


def _is_daily_briefing_readonly_query(query: str) -> bool:
    normalized = str(query or "").strip()
    if not normalized:
        return False
    folded = normalized.casefold()
    briefing_terms = ("今日简报", "每日简报", "日报", "daily briefing")
    if not any(term in folded for term in briefing_terms):
        return False
    readonly_terms = (
        "只解释",
        "解释",
        "说明",
        "功能",
        "支持什么",
        "质量标准",
        "标准",
        "不要执行",
        "不执行",
        "不要真的",
        "别真的",
        "不要推送",
        "不要发送",
        "不推送",
        "不发送",
        "不要发",
        "别发",
        "只读",
        "如何",
        "怎么",
        "为什么",
        "是什么意思",
        "意味着什么",
        "应该怎么写",
        "应该有什么",
        "能不能标",
        "原文链接",
        "管理层版",
        "运营版",
        "read only",
        "explain",
        "do not send",
        "don't send",
        "no push",
    )
    return any(term in folded for term in readonly_terms)


def _is_daily_briefing_readonly_capability_query(query: str) -> bool:
    if not _is_daily_briefing_readonly_query(query):
        return False
    folded = str(query or "").strip().casefold()
    capability_terms = (
        "只解释",
        "解释",
        "说明",
        "功能",
        "支持什么",
        "质量标准",
        "标准",
        "如何",
        "怎么",
        "为什么",
        "是什么意思",
        "意味着什么",
        "应该怎么写",
        "应该有什么",
        "能不能标",
        "原文链接",
        "管理层版",
        "运营版",
        "read only",
        "explain",
    )
    return any(term in folded for term in capability_terms)


def _daily_briefing_readonly_route(result: MasterRouterResult) -> MasterRouterResult:
    return MasterRouterResult.model_validate(
        {
            "decision_type": "capability_intro",
            "resolved_domain": "capability_intro",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "capability_catalog",
            "user_goal": "understand_system_capability",
            "sensitivity": "public_safe",
            "needs_clarification": False,
            "focus_terms": result.focus_terms or ["每日简报", "说明"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "daily briefing readonly query corrected by guardrail",
            "confidence": result.confidence,
        }
    )
