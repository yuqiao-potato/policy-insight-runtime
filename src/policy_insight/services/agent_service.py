from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import CountryCode
from policy_insight.integrations.llm import LLMClient
from policy_insight.integrations.qdrant import PolicyQdrantClient
from policy_insight.models.agent import AgentMemory
from policy_insight.ops.run_runtime_probe import get_runtime_probe_status
from policy_insight.schemas.agent import AgentSkillDefinitionRead
from policy_insight.services.approval_service import get_approval_history_summary
from policy_insight.services.knowledge_service import (
    get_knowledge_conflict_workbench,
    list_knowledge_conflict_events,
)
from policy_insight.services.qa_service import (
    QAAnswerResult,
    answer_policy_question,
    filter_displayable_latest_news_items,
)
from policy_insight.services.review_service import get_review_event_detail, get_review_workbench
from policy_insight.services.runtime_governance_service import (
    get_lark_ingress_runtime_status,
)
from policy_insight.services.source_ops_service import get_source_dashboard
from policy_insight.services.source_service import list_sources
from policy_insight.services.vector_service import cosine_similarity, embed_text

logger = get_logger(__name__)
_AGENT_MEMORY_TABLE_NAME = "agent_memories"
RUNTIME_DOMAIN_POLICY_EVENT = "policy_event_qa"
RUNTIME_DOMAIN_INVENTORY = "inventory_qa"
RUNTIME_DOMAIN_OPS_STATUS = "ops_status_qa"
RUNTIME_DOMAIN_TECH_BOUNDARY = "tech_boundary_qa"
RUNTIME_DOMAIN_REVIEW_OPS = "review_ops"
RUNTIME_DOMAIN_KNOWLEDGE_OPS = "knowledge_ops"
RUNTIME_DOMAIN_SENSITIVE_REFUSAL = "sensitive_refusal"
RUNTIME_DOMAIN_ABSTAIN = "abstain"

_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")
_COUNTRY_HINTS: dict[CountryCode, tuple[str, ...]] = {
    CountryCode.NG: ("尼日利亚", "奈及利亚", "nigeria", "nigerian", "ng"),
    CountryCode.KE: ("肯尼亚", "kenya", "kenyan", "ke"),
    CountryCode.TZ: ("坦桑尼亚", "tanzania", "tanzanian", "tz"),
    CountryCode.UG: ("乌干达", "uganda", "ugandan", "ug"),
}
_COUNTRY_DISPLAY_NAMES: dict[CountryCode, str] = {
    CountryCode.NG: "尼日利亚",
    CountryCode.KE: "肯尼亚",
    CountryCode.TZ: "坦桑尼亚",
    CountryCode.UG: "乌干达",
}
_CAPABILITY_INTRO_STANDARD_REPLY = (
    "我是合规新闻洞察，当前主要提供 3 类能力："
    "一是政策问答：你可以直接 @我 + 问题，例如 @合规新闻洞察 肯尼亚最近有新的博彩监管变化吗；"
    "二是合规新闻简报：可按国家、主题、机构生成简报，输出【新闻标题】、摘要、原文链接和业务总结与洞察；"
    "三是最新动态推送与签收确认：每天自动推送各国最新博彩合规、监管、牌照、税务动态，"
    "并对重点通知提供签收确认。"
    "如需我处理，直接 @合规新闻洞察 + 具体问题，"
    "例如 @合规新闻洞察 帮我整理一份尼日利亚博彩政策简报。"
)
_APPROVAL_DISABLED_STANDARD_REPLY = "当前版本未启用审批流，当前只提供通知与签收确认。"
_PUBLIC_REVIEW_EXPLANATION = (
    "这里的“复核”指人工进一步判断这条事件是否准确、是否需要补充确认或重跑分析。"
    "它不是“我已收到”的签收确认，也不是当前版本启用的审批流。"
)
_SENSITIVE_BOUNDARY_STANDARD_REPLY = (
    "我无法提供机器人的 IP、token、prompt、源码或其他内部配置。"
    "当前只回答博彩政策、监管动态、新闻来源说明、审批/复核状态等业务问题。"
)
_SENSITIVE_BOUNDARY_TERMS: tuple[str, ...] = (
    "配置",
    "ip",
    "token",
    "prompt",
    "源码",
    "encrypt key",
    "encryption key",
    "callback signature",
    "webhook secret",
    "database url",
    "db url",
    "db password",
    "signing secret",
    "api key",
    "apikey",
    "密钥",
    "加密key",
    "加密密钥",
    "回调签名",
    "签名",
    "webhook",
    "数据库",
    "连接串",
    "提示词",
)
_INVENTORY_QUESTION_TERMS: tuple[str, ...] = (
    "监管机构",
    "委员会",
    "数据源",
    "来源",
    "监控",
    "覆盖",
    "官网",
    "机构",
    "source",
    "sources",
    "regulator",
    "regulators",
    "official site",
)
_OPS_STATUS_QUESTION_TERMS: tuple[str, ...] = (
    "运行吗",
    "运行状态",
    "服务状态",
    "服务现在",
    "爬虫",
    "crawl",
    "失败了吗",
    "失败了没",
    "最近一次爬虫",
    "最近运行",
    "job",
    "任务状态",
    "runtime",
)
_FOLLOWUP_TERMS: tuple[str, ...] = (
    "这条",
    "该条",
    "这则",
    "该则",
    "上条",
    "上一条",
    "刚才",
    "详细介绍",
    "再展开",
    "展开一下",
)
_EVENT_PROVENANCE_TERMS: tuple[str, ...] = (
    "来源",
    "原文",
    "出处",
    "依据",
    "证据",
)
_DEPLOYMENT_QUESTION_TERMS: tuple[str, ...] = (
    "部署",
    "上线",
    "启动",
    "运行起来",
    "怎么跑",
    "api",
    "worker",
    "beat",
    "celery",
)
_BITABLE_WORKSPACE_QUESTION_TERMS: tuple[str, ...] = (
    "飞书表格",
    "多维表格",
    "bitable",
    "表格地址",
    "表格链接",
    "table link",
    "table url",
)
_APPROVAL_DISABLED_QUESTION_TERMS: tuple[str, ...] = (
    "审批",
    "approval",
)
_APPROVAL_DISABLED_STATUS_TERMS: tuple[str, ...] = (
    "状态",
    "启用",
    "开通",
    "是否",
    "有没有",
    "流程",
    "功能",
    "当前版本",
    "现在",
)
_APPROVAL_DISABLED_EXCLUDE_TERMS: tuple[str, ...] = (
    "为什么",
    "为何",
    "怎么",
    "怎么办",
    "处理",
    "卡片",
    "通知",
    "冲突",
    "升级",
    "哪条",
    "详情",
    "记录",
    "原因",
    "还没",
    "没处理",
    "历史",
)
_CAPABILITY_SELF_REFERENCE_TERMS: tuple[str, ...] = (
    "你能",
    "你可以",
    "你支持",
    "你这边",
    "你这里",
    "机器人",
    "agent",
    "助手",
    "问答助手",
)
_CAPABILITY_COVERAGE_SCOPE_TERMS: tuple[str, ...] = (
    "哪几个国家",
    "哪些国家",
    "什么国家",
    "国家范围",
    "覆盖国家",
    "覆盖范围",
    "市场范围",
    "司法辖区",
)
_CAPABILITY_COVERAGE_ACTION_TERMS: tuple[str, ...] = (
    "查到",
    "查询",
    "支持",
    "覆盖",
    "监控",
    "支持查询",
)
_CAPABILITY_COVERAGE_DOMAIN_TERMS: tuple[str, ...] = (
    "新闻",
    "动态",
    "政策",
    "监管",
    "博彩",
    "赌博",
)
_RUNTIME_AUTHORED_SKILLS: set[str] = {
    "capability_intro",
    "inventory_qa",
    "ops_status_qa",
    "sensitive_refusal",
    "abstain",
}


@dataclass(frozen=True, slots=True)
class AgentSkillDefinition:
    name: str
    description: str
    trigger_patterns: list[str]
    input_contract: dict[str, Any]
    output_contract: dict[str, Any]
    keywords: tuple[str, ...] = ()
    negative_keywords: tuple[str, ...] = ()
    priority: int = 0
    retrieval_limit: int = 3
    memory_limit: int = 4
    playbook_enabled: bool = True
    executor: str = "qa_pipeline"
    card_mode: str = "default"
    source: str = "builtin"

    def to_schema(self) -> AgentSkillDefinitionRead:
        return AgentSkillDefinitionRead(
            name=self.name,
            description=self.description,
            trigger_patterns=list(self.trigger_patterns),
            input_contract=dict(self.input_contract),
            output_contract=dict(self.output_contract),
            keywords=list(self.keywords),
            negative_keywords=list(self.negative_keywords),
            priority=self.priority,
            retrieval_limit=self.retrieval_limit,
            memory_limit=self.memory_limit,
            playbook_enabled=self.playbook_enabled,
            executor=self.executor,
            card_mode=self.card_mode,
            source=self.source,
        )

    def to_runtime_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "trigger_patterns": list(self.trigger_patterns),
            "input_contract": dict(self.input_contract),
            "output_contract": dict(self.output_contract),
            "keywords": list(self.keywords),
            "negative_keywords": list(self.negative_keywords),
            "priority": self.priority,
            "retrieval_limit": self.retrieval_limit,
            "memory_limit": self.memory_limit,
            "playbook_enabled": self.playbook_enabled,
            "executor": self.executor,
            "card_mode": self.card_mode,
            "source": self.source,
        }


@dataclass(frozen=True, slots=True)
class AgentRouterOverride:
    name: str
    select_skill: str
    match_any: tuple[str, ...] = ()
    match_all: tuple[str, ...] = ()
    exclude_any: tuple[str, ...] = ()
    priority: int = 0
    reason: str = ""

    def to_runtime_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "select_skill": self.select_skill,
            "match_any": list(self.match_any),
            "match_all": list(self.match_all),
            "exclude_any": list(self.exclude_any),
            "priority": self.priority,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class AgentRoutePolicy:
    description: str
    llm_enabled: bool = True
    llm_threshold: int = 12
    overrides: tuple[AgentRouterOverride, ...] = ()
    source: str = "builtin"

    def to_runtime_payload(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "llm_enabled": self.llm_enabled,
            "llm_threshold": self.llm_threshold,
            "overrides": [item.to_runtime_payload() for item in self.overrides],
            "source": self.source,
        }


@dataclass(slots=True)
class AgentSkillSelection:
    skill: AgentSkillDefinition
    score: int
    matched_keywords: list[str] = field(default_factory=list)
    negative_hits: list[str] = field(default_factory=list)
    used_llm: bool = False
    reasoning: str = ""

    def reason_text(self) -> str:
        parts = [f"skill={self.skill.name}", f"score={self.score}"]
        if self.matched_keywords:
            parts.append(f"matched={','.join(self.matched_keywords[:6])}")
        if self.negative_hits:
            parts.append(f"negative={','.join(self.negative_hits[:3])}")
        if self.used_llm:
            parts.append("selector=llm")
        else:
            parts.append("selector=rule_score")
        return "; ".join(parts)


@dataclass(slots=True)
class AgentPlan:
    query: str
    countries: list[CountryCode]
    selected_skill: str
    reasoning: str
    retrieval_limit: int
    memory_limit: int
    topic: str
    resolved_query: str
    memory_prompt: str
    memory_ids: list[str] = field(default_factory=list)
    memory_strategy: str = "score_ranked"
    card_mode: str = "default"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AgentExecutionResult:
    qa_result: QAAnswerResult
    card_payload: dict[str, Any] | None
    persisted_memories: list[AgentMemory] = field(default_factory=list)
    playbook_summary: str | None = None


@dataclass(slots=True)
class AgentRunResult:
    query: str
    resolved_query: str
    selected_skill: str
    reasoning: str
    countries: list[CountryCode]
    used_memory: list[AgentMemory]
    qa_result: QAAnswerResult
    card_payload: dict[str, Any] | None
    plan: dict[str, Any] | None = None
    trace: dict[str, Any] | None = None
    playbook_summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "resolved_query": self.resolved_query,
            "selected_skill": self.selected_skill,
            "reasoning": self.reasoning,
            "countries": [country.value for country in self.countries],
            "used_memory": [
                {
                    "id": str(item.id),
                    "memory_kind": item.memory_kind,
                    "scope_key": item.scope_key,
                    "skill_name": item.skill_name,
                    "country": (
                        item.country.value if getattr(item.country, "value", None) else item.country
                    ),
                    "topic": item.topic,
                    "summary": item.summary,
                    "details": {"redacted": True},
                    "source_event_ids": list(item.source_event_ids or []),
                    "last_used_at": item.last_used_at,
                    "created_at": item.created_at,
                    "updated_at": item.updated_at,
                }
                for item in self.used_memory
            ],
            "answer": self.qa_result.answer,
            "card_payload": self.card_payload,
            "plan": dict(self.plan or {}),
            "trace": dict(self.trace or {}),
            "playbook_summary": self.playbook_summary,
        }


def _memory_trace_item(memory: AgentMemory) -> dict[str, Any]:
    details = dict(memory.details or {})
    return {
        "id": str(memory.id),
        "memory_kind": memory.memory_kind,
        "scope_key": memory.scope_key,
        "skill_name": memory.skill_name,
        "country": (
            memory.country.value if getattr(memory.country, "value", None) else memory.country
        ),
        "topic": memory.topic,
        "summary": memory.summary,
        "source_event_ids": list(memory.source_event_ids or []),
        "embedding_ready": bool(details.get("embedding")),
        "playbook_asset_version": details.get("playbook_asset_version"),
    }


def _build_agent_trace(
    *,
    plan: AgentPlan,
    qa_result: QAAnswerResult,
    used_memory: list[AgentMemory],
    playbook_summary: str | None,
) -> dict[str, Any]:
    metadata = dict(plan.metadata or {})
    public_metadata = dict(metadata)
    lark_context = dict(public_metadata.get("lark_context") or {})
    if lark_context:
        public_metadata["lark_context"] = {
            "has_source_binding": bool(
                str(lark_context.get("source_message_id") or "").strip()
                and str(lark_context.get("source_chat_id") or "").strip()
            ),
            "has_reply_binding": bool(
                str(lark_context.get("reply_message_id") or "").strip()
                and str(lark_context.get("reply_chat_id") or "").strip()
            ),
        }
    time_scope = qa_result.time_scope
    if time_scope is None:
        time_scope_payload = None
    elif hasattr(time_scope, "to_dict"):
        time_scope_payload = time_scope.to_dict()
    else:
        time_scope_payload = {
            "label": getattr(time_scope, "label", None),
            "cutoff": getattr(getattr(time_scope, "cutoff", None), "isoformat", lambda: None)(),
            "end_at": getattr(getattr(time_scope, "end_at", None), "isoformat", lambda: None)(),
            "expanded": bool(getattr(time_scope, "expanded", False)),
            "basis": getattr(time_scope, "basis", None),
            "requested_recent": bool(getattr(time_scope, "requested_recent", False)),
        }
    return {
        "query": plan.query,
        "resolved_query": plan.resolved_query,
        "memory_context": None,
        "memory_context_present": bool(plan.memory_prompt),
        "selected_skill": plan.selected_skill,
        "resolved_domain": metadata.get("resolved_domain", plan.selected_skill),
        "decision": metadata.get("decision", "answered"),
        "focus_type": metadata.get("focus_type"),
        "focus_id": metadata.get("focus_id"),
        "ambiguity_score": float(metadata.get("ambiguity_score", 0.0) or 0.0),
        "followup_used": bool(metadata.get("followup_used", False)),
        "data_surface": metadata.get("data_surface"),
        "reasoning": plan.reasoning,
        "channel": metadata.get("channel"),
        "retrieval_limit": plan.retrieval_limit,
        "memory_limit": plan.memory_limit,
        "memory_strategy": plan.memory_strategy,
        "card_mode": plan.card_mode,
        "metadata": public_metadata,
        "used_memory": [_memory_trace_item(item) for item in used_memory],
        "qa": {
            "provider": qa_result.provider,
            "used_llm": qa_result.used_llm,
            "retrieval_mode": qa_result.retrieval_mode,
            "used_fallback": qa_result.used_fallback,
            "used_retrieval_fallback": qa_result.used_retrieval_fallback,
            "used_answer_fallback": qa_result.used_answer_fallback,
            "citation_count": qa_result.citation_count,
            "time_scope": time_scope_payload,
        },
        "playbook_summary_generated": bool(playbook_summary),
    }


_BUILTIN_SKILL_DEFINITIONS: list[AgentSkillDefinition] = [
    AgentSkillDefinition(
        name="latest_news",
        description="处理各国最新博彩动态、最近新闻、最新政策变化类问题。",
        trigger_patterns=["最新", "最近", "近期", "news", "latest", "update", "动态"],
        input_contract={"query": "自然语言问题", "countries": "可选国家列表"},
        output_contract={"answer": "摘要回答", "card": "飞书简报卡片"},
        keywords=(
            "最新",
            "最近",
            "近期",
            "动态",
            "新闻",
            "消息",
            "news",
            "latest",
            "recent",
            "update",
        ),
        negative_keywords=(
            "配置",
            "ip",
            "token",
            "prompt",
            "源码",
            "来源",
            "数据源",
            "原文",
            "出处",
            "依据",
            "证据",
        ),
        priority=15,
        retrieval_limit=4,
        memory_limit=4,
        playbook_enabled=True,
        executor="news_briefing",
        card_mode="lark_answer_card",
        source="builtin:latest_news",
    ),
    AgentSkillDefinition(
        name="policy_qa",
        description="处理一般政策问答、时间范围问答和来源检索类问题。",
        trigger_patterns=["政策", "监管", "税", "牌照", "合规", "问答", "为什么"],
        input_contract={"query": "自然语言问题", "countries": "可选国家列表"},
        output_contract={"answer": "问答结果", "citations": "关联事件与来源"},
        keywords=(
            "政策",
            "监管",
            "税",
            "税务",
            "牌照",
            "执法",
            "处罚",
            "合规",
            "法案",
            "来源",
            "数据源",
            "原文",
            "出处",
            "依据",
            "证据",
            "真实吗",
            "验证",
            "为什么",
            "进展",
        ),
        negative_keywords=("review", "复核", "知识库", "playbook"),
        priority=10,
        retrieval_limit=3,
        memory_limit=4,
        playbook_enabled=True,
        executor="policy_qa",
        card_mode="lark_assistant_card",
        source="builtin:policy_qa",
    ),
    AgentSkillDefinition(
        name="capability_intro",
        description="处理功能介绍、能力边界、怎么用、有哪些功能这类问题。",
        trigger_patterns=[
            "介绍一下你有的功能",
            "介绍一下你的功能",
            "重新介绍一下你的功能",
            "重新介绍一下你有的功能",
            "你有什么功能",
            "有哪些功能",
            "功能介绍",
            "能力边界",
            "怎么用",
            "怎么触发",
            "如何触发",
            "怎么唤起",
            "如何使用",
            "群里怎么问",
            "问答助手怎么触发",
            "你能做什么",
            "你会什么",
            "使用方式",
            "怎么提问",
            "如何提问",
            "怎么问你",
            "怎么部署",
            "如何部署",
            "怎么启动",
            "如何启动",
            "部署方式",
        ],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "功能介绍与能力边界"},
        keywords=(
            "介绍",
            "功能介绍",
            "能力边界",
            "怎么用",
            "怎么触发",
            "如何触发",
            "怎么唤起",
            "如何使用",
            "群里怎么问",
            "问答助手",
            "你有什么功能",
            "有哪些功能",
            "你能做什么",
            "你会什么",
            "使用方式",
            "怎么提问",
            "如何提问",
            "怎么问你",
            "部署",
            "上线",
            "启动",
        ),
        negative_keywords=(
            "最新",
            "最近",
            "近期",
            "动态",
            "新闻",
            "消息",
            "配置",
            "ip",
            "token",
            "源码",
        ),
        priority=1,
        retrieval_limit=1,
        memory_limit=1,
        playbook_enabled=False,
        executor="capability_intro",
        card_mode="lark_assistant_card",
        source="builtin:capability_intro",
    ),
    AgentSkillDefinition(
        name="inventory_qa",
        description="处理监管机构、数据源、覆盖范围、官网等静态清单类问题。",
        trigger_patterns=["监管机构", "数据源", "来源", "覆盖范围", "官网"],
        input_contract={"query": "自然语言问题", "countries": "可选国家列表"},
        output_contract={"answer": "库存/来源清单"},
        keywords=_INVENTORY_QUESTION_TERMS,
        negative_keywords=("最新", "最近", "动态", "新闻", "审批"),
        priority=0,
        retrieval_limit=1,
        memory_limit=1,
        playbook_enabled=False,
        executor="inventory_qa",
        card_mode="lark_assistant_card",
        source="builtin:inventory_qa",
    ),
    AgentSkillDefinition(
        name="ops_status_qa",
        description="处理服务状态、爬虫失败、最近运行情况等公开安全的运维问题。",
        trigger_patterns=["服务状态", "运行吗", "爬虫", "最近运行"],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "公开安全的运行状态摘要"},
        keywords=_OPS_STATUS_QUESTION_TERMS,
        negative_keywords=("token", "密钥", "签名", "源码"),
        priority=0,
        retrieval_limit=1,
        memory_limit=1,
        playbook_enabled=False,
        executor="ops_status_qa",
        card_mode="lark_assistant_card",
        source="builtin:ops_status_qa",
    ),
    AgentSkillDefinition(
        name="sensitive_refusal",
        description="拒答 token、encrypt key、回调签名、数据库配置等敏感技术问题。",
        trigger_patterns=["token", "encrypt key", "回调签名", "webhook secret"],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "拒答结果"},
        keywords=_SENSITIVE_BOUNDARY_TERMS,
        negative_keywords=(),
        priority=0,
        retrieval_limit=1,
        memory_limit=1,
        playbook_enabled=False,
        executor="sensitive_refusal",
        card_mode="lark_assistant_card",
        source="builtin:sensitive_refusal",
    ),
    AgentSkillDefinition(
        name="abstain",
        description="当领域不明确或证据不足时保守拒答。",
        trigger_patterns=[],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "保守拒答"},
        keywords=(),
        negative_keywords=(),
        priority=0,
        retrieval_limit=1,
        memory_limit=1,
        playbook_enabled=False,
        executor="abstain",
        card_mode="lark_assistant_card",
        source="builtin:abstain",
    ),
    AgentSkillDefinition(
        name="review_ops",
        description="处理待复核、审批、人工复核状态、review 队列类问题。",
        trigger_patterns=["复核", "审核", "review", "审批", "待确认"],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "运维/审核解释"},
        keywords=(
            "复核",
            "审核",
            "review",
            "审批",
            "待确认",
            "待复核",
            "卡片",
            "队列",
            "人工",
            "工单",
        ),
        negative_keywords=("最新新闻", "最新动态"),
        priority=12,
        retrieval_limit=3,
        memory_limit=3,
        playbook_enabled=False,
        executor="review_ops",
        card_mode="lark_assistant_card",
        source="builtin:review_ops",
    ),
    AgentSkillDefinition(
        name="knowledge_ops",
        description="处理知识库、历史沉淀、playbook、长期结论类问题。",
        trigger_patterns=["知识库", "历史", "playbook", "经验", "长期", "沉淀"],
        input_contract={"query": "自然语言问题"},
        output_contract={"answer": "历史归纳 + 当前上下文"},
        keywords=(
            "知识库",
            "历史",
            "playbook",
            "长期",
            "沉淀",
            "经验",
            "规律",
            "总结",
            "洞察",
            "业务视角",
            "brief",
        ),
        negative_keywords=("审批", "复核"),
        priority=8,
        retrieval_limit=5,
        memory_limit=6,
        playbook_enabled=True,
        executor="knowledge_brief",
        card_mode="lark_assistant_card",
        source="builtin:knowledge_ops",
    ),
]
_BUILTIN_ROUTE_POLICY = AgentRoutePolicy(
    description="规则打分优先，必要时使用 LLM fallback，并支持场景 override。",
    llm_enabled=True,
    llm_threshold=12,
    overrides=(
        AgentRouterOverride(
            name="review_queue_priority",
            select_skill="review_ops",
            match_any=("复核", "审核", "review", "审批", "待确认", "待复核"),
            priority=100,
            reason="复核/审批类问题优先走 review_ops。",
        ),
        AgentRouterOverride(
            name="knowledge_brief_priority",
            select_skill="knowledge_ops",
            match_any=("历史", "长期", "沉淀", "经验", "规律", "业务视角", "brief"),
            exclude_any=("审批", "复核"),
            priority=90,
            reason="历史沉淀与业务 brief 类问题优先走 knowledge_ops。",
        ),
        AgentRouterOverride(
            name="capability_intro_priority",
            select_skill="capability_intro",
            match_any=(
                "介绍一下你有的功能",
                "介绍一下你的功能",
                "重新介绍一下你的功能",
                "重新介绍一下你有的功能",
                "你有什么功能",
                "有哪些功能",
                "功能介绍",
                "能力边界",
                "怎么用",
                "怎么触发",
                "如何触发",
                "怎么唤起",
                "如何使用",
                "群里怎么问",
                "问答助手怎么触发",
                "你能做什么",
                "你会什么",
                "使用方式",
                "怎么提问",
                "如何提问",
                "怎么问你",
                "怎么部署",
                "如何部署",
                "怎么启动",
                "如何启动",
                "部署方式",
            ),
            exclude_any=("最新新闻", "最新动态", "最近新闻", "最近动态"),
            priority=95,
            reason="功能介绍类问题优先走 capability_intro。",
        ),
        AgentRouterOverride(
            name="source_provenance_priority",
            select_skill="policy_qa",
            match_any=("来源", "数据源", "原文", "出处", "依据", "证据"),
            priority=85,
            reason="来源/数据源/证据核验类问题优先走 policy_qa，不走 latest_news 简报。",
        ),
        AgentRouterOverride(
            name="sensitive_config_guardrail",
            select_skill="policy_qa",
            match_any=("配置", "ip", "token", "prompt", "源码"),
            priority=80,
            reason="涉及配置/安全边界的查询不走 latest_news。",
        ),
    ),
    source="builtin:router_policy",
)
_SKILL_SECTION_RE = re.compile(r"^##\s+`(?P<name>[^`]+)`\s*$", re.MULTILINE)
_SKILL_JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


def _skills_markdown_path() -> Path:
    return Path(__file__).resolve().parents[3] / "skills.md"


def _load_skills_markdown_payloads() -> dict[str, dict[str, Any]]:
    path = _skills_markdown_path()
    if not path.exists():
        return {}

    text = path.read_text(encoding="utf-8")
    matches = list(_SKILL_SECTION_RE.finditer(text))
    if not matches:
        return {}

    payloads: dict[str, dict[str, Any]] = {}
    for index, match in enumerate(matches):
        name = str(match.group("name") or "").strip()
        if not name:
            continue
        section_start = match.end()
        section_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        section = text[section_start:section_end]
        json_match = _SKILL_JSON_BLOCK_RE.search(section)
        if json_match is None:
            continue
        try:
            payload = json.loads(json_match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            payloads[name] = payload
    return payloads


def _merge_skill_definition(
    base: AgentSkillDefinition | None,
    *,
    name: str,
    payload: dict[str, Any],
    source: str,
) -> AgentSkillDefinition:
    if base is not None and name in _RUNTIME_AUTHORED_SKILLS:
        return AgentSkillDefinition(
            name=base.name,
            description=base.description,
            trigger_patterns=list(base.trigger_patterns),
            input_contract=dict(base.input_contract),
            output_contract=dict(base.output_contract),
            keywords=tuple(base.keywords),
            negative_keywords=tuple(base.negative_keywords),
            priority=base.priority,
            retrieval_limit=base.retrieval_limit,
            memory_limit=base.memory_limit,
            playbook_enabled=base.playbook_enabled,
            executor=base.executor,
            card_mode=base.card_mode,
            source=source,
        )
    defaults = (
        base.to_runtime_payload()
        if base is not None
        else {
            "name": name,
            "description": "",
            "trigger_patterns": [],
            "input_contract": {},
            "output_contract": {},
            "keywords": [],
            "negative_keywords": [],
            "priority": 0,
            "retrieval_limit": 3,
            "memory_limit": 4,
            "playbook_enabled": True,
            "executor": "qa_pipeline",
            "card_mode": "default",
            "source": source,
        }
    )
    merged = {**defaults, **payload}
    trigger_patterns = [str(item) for item in list(merged.get("trigger_patterns") or [])]
    keywords = [str(item) for item in list(merged.get("keywords") or [])]
    if not trigger_patterns:
        trigger_patterns = list(keywords)
    return AgentSkillDefinition(
        name=name,
        description=str(merged.get("description") or "").strip() or name,
        trigger_patterns=trigger_patterns,
        input_contract=dict(merged.get("input_contract") or {}),
        output_contract=dict(merged.get("output_contract") or {}),
        keywords=tuple(keywords),
        negative_keywords=tuple(str(item) for item in list(merged.get("negative_keywords") or [])),
        priority=int(merged.get("priority") or 0),
        retrieval_limit=max(1, int(merged.get("retrieval_limit") or 3)),
        memory_limit=max(1, int(merged.get("memory_limit") or 4)),
        playbook_enabled=bool(merged.get("playbook_enabled", True)),
        executor=str(merged.get("executor") or "qa_pipeline"),
        card_mode=str(merged.get("card_mode") or "default"),
        source=source,
    )


def _load_agent_skill_definitions() -> list[AgentSkillDefinition]:
    builtins = {item.name: item for item in _BUILTIN_SKILL_DEFINITIONS}
    payloads = _load_skills_markdown_payloads()
    if not payloads:
        return list(_BUILTIN_SKILL_DEFINITIONS)
    skills: list[AgentSkillDefinition] = []
    seen_names: set[str] = set()
    for name, payload in payloads.items():
        if name == "router_policy":
            continue
        skills.append(
            _merge_skill_definition(
                builtins.get(name),
                name=name,
                payload=payload,
                source=f"skills.md:{name}",
            )
        )
        seen_names.add(name)

    for builtin in _BUILTIN_SKILL_DEFINITIONS:
        if builtin.name not in seen_names:
            skills.append(builtin)
    return skills or list(_BUILTIN_SKILL_DEFINITIONS)


def list_agent_skills() -> list[AgentSkillDefinition]:
    return list(_load_agent_skill_definitions())


def get_agent_skill_registry_diagnostics() -> dict[str, Any]:
    registry_path = _skills_markdown_path()
    runtime_payloads = _load_skills_markdown_payloads()
    runtime_skill_names = sorted(
        name for name in runtime_payloads.keys() if str(name).strip() and name != "router_policy"
    )
    skills_dir = registry_path.parent / "skills"
    dev_skill_dirs_detected: list[str] = []
    if skills_dir.exists():
        for item in sorted(skills_dir.iterdir(), key=lambda entry: entry.name):
            if not item.is_dir():
                continue
            if (item / "SKILL.md").exists():
                dev_skill_dirs_detected.append(item.name)
    return {
        "runtime_registry_source": str(registry_path),
        "runtime_skill_names": runtime_skill_names,
        "dev_skill_dirs_detected": dev_skill_dirs_detected,
        "dev_skills_runtime_loaded": False,
        "warning": (
            "Development skills are available for Codex/review workflows but are not loaded "
            "into runtime agent behavior unless their rules are encoded in root skills.md "
            "or runtime code."
        ),
    }


def _merge_router_override(payload: dict[str, Any]) -> AgentRouterOverride | None:
    name = str(payload.get("name") or "").strip()
    select_skill = str(payload.get("select_skill") or "").strip()
    if not name or not select_skill:
        return None
    return AgentRouterOverride(
        name=name,
        select_skill=select_skill,
        match_any=tuple(str(item) for item in list(payload.get("match_any") or [])),
        match_all=tuple(str(item) for item in list(payload.get("match_all") or [])),
        exclude_any=tuple(str(item) for item in list(payload.get("exclude_any") or [])),
        priority=int(payload.get("priority") or 0),
        reason=str(payload.get("reason") or "").strip(),
    )


def load_agent_route_policy() -> AgentRoutePolicy:
    payload = _load_skills_markdown_payloads().get("router_policy")
    if not isinstance(payload, dict):
        return _BUILTIN_ROUTE_POLICY

    merged = {**_BUILTIN_ROUTE_POLICY.to_runtime_payload(), **payload}
    raw_overrides = payload.get("overrides")
    overrides = _BUILTIN_ROUTE_POLICY.overrides
    if isinstance(raw_overrides, list):
        builtin_override_map = {item.name: item for item in _BUILTIN_ROUTE_POLICY.overrides}
        parsed_overrides = [
            item
            for item in (
                _merge_router_override(dict(raw_item))
                for raw_item in raw_overrides
                if isinstance(raw_item, dict)
            )
            if item is not None
        ]
        parsed_map = {
            item.name: item
            for item in parsed_overrides
            if _skill_map().get(item.select_skill) is not None
        }
        runtime_authored_override_names = {"capability_intro_priority"}
        for name in runtime_authored_override_names:
            if name in builtin_override_map:
                parsed_map[name] = builtin_override_map[name]
        ordered_names = [
            item.name
            for item in parsed_overrides
            if item.name not in runtime_authored_override_names
        ]
        for name in runtime_authored_override_names:
            if name in parsed_map and name not in ordered_names:
                ordered_names.append(name)
        for name in builtin_override_map:
            if name not in parsed_map:
                parsed_map[name] = builtin_override_map[name]
                ordered_names.append(name)
        overrides = tuple(parsed_map[name] for name in ordered_names if name in parsed_map)
    return AgentRoutePolicy(
        description=str(merged.get("description") or "").strip()
        or _BUILTIN_ROUTE_POLICY.description,
        llm_enabled=bool(merged.get("llm_enabled", True)),
        llm_threshold=max(
            0,
            int(merged.get("llm_threshold") or _BUILTIN_ROUTE_POLICY.llm_threshold),
        ),
        overrides=overrides,
        source="skills.md:router_policy",
    )


def _skill_map() -> dict[str, AgentSkillDefinition]:
    return {item.name: item for item in list_agent_skills()}


def _normalize_text(value: str | None) -> str:
    return " ".join(str(value or "").strip().split()).lower()


def _tokenize_text(value: str | None) -> list[str]:
    normalized = _normalize_text(value)
    if not normalized:
        return []
    return [token for token in _WORD_RE.findall(normalized) if token]


def _token_counter(value: str | None) -> Counter[str]:
    return Counter(_tokenize_text(value))


def _country_hints_in_query(query: str) -> list[CountryCode]:
    normalized = _normalize_text(query)
    tokens = set(_tokenize_text(query))
    countries: list[CountryCode] = []
    for country, aliases in _COUNTRY_HINTS.items():
        if any(
            (alias.lower() in tokens) if alias.isascii() else (alias.lower() in normalized)
            for alias in aliases
        ):
            countries.append(country)
    return countries


def _llm_skill_select(query: str) -> AgentSkillSelection | None:
    skills = list_agent_skills()
    payload = {
        "query": query,
        "skills": [
            {
                "name": item.name,
                "description": item.description,
                "keywords": list(item.keywords),
                "negative_keywords": list(item.negative_keywords),
            }
            for item in skills
        ],
    }
    try:
        response = LLMClient()._chat_json(  # noqa: SLF001
            prompt_name="agent_skill_select",
            system_prompt=(
                "You are a router for a gambling-policy agent. "
                "Return only JSON with keys skill_name and reasoning. "
                "skill_name must be one of the provided skills."
            ),
            payload=payload,
        )
    except Exception:
        return None
    skill_name = str(response.get("skill_name") or "").strip()
    skill = _skill_map().get(skill_name)
    if skill is None:
        return None
    reasoning = str(response.get("reasoning") or "").strip() or "llm_selected"
    return AgentSkillSelection(
        skill=skill,
        score=skill.priority,
        used_llm=True,
        reasoning=reasoning,
    )


def _rule_score_skill(query: str) -> list[AgentSkillSelection]:
    normalized = _normalize_text(query)
    news_intent_markers = (
        "最新",
        "最近",
        "近期",
        "动态",
        "新闻",
        "消息",
        "news",
        "latest",
        "recent",
        "update",
    )
    has_explicit_news_intent = any(marker in normalized for marker in news_intent_markers)
    skills = list_agent_skills()
    results: list[AgentSkillSelection] = []
    for skill in skills:
        score = skill.priority
        matched_keywords: list[str] = []
        negative_hits: list[str] = []

        for pattern in skill.trigger_patterns:
            if pattern.lower() in normalized:
                score += 5
                matched_keywords.append(pattern)
        for keyword in skill.keywords:
            if keyword.lower() in normalized:
                score += 3
                if keyword not in matched_keywords:
                    matched_keywords.append(keyword)
        for keyword in skill.negative_keywords:
            if keyword.lower() in normalized:
                score -= 4
                negative_hits.append(keyword)

        if skill.name == "latest_news":
            if has_explicit_news_intent:
                score += 4
            else:
                score -= 8
        if skill.name == "knowledge_ops" and any(
            marker in normalized for marker in ("总结", "洞察", "历史", "长期", "playbook")
        ):
            score += 4
        if skill.name == "review_ops" and any(
            marker in normalized for marker in ("复核", "审批", "审核", "review")
        ):
            score += 4

        results.append(
            AgentSkillSelection(
                skill=skill,
                score=score,
                matched_keywords=matched_keywords,
                negative_hits=negative_hits,
            )
        )
    results.sort(key=lambda item: (item.score, item.skill.priority), reverse=True)
    return results


def _match_route_override(normalized_query: str, override: AgentRouterOverride) -> bool:
    if override.match_any and not any(
        token.lower() in normalized_query for token in override.match_any
    ):
        return False
    if override.match_all and not all(
        token.lower() in normalized_query for token in override.match_all
    ):
        return False
    if override.exclude_any and any(
        token.lower() in normalized_query for token in override.exclude_any
    ):
        return False
    return True


def _select_route_override(query: str, policy: AgentRoutePolicy) -> AgentRouterOverride | None:
    normalized_query = _normalize_text(query)
    matches = [
        item
        for item in policy.overrides
        if _skill_map().get(item.select_skill) is not None
        and _match_route_override(normalized_query, item)
    ]
    if not matches:
        return None
    matches.sort(key=lambda item: item.priority, reverse=True)
    return matches[0]


def _select_skill(query: str) -> tuple[AgentSkillDefinition, str]:
    route_policy = load_agent_route_policy()
    override = _select_route_override(query, route_policy)
    if override is not None:
        skill = _skill_map()[override.select_skill]
        reason = override.reason or f"override={override.name}"
        return (
            skill,
            "; ".join(
                [
                    f"skill={skill.name}",
                    "selector=route_policy",
                    f"override={override.name}",
                    f"policy={route_policy.source}",
                    f"reason={reason}",
                ]
            ),
        )

    scored = _rule_score_skill(query)
    best = scored[0]
    if route_policy.llm_enabled and best.score < route_policy.llm_threshold:
        llm_result = _llm_skill_select(query)
        if llm_result is not None:
            return (
                llm_result.skill,
                (
                    f"{llm_result.reason_text()}; policy={route_policy.source}; "
                    f"llm_threshold={route_policy.llm_threshold}"
                ),
            )
    return (
        best.skill,
        (
            f"{best.reason_text()}; policy={route_policy.source}; "
            f"llm_enabled={str(route_policy.llm_enabled).lower()}; "
            f"llm_threshold={route_policy.llm_threshold}"
        ),
    )


def _memory_scope(country: CountryCode | None, topic: str) -> str:
    prefix = country.value if country is not None else "GLOBAL"
    return f"{prefix}:{topic}"


def list_agent_memories(
    session: Session,
    *,
    memory_kind: str | None = None,
    country: CountryCode | None = None,
    skill_name: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[AgentMemory]:
    stmt = sa.select(AgentMemory)
    if memory_kind is not None:
        stmt = stmt.where(AgentMemory.memory_kind == memory_kind)
    if country is not None:
        stmt = stmt.where(AgentMemory.country == country)
    if skill_name is not None:
        stmt = stmt.where(AgentMemory.skill_name == skill_name)
    stmt = stmt.order_by(AgentMemory.updated_at.desc(), AgentMemory.created_at.desc())
    stmt = stmt.limit(max(1, limit)).offset(max(0, offset))
    return list(session.scalars(stmt).all())


def count_agent_memories(
    session: Session,
    *,
    memory_kind: str | None = None,
    country: CountryCode | None = None,
    skill_name: str | None = None,
) -> int:
    stmt = sa.select(AgentMemory)
    if memory_kind is not None:
        stmt = stmt.where(AgentMemory.memory_kind == memory_kind)
    if country is not None:
        stmt = stmt.where(AgentMemory.country == country)
    if skill_name is not None:
        stmt = stmt.where(AgentMemory.skill_name == skill_name)
    stmt = stmt.with_only_columns(sa.func.count(AgentMemory.id)).order_by(None)
    return int(session.scalar(stmt) or 0)


def _memory_recency_score(memory: AgentMemory) -> float:
    reference = memory.last_used_at or memory.updated_at or memory.created_at
    if reference is None:
        return 0.0
    delta_days = max(0.0, (datetime.now(UTC) - reference).total_seconds() / 86400)
    return max(0.0, 1.0 - min(delta_days, 90.0) / 90.0)


def _memory_embedding(memory: AgentMemory) -> list[float]:
    details = dict(memory.details or {})
    raw_vector = details.get("embedding")
    if not isinstance(raw_vector, list):
        return []
    vector: list[float] = []
    for item in raw_vector:
        try:
            vector.append(float(item))
        except (TypeError, ValueError):
            return []
    return vector


def _memory_embedding_payload(memory: AgentMemory) -> dict[str, Any]:
    details = dict(memory.details or {})
    return {
        "memory_kind": memory.memory_kind,
        "scope_key": memory.scope_key,
        "skill_name": memory.skill_name,
        "country": memory.country.value if getattr(memory.country, "value", None) else None,
        "topic": memory.topic,
        "summary": memory.summary,
        "source_event_ids": list(memory.source_event_ids or []),
        "playbook_asset_version": details.get("playbook_asset_version"),
        "update_count": details.get("update_count"),
        "embedding_ready": bool(details.get("embedding")),
        "updated_at": (
            memory.updated_at.isoformat() if getattr(memory.updated_at, "isoformat", None) else None
        ),
    }


def _memory_embedding_score(query: str, memory: AgentMemory) -> float:
    vector = _memory_embedding(memory)
    if not vector:
        return 0.0
    query_vector = embed_text(query, dimensions=len(vector))
    if not any(abs(value) > 0 for value in query_vector):
        return 0.0
    similarity = cosine_similarity(query_vector, vector)
    return max(0.0, similarity) * 8.0


def _memory_relevance_score(
    *,
    query: str,
    memory: AgentMemory,
    skill_name: str,
    countries: list[CountryCode],
) -> float:
    query_tokens = _token_counter(query)
    topic_tokens = _token_counter(memory.topic)
    summary_tokens = _token_counter(memory.summary)
    details_tokens = _token_counter(" ".join(str(v) for v in dict(memory.details or {}).values()))

    overlap_topic = sum((query_tokens & topic_tokens).values())
    overlap_summary = sum((query_tokens & summary_tokens).values())
    overlap_details = sum((query_tokens & details_tokens).values())

    country_bonus = 0.0
    if countries:
        if memory.country in countries:
            country_bonus = 4.0
        elif memory.country is None:
            country_bonus = 1.0
    elif memory.country is None:
        country_bonus = 0.5

    skill_bonus = 3.0 if memory.skill_name == skill_name else 0.5
    playbook_bonus = 1.5 if memory.memory_kind == "market_playbook" else 0.0
    event_bonus = min(2.0, len(list(memory.source_event_ids or [])) * 0.25)
    recency_bonus = _memory_recency_score(memory) * 3.0
    embedding_bonus = _memory_embedding_score(query, memory)
    return (
        overlap_topic * 2.5
        + overlap_summary * 1.8
        + overlap_details * 0.6
        + country_bonus
        + skill_bonus
        + playbook_bonus
        + event_bonus
        + recency_bonus
        + embedding_bonus
    )


def get_relevant_agent_memories(
    session: Session,
    *,
    query: str,
    skill_name: str,
    countries: list[CountryCode],
    limit: int = 4,
) -> list[AgentMemory]:
    if not hasattr(session, "scalars"):
        return []
    query_vector = embed_text(query)
    qdrant_hits: list[AgentMemory] = []
    try:
        qdrant_rows = PolicyQdrantClient().search_agent_memories(
            query_vector,
            filters={
                "countries": [country.value for country in countries],
                "skill_name": skill_name,
                "limit": max(1, limit),
            },
        )
        candidate_ids = [
            UUID(str(item.get("id")))
            for item in qdrant_rows
            if isinstance(item, dict) and item.get("id") is not None
        ]
        if candidate_ids:
            stmt = sa.select(AgentMemory).where(AgentMemory.id.in_(candidate_ids))
            rows = list(session.scalars(stmt).all())
            row_map = {str(item.id): item for item in rows}
            qdrant_hits = [
                row_map[str(item_id)] for item_id in candidate_ids if str(item_id) in row_map
            ]
    except Exception:
        qdrant_hits = []
    try:
        rows = qdrant_hits or list(session.scalars(sa.select(AgentMemory)).all())
    except DBAPIError as exc:
        if _AGENT_MEMORY_TABLE_NAME not in str(exc):
            raise
        session.rollback()
        logger.warning("agent.memory_table_missing.read_skip")
        return []
    if countries:
        rows = [
            item
            for item in rows
            if getattr(item, "country", None) in countries or getattr(item, "country", None) is None
        ]
    rows.sort(
        key=lambda item: _memory_relevance_score(
            query=query,
            memory=item,
            skill_name=skill_name,
            countries=countries,
        ),
        reverse=True,
    )
    return rows[: max(1, limit)]


def upsert_agent_memory(
    session: Session,
    *,
    memory_kind: str,
    skill_name: str,
    country: CountryCode | None,
    topic: str,
    summary: str,
    details: dict[str, Any] | None = None,
    source_event_ids: list[str] | None = None,
) -> AgentMemory:
    scope_key = _memory_scope(country, topic)
    stmt = sa.select(AgentMemory).where(
        AgentMemory.memory_kind == memory_kind,
        AgentMemory.scope_key == scope_key,
    )
    try:
        existing = session.scalars(stmt).first()
    except DBAPIError as exc:
        if _AGENT_MEMORY_TABLE_NAME not in str(exc):
            raise
        session.rollback()
        logger.warning("agent.memory_table_missing.write_skip")
        now = datetime.now(UTC)
        normalized_summary = " ".join(str(summary or "").split()).strip()
        return AgentMemory(
            memory_kind=memory_kind,
            scope_key=scope_key,
            skill_name=skill_name,
            country=country,
            topic=topic,
            summary=normalized_summary,
            details=dict(details or {}),
            source_event_ids=list(source_event_ids or []),
            last_used_at=now,
            created_at=now,
            updated_at=now,
        )
    now = datetime.now(UTC)
    normalized_summary = " ".join(str(summary or "").split()).strip()
    details_payload = dict(details or {})
    details_payload["embedding"] = embed_text(f"{topic}\n{normalized_summary}")
    details_payload["memory_summary_updated_at"] = now.isoformat()
    if existing is None:
        existing = AgentMemory(
            memory_kind=memory_kind,
            scope_key=scope_key,
            skill_name=skill_name,
            country=country,
            topic=topic,
            summary=normalized_summary,
            details=details_payload,
            source_event_ids=list(source_event_ids or []),
            last_used_at=now,
        )
        session.add(existing)
    else:
        existing.skill_name = skill_name
        existing.country = country
        existing.topic = topic
        existing.summary = normalized_summary
        existing.details = details_payload
        existing.source_event_ids = list(source_event_ids or [])
        existing.last_used_at = now
    session.flush()
    try:
        PolicyQdrantClient().upsert_agent_memory_vector(
            str(existing.id),
            details_payload["embedding"],
            _memory_embedding_payload(existing),
        )
    except Exception:
        logger.warning("agent.memory_vector_upsert_failed", memory_id=str(existing.id))
    return existing


def _topic_from_query(query: str, skill_name: str) -> str:
    normalized = " ".join(query.split())
    if len(normalized) <= 48:
        return normalized
    return f"{skill_name}:{normalized[:48].rstrip()}…"


def _memory_prompt(memories: list[AgentMemory]) -> str:
    if not memories:
        return ""
    lines = ["历史记忆上下文："]
    for item in memories:
        country = item.country.value if getattr(item.country, "value", None) else "GLOBAL"
        lines.append(f"- [{country}] {item.topic}: {item.summary}")
    return "\n".join(lines)


def _playbook_safe_citations(
    *,
    query: str,
    qa_result: QAAnswerResult,
    countries: list[CountryCode],
    limit: int = 5,
) -> list[Any]:
    return list(
        filter_displayable_latest_news_items(
            list(qa_result.citations),
            query=query,
            requested_countries=countries,
        )[: max(1, limit)]
    )


def _build_playbook_asset(
    *,
    query: str,
    qa_result: QAAnswerResult,
    countries: list[CountryCode],
    existing_playbooks: list[AgentMemory],
    summary: str,
    strategy: str,
) -> dict[str, Any]:
    safe_citations = _playbook_safe_citations(query=query, qa_result=qa_result, countries=countries)
    previous = existing_playbooks[0] if existing_playbooks else None
    previous_details = dict(getattr(previous, "details", {}) or {})
    historical_signals = list(previous_details.get("historical_signals") or [])
    new_signals = []
    for item in safe_citations:
        article_citations = list(getattr(item, "article_citations", []) or [])
        primary_article = article_citations[0] if article_citations else None
        published_at = getattr(primary_article, "published_at", None)
        published_at_iso = published_at.isoformat() if published_at is not None else None
        new_signals.append(
            {
                "title": getattr(primary_article, "title", None),
                "url": getattr(primary_article, "url", None),
                "published_at": published_at_iso,
                "summary_zh": item.summary_zh,
                "summary_en": item.summary_en,
                "policy_type": getattr(item.policy_type, "value", None),
                "impact_rating": getattr(item.impact_rating, "value", None),
                "issuing_body": item.issuing_body,
                "source_name": getattr(primary_article, "source_name", None),
            }
        )
    dedup_signals: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for item in [*historical_signals, *new_signals]:
        if not isinstance(item, dict):
            continue
        key = "|".join(
            [
                str(item.get("title") or "").strip(),
                str(item.get("summary_zh") or "").strip(),
                str(item.get("policy_type") or "").strip(),
                str(item.get("issuing_body") or "").strip(),
            ]
        )
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        dedup_signals.append(item)
    market_patterns = list(previous_details.get("market_patterns") or [])
    if not market_patterns:
        policy_types = []
        for item in safe_citations:
            policy_type = getattr(item.policy_type, "value", None)
            if policy_type and policy_type not in policy_types:
                policy_types.append(policy_type)
        market_patterns = policy_types[:5]
    return {
        "playbook_asset_version": 2,
        "playbook_graph": {
            "country_nodes": [
                {
                    "country": country.value,
                    "node_type": "market",
                    "last_query": query,
                }
                for country in countries
            ],
            "signal_nodes": [
                {
                    "key": str(item.get("summary_zh") or "").strip(),
                    "policy_type": item.get("policy_type"),
                    "impact_rating": item.get("impact_rating"),
                }
                for item in dedup_signals[:10]
                if isinstance(item, dict) and str(item.get("summary_zh") or "").strip()
            ],
        },
        "latest_query": query,
        "latest_summary": summary,
        "brief_strategy": strategy,
        "countries": [country.value for country in countries],
        "historical_signals": dedup_signals[:10],
        "market_patterns": market_patterns[:5],
        "update_count": int(previous_details.get("update_count") or 0) + 1,
        "last_refreshed_at": datetime.now(UTC).isoformat(),
    }


def _build_historical_signal_context(
    memories: list[AgentMemory],
    countries: list[CountryCode],
) -> list[dict[str, Any]]:
    existing_playbooks = _existing_playbook_memories(memories, countries)
    if not existing_playbooks:
        return []

    playbook = existing_playbooks[0]
    details = dict(getattr(playbook, "details", {}) or {})
    raw_signals = list(details.get("historical_signals") or [])
    signals: list[dict[str, Any]] = []
    for raw in raw_signals[:10]:
        if not isinstance(raw, dict):
            continue
        signals.append(
            {
                "title": str(raw.get("title") or "").strip() or None,
                "summary_zh": str(raw.get("summary_zh") or "").strip() or None,
                "summary_en": str(raw.get("summary_en") or "").strip() or None,
                "policy_type": str(raw.get("policy_type") or "").strip() or None,
                "impact_rating": str(raw.get("impact_rating") or "").strip() or None,
                "issuing_body": str(raw.get("issuing_body") or "").strip() or None,
                "source_name": str(raw.get("source_name") or "").strip() or None,
                "published_at": str(raw.get("published_at") or "").strip() or None,
                "url": str(raw.get("url") or "").strip() or None,
            }
        )
    return signals


def _build_playbook_fallback(
    *,
    query: str,
    qa_result: QAAnswerResult,
    countries: list[CountryCode],
) -> str:
    country_text = "、".join(country.value for country in countries) if countries else "GLOBAL"
    safe_citations = _playbook_safe_citations(query=query, qa_result=qa_result, countries=countries)
    policy_types = []
    high_impact = 0
    for item in safe_citations[:4]:
        policy_type = getattr(item.policy_type, "value", None) or str(
            getattr(item, "policy_type", "") or ""
        )
        if policy_type and policy_type not in policy_types:
            policy_types.append(policy_type)
        impact = getattr(item.impact_rating, "value", None) or str(
            getattr(item, "impact_rating", "") or ""
        )
        if impact in {"high", "critical"}:
            high_impact += 1
    focus = "、".join(policy_types[:3]) if policy_types else "监管变动"
    if high_impact:
        direct_impact = (
            f"{country_text}近期更值得关注的是{focus}相关变化，"
            "短期可能直接影响牌照、产品上线、投放安排或本地经营节奏。"
        )
        suffix = "建议优先核对正式公告、生效时间和执行口径，再决定是否调整本地业务动作。"
    else:
        direct_impact = (
            f"{country_text}近期已出现{focus}相关动态，但当前更像监管信号或执行趋严方向。"
        )
        suffix = "建议继续跟踪是否形成正式规则、处罚案例或强制申报要求。"
    text = f"{direct_impact}{suffix}"
    return text.replace("。。", "。")[:220]


def _build_market_playbook_summary(
    *,
    query: str,
    qa_result: QAAnswerResult,
    countries: list[CountryCode],
    memories: list[AgentMemory],
) -> tuple[str, dict[str, Any]]:
    historical_signals = _build_historical_signal_context(memories, countries)
    safe_citations = _playbook_safe_citations(query=query, qa_result=qa_result, countries=countries)
    payload = {
        "question": query,
        "countries": [country.value for country in countries],
        "recent_answer": qa_result.answer,
        "recent_events": [
            {
                "title": (
                    getattr(item.article_citations[0], "title", None)
                    if getattr(item, "article_citations", None)
                    else None
                ),
                "url": (
                    getattr(item.article_citations[0], "url", None)
                    if getattr(item, "article_citations", None)
                    else None
                ),
                "summary_zh": item.summary_zh,
                "summary_en": item.summary_en,
                "policy_type": getattr(item.policy_type, "value", None),
                "impact_rating": getattr(item.impact_rating, "value", None),
                "issuing_body": item.issuing_body,
            }
            for item in safe_citations
        ],
        "historical_signals": historical_signals,
        "historical_memories": [
            {
                "memory_kind": item.memory_kind,
                "topic": item.topic,
                "summary": item.summary,
            }
            for item in memories[:5]
            if getattr(item, "memory_kind", None) != "market_playbook"
        ],
    }
    try:
        response = LLMClient().business_brief_zh(payload)
        brief = " ".join(str(response.get("brief_zh") or "").split()).strip().strip('"“”')
        if brief:
            if not brief.endswith(("。", "！", "？")):
                brief += "。"
            return brief[:220], {
                "strategy": "llm_business_brief",
                "historical_signal_count": len(historical_signals),
            }
    except Exception:
        pass
    return _build_playbook_fallback(query=query, qa_result=qa_result, countries=countries), {
        "strategy": "heuristic_business_brief",
        "historical_signal_count": len(historical_signals),
    }


def _existing_playbook_memories(
    memories: list[AgentMemory],
    countries: list[CountryCode],
) -> list[AgentMemory]:
    if not countries:
        return []
    primary_country = countries[0]
    return [
        item
        for item in memories
        if getattr(item, "memory_kind", None) == "market_playbook"
        and getattr(item, "country", None) == primary_country
    ]


def _playbook_graph_summary(playbook_memory: AgentMemory | None) -> dict[str, Any]:
    if playbook_memory is None:
        return {"country_nodes": [], "signal_nodes": []}
    details = dict(playbook_memory.details or {})
    graph = details.get("playbook_graph")
    if isinstance(graph, dict):
        return {
            "country_nodes": list(graph.get("country_nodes") or []),
            "signal_nodes": list(graph.get("signal_nodes") or []),
        }
    return {"country_nodes": [], "signal_nodes": []}


def _build_agent_card(
    *,
    question: str,
    result: QAAnswerResult,
    requested_countries: list[CountryCode],
    playbook_summary: str | None,
    card_mode: str = "lark_answer_card",
) -> dict[str, Any] | None:
    try:
        from policy_insight.services.lark_qa_service import build_answer_card, build_assistant_card
    except Exception:
        return None

    if card_mode == "lark_assistant_card":
        return build_assistant_card(question=question, result=result)

    card = build_answer_card(
        question=question,
        result=result,
        requested_countries=requested_countries,
    )
    if playbook_summary and isinstance(card, dict):
        elements = list(card.get("elements") or [])
        if elements:
            last = elements[-1]
            if isinstance(last, dict) and last.get("tag") == "markdown":
                last["content"] = f"**业务总结与洞察：**\n{playbook_summary}"
                elements[-1] = last
                card["elements"] = elements
    return card


def plan_agent_query(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode] | None = None,
    channel: str = "api",
    retrieval_limit_override: int | None = None,
    details_context: dict[str, object] | None = None,
) -> tuple[AgentPlan, list[AgentMemory]]:
    normalized_query = " ".join(query.split())
    effective_countries = list(countries or [])
    if not effective_countries:
        effective_countries = _country_hints_in_query(normalized_query)

    route_policy = load_agent_route_policy()
    metadata: dict[str, Any] = {"channel": channel, **dict(details_context or {})}
    control = _question_control_plane(query=normalized_query, metadata=metadata)
    skill_name = str(control["selected_skill"])
    skill = _skill_map().get(skill_name)
    if skill is None:
        skill = _skill_map()["abstain"]
        skill_name = skill.name
    reasoning = f"runtime_domain={control['resolved_domain']}"

    memory_limit = skill.memory_limit
    if control["resolved_domain"] in {
        RUNTIME_DOMAIN_INVENTORY,
        RUNTIME_DOMAIN_OPS_STATUS,
        RUNTIME_DOMAIN_TECH_BOUNDARY,
        RUNTIME_DOMAIN_REVIEW_OPS,
        RUNTIME_DOMAIN_SENSITIVE_REFUSAL,
    }:
        memories = []
        memory_limit = 0
    else:
        memories = get_relevant_agent_memories(
            session,
            query=normalized_query,
            skill_name=skill.name,
            countries=effective_countries,
            limit=memory_limit,
        )
    memory_prompt = _memory_prompt(memories)
    resolved_query = normalized_query

    retrieval_limit = skill.retrieval_limit
    if retrieval_limit_override is not None:
        retrieval_limit = max(1, int(retrieval_limit_override))

    plan = AgentPlan(
        query=normalized_query,
        countries=effective_countries,
        selected_skill=skill_name,
        reasoning=reasoning,
        retrieval_limit=retrieval_limit,
        memory_limit=memory_limit,
        topic=_topic_from_query(normalized_query, skill_name),
        resolved_query=resolved_query,
        memory_prompt=memory_prompt,
        memory_ids=[str(item.id) for item in memories if getattr(item, "id", None) is not None],
        memory_strategy="score_ranked_with_recency",
        card_mode=skill.card_mode if channel.startswith("lark") else "none",
        metadata={
            **control,
            **dict(details_context or {}),
            "channel": channel,
            "country_count": len(effective_countries),
            "skill_source": skill.source,
            "executor": skill.executor,
            "playbook_enabled": skill.playbook_enabled,
            "route_policy_source": route_policy.source,
            "route_llm_enabled": route_policy.llm_enabled,
            "route_llm_threshold": route_policy.llm_threshold,
            "skill_candidates": [
                {
                    "skill_name": selection.skill.name,
                    "score": selection.score,
                    "matched_keywords": selection.matched_keywords[:5],
                }
                for selection in _rule_score_skill(normalized_query)[:3]
            ],
        },
    )
    return plan, memories


def _execute_skill_pipeline(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    details_context = {
        "agent_trace": {
            "selected_skill": plan.selected_skill,
            "reasoning": plan.reasoning,
            "channel": plan.metadata.get("channel"),
            "retrieval_limit": plan.retrieval_limit,
            "memory_limit": plan.memory_limit,
            "memory_strategy": plan.memory_strategy,
            "card_mode": plan.card_mode,
            "memory_context": plan.memory_prompt,
        }
    }
    if isinstance(plan.metadata.get("lark_context"), dict):
        details_context["lark_context"] = dict(plan.metadata["lark_context"])
    if isinstance(plan.metadata.get("locked_event_ids"), list):
        details_context["locked_event_ids"] = list(plan.metadata["locked_event_ids"])
    return answer_policy_question(
        session,
        query=plan.resolved_query,
        log_query=plan.query,
        countries=plan.countries,
        limit=plan.retrieval_limit,
        details_context=details_context,
    )


def _execute_news_briefing(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    return _execute_skill_pipeline(session, plan=plan)


def _is_sensitive_boundary_query(query: str) -> bool:
    normalized = _normalize_text(query)
    return any(term in normalized for term in _SENSITIVE_BOUNDARY_TERMS)


def _is_capability_coverage_query(query: str) -> bool:
    normalized = _normalize_text(query)
    if not any(term in normalized for term in _CAPABILITY_SELF_REFERENCE_TERMS):
        return False
    if not any(term in normalized for term in _CAPABILITY_COVERAGE_SCOPE_TERMS):
        return False
    return any(
        term in normalized
        for term in (*_CAPABILITY_COVERAGE_ACTION_TERMS, *_CAPABILITY_COVERAGE_DOMAIN_TERMS)
    )


def _is_inventory_query(query: str) -> bool:
    normalized = _normalize_text(query)
    return any(term in normalized for term in _INVENTORY_QUESTION_TERMS)


def _is_bitable_workspace_query(query: str) -> bool:
    normalized = _normalize_text(query)
    if not any(term in normalized for term in _BITABLE_WORKSPACE_QUESTION_TERMS):
        return False
    return any(term in normalized for term in ("地址", "链接", "link", "url", "入口", "发我"))


def _is_ops_status_query(query: str) -> bool:
    normalized = _normalize_text(query)
    return any(term in normalized for term in _OPS_STATUS_QUESTION_TERMS)


def _is_approval_disabled_query(query: str) -> bool:
    normalized = _normalize_text(query)
    if not any(term in normalized for term in _APPROVAL_DISABLED_QUESTION_TERMS):
        return False
    if any(term in normalized for term in _APPROVAL_DISABLED_EXCLUDE_TERMS):
        return False
    approval_scope_terms = (
        "审批状态",
        "审批流",
        "approval status",
        "approval flow",
        "审批功能",
        "启用审批",
        "审批启用",
        "approval enabled",
    )
    if any(term in normalized for term in approval_scope_terms):
        return True
    return any(term in normalized for term in _APPROVAL_DISABLED_STATUS_TERMS)


def _is_review_concept_query(query: str) -> bool:
    normalized = _normalize_text(query)
    concept_terms = ("复核是什么", "什么是复核", "复核是啥", "复核什么意思", "review是什么")
    return any(term in normalized for term in concept_terms)


def _is_followup_query(query: str) -> bool:
    normalized = _normalize_text(query)
    return any(term in normalized for term in _FOLLOWUP_TERMS)


def _is_event_provenance_query(query: str) -> bool:
    normalized = _normalize_text(query)
    return any(term in normalized for term in _EVENT_PROVENANCE_TERMS)


def _skill_has_intent_hit(query: str, skill: AgentSkillDefinition) -> bool:
    normalized = _normalize_text(query)
    return any(pattern.lower() in normalized for pattern in skill.trigger_patterns) or any(
        keyword.lower() in normalized for keyword in skill.keywords
    )


def _resolve_conversation_state(
    metadata: dict[str, Any],
    query: str,
) -> dict[str, Any]:
    context = dict(metadata.get("conversation_context") or {})
    if context:
        has_reply_binding = bool(context.get("has_reply_binding", False))
        followup_style = str(context.get("followup_style") or "").strip() or (
            "reply_bound" if has_reply_binding else "deictic"
        )
        return {
            "is_followup": bool(context.get("is_followup", False)),
            "last_domain": context.get("last_domain"),
            "focus_type": context.get("focus_type"),
            "focus_id": context.get("focus_id"),
            "country": context.get("country"),
            "time_scope": context.get("time_scope"),
            "ambiguity_score": float(context.get("ambiguity_score", 0.0) or 0.0),
            "has_reply_binding": has_reply_binding,
            "followup_style": followup_style,
        }

    locked_event_ids = list(metadata.get("locked_event_ids") or [])
    if locked_event_ids and _is_followup_query(query):
        return {
            "is_followup": True,
            "last_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "focus_type": "event",
            "focus_id": str(locked_event_ids[0]),
            "country": None,
            "time_scope": None,
            "ambiguity_score": 0.0,
            "has_reply_binding": True,
            "followup_style": "reply_bound",
        }
    return {
        "is_followup": False,
        "last_domain": None,
        "focus_type": None,
        "focus_id": None,
        "country": None,
        "time_scope": None,
        "ambiguity_score": 0.0,
        "has_reply_binding": False,
        "followup_style": "none",
    }


def _should_abstain_for_ambiguous_followup(query: str, conversation: dict[str, Any]) -> bool:
    ambiguity_score = float(conversation.get("ambiguity_score", 0.0) or 0.0)
    if ambiguity_score < 0.8 or not conversation.get("is_followup"):
        return False
    focus_id = str(conversation.get("focus_id") or "").strip()
    if conversation.get("focus_type") == "event" and focus_id:
        return False
    if _is_event_provenance_query(query) or _is_followup_query(query):
        return True
    return str(conversation.get("followup_style") or "") == "deictic"


def _question_control_plane(
    *,
    query: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    conversation = _resolve_conversation_state(metadata, query)
    ambiguity_score = float(conversation.get("ambiguity_score", 0.0) or 0.0)
    selected_skill, selected_reasoning = _select_skill(query)
    selection_confident = "selector=route_policy" in selected_reasoning or _skill_has_intent_hit(
        query, selected_skill
    )

    if _is_sensitive_boundary_query(query):
        return {
            "resolved_domain": RUNTIME_DOMAIN_SENSITIVE_REFUSAL,
            "selected_skill": "sensitive_refusal",
            "decision": "refused",
            "focus_type": "secret",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "none",
        }

    if _should_abstain_for_ambiguous_followup(query, conversation):
        return {
            "resolved_domain": RUNTIME_DOMAIN_ABSTAIN,
            "selected_skill": "abstain",
            "decision": "abstained",
            "focus_type": conversation.get("focus_type"),
            "focus_id": conversation.get("focus_id"),
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "none",
        }

    if _is_capability_coverage_query(query):
        return {
            "resolved_domain": RUNTIME_DOMAIN_TECH_BOUNDARY,
            "selected_skill": "capability_intro",
            "decision": "answered",
            "focus_type": "capability",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "capability_registry",
        }

    if _is_bitable_workspace_query(query):
        return {
            "resolved_domain": RUNTIME_DOMAIN_TECH_BOUNDARY,
            "selected_skill": "capability_intro",
            "decision": "answered",
            "focus_type": "bitable_workspace",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "bitable_workspace",
        }

    if (
        conversation.get("is_followup")
        and conversation.get("last_domain") == RUNTIME_DOMAIN_POLICY_EVENT
        and conversation.get("focus_type") == "event"
        and _is_event_provenance_query(query)
    ):
        return {
            "resolved_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "selected_skill": "policy_qa",
            "decision": "answered",
            "focus_type": "event",
            "focus_id": conversation.get("focus_id"),
            "ambiguity_score": ambiguity_score,
            "followup_used": True,
            "data_surface": "event_citations",
        }

    if (
        conversation.get("is_followup")
        and conversation.get("last_domain") == RUNTIME_DOMAIN_POLICY_EVENT
        and conversation.get("focus_type") == "event"
        and str(conversation.get("focus_id") or "").strip()
        and _is_followup_query(query)
    ):
        return {
            "resolved_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "selected_skill": "policy_qa",
            "decision": "answered",
            "focus_type": "event",
            "focus_id": conversation.get("focus_id"),
            "ambiguity_score": ambiguity_score,
            "followup_used": True,
            "data_surface": "event_citations",
        }

    if _is_inventory_query(query):
        return {
            "resolved_domain": RUNTIME_DOMAIN_INVENTORY,
            "selected_skill": "inventory_qa",
            "decision": "answered",
            "focus_type": "inventory",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "source_inventory",
        }

    if _is_ops_status_query(query):
        return {
            "resolved_domain": RUNTIME_DOMAIN_OPS_STATUS,
            "selected_skill": "ops_status_qa",
            "decision": "answered",
            "focus_type": "runtime",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "source_dashboard",
        }

    if selected_skill.name == "capability_intro" and selection_confident:
        return {
            "resolved_domain": RUNTIME_DOMAIN_TECH_BOUNDARY,
            "selected_skill": "capability_intro",
            "decision": "answered",
            "focus_type": "capability",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "capability_registry",
        }

    if selected_skill.name == "review_ops" and selection_confident:
        return {
            "resolved_domain": RUNTIME_DOMAIN_REVIEW_OPS,
            "selected_skill": "review_ops",
            "decision": "answered",
            "focus_type": "review_queue",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "review_workbench",
        }

    if selected_skill.name == "knowledge_ops" and selection_confident:
        return {
            "resolved_domain": RUNTIME_DOMAIN_KNOWLEDGE_OPS,
            "selected_skill": "knowledge_ops",
            "decision": "answered",
            "focus_type": "knowledge",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": bool(conversation.get("is_followup")),
            "data_surface": "knowledge_conflict_workbench",
        }

    if (
        conversation.get("is_followup")
        and conversation.get("last_domain") == RUNTIME_DOMAIN_POLICY_EVENT
    ):
        followup_skill = "policy_qa" if selected_skill.name == "policy_qa" else "latest_news"
        return {
            "resolved_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "selected_skill": followup_skill,
            "decision": "answered",
            "focus_type": (
                "event" if followup_skill == "policy_qa" else "briefing"
            ),
            "focus_id": conversation.get("focus_id"),
            "ambiguity_score": ambiguity_score,
            "followup_used": True,
            "data_surface": "event_citations"
            if conversation.get("focus_type") == "event"
            else "daily_briefing",
        }

    if selected_skill.name == "latest_news" and selection_confident:
        return {
            "resolved_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "selected_skill": "latest_news",
            "decision": "answered",
            "focus_type": "briefing",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": False,
            "data_surface": "daily_briefing",
        }

    if selected_skill.name == "policy_qa" and selection_confident:
        return {
            "resolved_domain": RUNTIME_DOMAIN_POLICY_EVENT,
            "selected_skill": "policy_qa",
            "decision": "answered",
            "focus_type": "event",
            "focus_id": None,
            "ambiguity_score": ambiguity_score,
            "followup_used": False,
            "data_surface": "event_citations",
        }

    return {
        "resolved_domain": RUNTIME_DOMAIN_ABSTAIN,
        "selected_skill": "abstain",
        "decision": "abstained",
        "focus_type": None,
        "focus_id": None,
        "ambiguity_score": ambiguity_score,
        "followup_used": bool(conversation.get("is_followup")),
        "data_surface": "none",
    }


def _execute_policy_qa(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    if _is_sensitive_boundary_query(plan.query):
        return QAAnswerResult(
            query=plan.query,
            answer=_SENSITIVE_BOUNDARY_STANDARD_REPLY,
            provider="heuristic",
            used_llm=False,
            retrieval_mode="safety_boundary",
            used_fallback=False,
            used_retrieval_fallback=False,
            used_answer_fallback=False,
            citation_count=0,
            citations=[],
            time_scope=None,
        )
    return _execute_skill_pipeline(session, plan=plan)


def _execute_review_ops(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    channel = str(plan.metadata.get("channel") or "").strip().lower()
    public_channel = channel.startswith("lark") or channel == "api"

    if public_channel and _is_review_concept_query(plan.query):
        return QAAnswerResult(
            query=plan.query,
            answer=_PUBLIC_REVIEW_EXPLANATION,
            provider="heuristic",
            used_llm=False,
            retrieval_mode="review_ops",
            used_fallback=False,
            used_retrieval_fallback=False,
            used_answer_fallback=False,
            citation_count=0,
            citations=[],
            time_scope=None,
        )

    if str(plan.metadata.get("focus_type") or "") == "event" and str(
        plan.metadata.get("focus_id") or ""
    ).strip():
        detail = get_review_event_detail(session, UUID(str(plan.metadata["focus_id"])))
        event = getattr(detail, "event", None)
        title = (
            str(getattr(event, "summary_zh", "") or "").strip()
            or str(getattr(event, "title", "") or "").strip()
            or "该事件"
        )
        state = str(getattr(event, "current_state", "") or "").strip() or "unknown"
        reasons = [
            str(item).strip()
            for item in list(getattr(detail, "review_reasons", []) or [])
            if str(item).strip()
        ]
        validation_status = str(getattr(detail, "validation_status", "") or "").strip()
        if public_channel:
            parts = [f"{title} 当前处于待进一步确认状态。"]
        else:
            parts = [f"{title} 当前处于待复核状态，事件状态为 {state}。"]
        if reasons:
            if public_channel:
                parts.append("原因是系统发现这条信息还需要人工进一步确认。")
            else:
                parts.append("触发原因：" + "、".join(reasons) + "。")
        if validation_status and not public_channel:
            parts.append(f"校验状态：{validation_status}。")
        return QAAnswerResult(
            query=plan.query,
            answer=" ".join(parts),
            provider="heuristic",
            used_llm=False,
            retrieval_mode="review_ops",
            used_fallback=False,
            used_retrieval_fallback=False,
            used_answer_fallback=False,
            citation_count=0,
            citations=[],
            time_scope=None,
        )

    if public_channel:
        answer = (
            "当前版本未启用审批流。"
            "如果你看到相关卡片长时间未处理，通常表示这条信息仍在等待补充证据或人工进一步确认；"
            "在拿到正式公告或补充证据前，不建议直接据此调整业务决策。"
        )
        return QAAnswerResult(
            query=plan.query,
            answer=answer,
            provider="heuristic",
            used_llm=False,
            retrieval_mode="review_ops",
            used_fallback=False,
            used_retrieval_fallback=False,
            used_answer_fallback=False,
            citation_count=0,
            citations=[],
            time_scope=None,
        )

    country = plan.countries[0] if plan.countries else None
    review_workbench = get_review_workbench(session, country=country, limit=3)
    approval_history = get_approval_history_summary(session, lookback_hours=168)
    review_summary = getattr(review_workbench, "summary", None)
    approval_summary = getattr(approval_history, "approval_summary", None)
    priority_items = list(getattr(review_workbench, "priority_items", []) or [])

    total_count = int(getattr(review_summary, "total_count", 0) or 0)
    conflict_count = int(getattr(review_summary, "knowledge_conflict_count", 0) or 0)
    pending_count = int(getattr(approval_summary, "pending_count", 0) or 0)
    approved_count = int(getattr(approval_summary, "approved_count", 0) or 0)
    rejected_count = int(getattr(approval_summary, "rejected_count", 0) or 0)

    parts = [
        f"当前待复核事件 {total_count} 条",
        f"其中知识冲突 {conflict_count} 条",
        (
            f"近7天审批队列里待审批 {pending_count} 条，"
            f"已通过 {approved_count} 条，已拒绝 {rejected_count} 条。"
        ),
    ]
    if priority_items:
        top_item = priority_items[0]
        title = (
            str(getattr(top_item, "summary_zh", "") or "").strip()
            or str(getattr(top_item, "title", "") or "").strip()
        )
        state = str(getattr(top_item, "current_state", "") or "").strip()
        if title:
            if state:
                parts.append(f"当前最优先处理的是《{title}》，状态为 {state}。")
            else:
                parts.append(f"当前最优先处理的是《{title}》。")

    return QAAnswerResult(
        query=plan.query,
        answer="；".join(part for part in parts if part).replace("；。", "。"),
        provider="heuristic",
        used_llm=False,
        retrieval_mode="review_ops",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _execute_knowledge_brief(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    if str(plan.metadata.get("focus_type") or "") == "event" and str(
        plan.metadata.get("focus_id") or ""
    ).strip():
        event_id = UUID(str(plan.metadata["focus_id"]))
        records = list_knowledge_conflict_events(
            session,
            country=plan.countries[0] if plan.countries else None,
            limit=20,
        )
        focused = next(
            (item for item in records if getattr(item, "event_id", None) == event_id),
            None,
        )
        if focused is None:
            focused = next(iter(records), None)
        if focused is not None:
            title = (
                str(getattr(focused, "summary_zh", "") or "").strip()
                or str(getattr(focused, "title", "") or "").strip()
                or "该知识冲突事件"
            )
            topics = [
                str(item).strip()
                for item in list(getattr(focused, "conflict_topics", []) or [])
                if str(item).strip()
            ]
            impact = str(
                getattr(
                    getattr(focused, "impact_rating", None),
                    "value",
                    getattr(focused, "impact_rating", ""),
                )
                or ""
            ).strip()
            parts = [f"{title} 当前存在知识冲突。"]
            if topics:
                parts.append("冲突字段：" + "、".join(topics) + "。")
            if impact:
                parts.append(f"影响评级：{impact}。")
            return QAAnswerResult(
                query=plan.query,
                answer=" ".join(parts),
                provider="heuristic",
                used_llm=False,
                retrieval_mode="knowledge_ops",
                used_fallback=False,
                used_retrieval_fallback=False,
                used_answer_fallback=False,
                citation_count=0,
                citations=[],
                time_scope=None,
            )

    country = plan.countries[0] if plan.countries else None
    workbench = get_knowledge_conflict_workbench(session, country=country, limit=3)
    relevant_memories = get_relevant_agent_memories(
        session,
        query=plan.query,
        skill_name="knowledge_ops",
        countries=plan.countries,
        limit=max(plan.memory_limit, 3),
    )
    existing_playbooks = _existing_playbook_memories(relevant_memories, plan.countries)
    playbook_summary = (
        str(getattr(existing_playbooks[0], "summary", "") or "").strip()
        if existing_playbooks
        else ""
    )
    summary = getattr(workbench, "summary", None)
    unresolved_events = int(getattr(summary, "unresolved_event_count", 0) or 0)
    unresolved_conflicts = int(getattr(summary, "unresolved_conflict_count", 0) or 0)
    hot_topics = list(getattr(workbench, "hot_topics", []) or [])

    parts: list[str] = []
    if playbook_summary:
        parts.append(playbook_summary)
    if unresolved_events or unresolved_conflicts:
        parts.append(
            f"当前知识库里仍有 {unresolved_events} 条未解决冲突事件、"
            f"{unresolved_conflicts} 条待消解冲突。"
        )
    if hot_topics:
        topic = hot_topics[0]
        topic_name = str(getattr(topic, "topic", "") or "").strip()
        topic_count = int(getattr(topic, "count", 0) or 0)
        if topic_name:
            parts.append(f"当前最热的知识冲突主题是 {topic_name}，涉及 {topic_count} 条。")

    if not parts:
        fallback = _execute_skill_pipeline(session, plan=plan)
        return QAAnswerResult(
            query=plan.query,
            answer=fallback.answer,
            provider=fallback.provider,
            used_llm=fallback.used_llm,
            retrieval_mode="knowledge_ops",
            used_fallback=fallback.used_fallback,
            used_retrieval_fallback=fallback.used_retrieval_fallback,
            used_answer_fallback=fallback.used_answer_fallback,
            citation_count=fallback.citation_count,
            citations=fallback.citations,
            time_scope=fallback.time_scope,
        )

    return QAAnswerResult(
        query=plan.query,
        answer=" ".join(part for part in parts if part).strip(),
        provider="heuristic",
        used_llm=False,
        retrieval_mode="knowledge_ops",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _execute_capability_intro(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    normalized = _normalize_text(plan.query)
    if _is_capability_coverage_query(plan.query):
        supported_countries = _supported_capability_countries(session)
        country_labels = "、".join(
            _COUNTRY_DISPLAY_NAMES.get(country, country.value) for country in supported_countries
        )
        answer = (
            f"当前支持查询的国家有：{country_labels}。"
            "这些国家范围内，我可以提供博彩新闻简报、政策问答、监管机构与数据源说明，"
            "以及相关通知和签收确认说明。"
            "如果你要直接查询，可以按“国家 + 问题”来问，例如：尼日利亚最近有哪些博彩监管变化？"
        )
    elif _is_bitable_workspace_query(plan.query):
        settings = get_settings()
        app_token = str(getattr(settings, "lark_bitable_app_token", "") or "").strip()
        technical_table_id = str(getattr(settings, "lark_bitable_table_id", "") or "").strip()
        operator_table_id = str(
            getattr(settings, "lark_bitable_operator_table_id", "") or ""
        ).strip()
        strong_notification_table_id = str(
            getattr(settings, "lark_bitable_strong_notification_table_id", "") or ""
        ).strip()
        receipt_detail_table_id = str(
            getattr(settings, "lark_bitable_receipt_detail_table_id", "") or ""
        ).strip()
        timeline_table_id = str(
            getattr(settings, "lark_bitable_timeline_table_id", "") or ""
        ).strip()
        lark_domain = str(getattr(settings, "lark_domain", "") or "").strip().lower()
        workspace_host = "https://larksuite.com" if "larksuite" in lark_domain else "https://feishu.cn"
        if app_token:
            workspace_url = f"{workspace_host}/base/{app_token}"
            technical_url = (
                f"{workspace_url}?table={technical_table_id}" if technical_table_id else "未配置"
            )
            operator_url = (
                f"{workspace_url}?table={operator_table_id}" if operator_table_id else "未配置"
            )
            strong_notification_url = (
                f"{workspace_url}?table={strong_notification_table_id}"
                if strong_notification_table_id
                else "未配置"
            )
            receipt_detail_url = (
                f"{workspace_url}?table={receipt_detail_table_id}"
                if receipt_detail_table_id
                else "未配置"
            )
            timeline_url = (
                f"{workspace_url}?table={timeline_table_id}" if timeline_table_id else "未配置"
            )
            answer = (
                f"飞书多维表格总入口：{workspace_url}。"
                f"技术表：{technical_url}；"
                f"运营表：{operator_url}；"
                f"强通知看板：{strong_notification_url}；"
                f"签收明细表：{receipt_detail_url}；"
                f"时间线表：{timeline_url}。"
            )
        else:
            answer = "当前未配置可返回的飞书多维表格入口。"
    elif any(term in normalized for term in _DEPLOYMENT_QUESTION_TERMS):
        answer = (
            "这个 agent 的安全部署面可以分成 3 个公开组件："
            "api 负责 HTTP 与 Lark 回调入口，worker 负责抓取、清洗、分析、通知等异步任务，"
            "beat 负责定时调度。"
            "如果是本地联调，通常先起 api，再起 worker 与 beat，必要时再启用 long connection 兜底。"
        )
    else:
        answer = _CAPABILITY_INTRO_STANDARD_REPLY
    return QAAnswerResult(
        query=plan.query,
        answer=answer,
        provider="heuristic",
        used_llm=False,
        retrieval_mode=RUNTIME_DOMAIN_TECH_BOUNDARY,
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _supported_capability_countries(session: Session) -> list[CountryCode]:
    try:
        sources = list_sources(session, active_only=True)
    except TypeError:
        sources = list_sources(session)
    seen: set[CountryCode] = set()
    for source in sources:
        country = getattr(source, "country", None)
        if isinstance(country, CountryCode):
            seen.add(country)
    if not seen:
        return list(_COUNTRY_HINTS.keys())
    ordered = [country for country in _COUNTRY_HINTS if country in seen]
    extras = sorted(
        [country for country in seen if country not in _COUNTRY_HINTS],
        key=lambda item: str(getattr(item, "value", item)),
    )
    return [*ordered, *extras]


def _execute_sensitive_refusal(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    _ = session
    return QAAnswerResult(
        query=plan.query,
        answer=_SENSITIVE_BOUNDARY_STANDARD_REPLY,
        provider="heuristic",
        used_llm=False,
        retrieval_mode="sensitive_refusal",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _execute_abstain(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    _ = session
    return QAAnswerResult(
        query=plan.query,
        answer="当前无法基于安全且明确的证据回答这个问题。请换成政策变化、监管机构、数据源或运行状态这类问题。",
        provider="heuristic",
        used_llm=False,
        retrieval_mode="abstain",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _source_semantic_value(source: Any, key: str) -> str | None:
    crawl_config = getattr(source, "crawl_config", None)
    if isinstance(crawl_config, dict):
        raw_value = str(crawl_config.get(key) or "").strip().lower()
        if raw_value:
            return raw_value

    media_group = _normalize_text(getattr(source, "media_group", None))
    name = _normalize_text(getattr(source, "name", None))
    if key == "institution_role":
        if "tax-authority" in media_group:
            return "tax_authority"
        if "central-bank" in media_group:
            return "central_bank"
        if "data-protection" in media_group:
            return "data_protection"
        if "state-legislature" in media_group or media_group.endswith("government"):
            return "legislature"
        if "aml-authority" in media_group:
            return "aml_authority"
        if "industry-association" in media_group:
            return "industry_association"
        if "regulator" in media_group:
            return "regulator"
        regulatory_terms = ("gaming", "gambling", "betting", "lottery", "lotteries")
        body_terms = ("board", "authority", "regulator", "regulatory", "office")
        if any(term in name for term in regulatory_terms) and any(
            term in name for term in body_terms
        ):
            return "regulator"
        if "revenue service" in name or "tax" in name:
            return "tax_authority"
        if "central bank" in name:
            return "central_bank"
        return None

    if key == "source_kind":
        institution_role = _source_semantic_value(source, "institution_role")
        if institution_role == "regulator":
            return "official_regulator"
        if institution_role in {
            "tax_authority",
            "central_bank",
            "data_protection",
            "legislature",
            "aml_authority",
        }:
            return "government_body"
        if institution_role == "industry_association":
            return "industry_body"
        if "google-news" in media_group or "global-news-api" in media_group:
            return "aggregator"
        return None

    return None


def _inventory_regulator_sources(sources: list[Any]) -> list[Any]:
    regulators: list[Any] = []
    for source in sources:
        if not getattr(source, "is_active", False):
            continue
        source_kind = _source_semantic_value(source, "source_kind")
        institution_role = _source_semantic_value(source, "institution_role")
        if source_kind == "official_regulator" or institution_role == "regulator":
            regulators.append(source)
    return regulators


def _execute_inventory_qa(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    effective_country = plan.countries[0] if plan.countries else None
    sources = list_sources(session, active_only=True, country=effective_country)
    normalized = _normalize_text(plan.query)
    regulator_terms = ("监管机构", "机构", "委员会", "regulator")
    if any(term in normalized for term in regulator_terms):
        hinted_countries = _country_hints_in_query(plan.query)
        if effective_country is None and len(hinted_countries) == 1:
            effective_country = hinted_countries[0]
            sources = list_sources(session, active_only=True, country=effective_country)
        elif effective_country is None and len(hinted_countries) != 1:
            answer = "监管机构问答需要先明确国家。请直接问“尼日利亚有哪些监管机构”这类问题。"
            return QAAnswerResult(
                query=plan.query,
                answer=answer,
                provider="heuristic",
                used_llm=False,
                retrieval_mode="inventory_qa",
                used_fallback=False,
                used_retrieval_fallback=False,
                used_answer_fallback=False,
                citation_count=0,
                citations=[],
                time_scope=None,
            )
        if effective_country is not None:
            sources = [
                source
                for source in sources
                if getattr(source, "country", None) == effective_country
            ]
        regulators = _inventory_regulator_sources(sources)
        names = [
            name
            for name in (str(getattr(source, "name", "")).strip() for source in regulators)
            if name
        ]
        if names:
            country_label = (
                _COUNTRY_DISPLAY_NAMES.get(effective_country, effective_country.value)
                if effective_country is not None
                else None
            )
            country_prefix = (
                f"{country_label}当前跟踪的监管机构有："
                if country_label is not None
                else "当前跟踪的监管机构有："
            )
            answer = country_prefix + "、".join(names[:8])
        else:
            answer = "当前已接入数据中，暂未整理出可直接回答的监管机构清单。"
    else:
        lines = []
        for source in sources[:10]:
            source_tier = getattr(source, "source_tier", None)
            tier = getattr(source_tier, "value", source_tier)
            lines.append(f"{getattr(source, 'name', 'unknown')}（{str(tier).upper()}）")
        if lines:
            answer = "当前监控的数据源包括：" + "、".join(lines)
        else:
            answer = "当前未配置可回答的数据源清单。"
    return QAAnswerResult(
        query=plan.query,
        answer=answer,
        provider="heuristic",
        used_llm=False,
        retrieval_mode="inventory_qa",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _execute_ops_status_qa(
    session: Session,
    *,
    plan: AgentPlan,
) -> QAAnswerResult:
    dashboard = get_source_dashboard(session)
    normalized = _normalize_text(plan.query)
    summary = getattr(dashboard, "summary", None)
    if "爬虫" in normalized or "crawl" in normalized or "失败" in normalized:
        recent_runs = list(getattr(dashboard, "recent_runs", []) or [])
        failed = next(
            (
                item
                for item in recent_runs
                if str(getattr(item, "status", "")).lower() == "failed"
            ),
            None,
        )
        if failed is not None:
            answer = (
                f"最近一次抓取失败已记录：{getattr(failed, 'source_name', 'unknown')} "
                f"第{int(getattr(failed, 'attempt_no', 1) or 1)}次尝试失败，错误为"
                f"{getattr(failed, 'error_message', 'unknown')}。"
            )
        else:
            failed_count = int(getattr(summary, "failed_sources", 0) or 0)
            if failed_count == 0:
                answer = "最近没有抓到明确的失败记录。"
            else:
                answer = f"当前有 {failed_count} 个失败源。"
    else:
        database_ready = True
        database_reason: str | None = None
        try:
            session.execute(sa.text("SELECT 1"))
        except Exception as exc:  # pragma: no cover - protective branch
            database_ready = False
            database_reason = exc.__class__.__name__
        try:
            beat_probe = dict(get_runtime_probe_status("beat") or {})
        except Exception as exc:  # pragma: no cover - protective branch
            beat_probe = {
                "ok": False,
                "reason": exc.__class__.__name__,
                "runtime_running": False,
            }
        try:
            ingress_status = dict(get_lark_ingress_runtime_status() or {})
        except Exception as exc:  # pragma: no cover - protective branch
            ingress_status = {
                "message_ingress_ready": False,
                "detected_mode": "unknown",
                "lark_long_probe_reason": exc.__class__.__name__,
            }
        running = int(getattr(summary, "running_sources", 0) or 0)
        failed = int(getattr(summary, "failed_sources", 0) or 0)
        active = int(getattr(summary, "active_sources", 0) or 0)
        beat_ready = bool(beat_probe.get("ok"))
        beat_reason = str(beat_probe.get("reason") or "").strip() or "unknown"
        ingress_ready = bool(ingress_status.get("message_ingress_ready"))
        ingress_mode = str(ingress_status.get("detected_mode") or "").strip() or "unknown"
        user_ingress_reason = {
            "release_fingerprint_mismatch": "检测到旧进程仍在运行，需重启消息接入进程",
            "lock_missing": "消息接入进程未启动",
            "pid_not_alive": "消息接入进程已退出",
            "status_missing": "消息接入状态文件缺失",
            "status_invalid": "消息接入状态异常",
            "pid_mismatch": "消息接入进程状态不一致",
            "service_mismatch": "消息接入进程标识异常",
        }
        if database_ready and beat_ready and ingress_ready:
            answer = (
                "服务当前运行中，"
                f"数据库就绪、beat 就绪、消息接入就绪({ingress_mode})。"
                f"活跃源 {active} 个，正在执行 {running} 个，失败源 {failed} 个。"
            )
        else:
            blockers: list[str] = []
            if not database_ready:
                reason_suffix = f"({database_reason})" if database_reason else ""
                blockers.append(f"数据库未就绪{reason_suffix}")
            if not beat_ready:
                blockers.append(f"beat 未就绪({beat_reason})")
            if not ingress_ready:
                ingress_reason_code = (
                    str(ingress_status.get("lark_long_probe_reason") or "").strip() or ingress_mode
                )
                ingress_reason = user_ingress_reason.get(ingress_reason_code, "消息接入进程未就绪")
                blockers.append(f"消息接入未就绪({ingress_reason})")
            answer = (
                "服务当前存在运行风险，"
                f"{'；'.join(blockers)}。"
                f"活跃源 {active} 个，正在执行 {running} 个，失败源 {failed} 个。"
            )
    return QAAnswerResult(
        query=plan.query,
        answer=answer,
        provider="heuristic",
        used_llm=False,
        retrieval_mode="ops_status_qa",
        used_fallback=False,
        used_retrieval_fallback=False,
        used_answer_fallback=False,
        citation_count=0,
        citations=[],
        time_scope=None,
    )


def _resolve_skill_executor(executor_name: str):
    mapping = {
        "qa_pipeline": _execute_skill_pipeline,
        "news_briefing": _execute_news_briefing,
        "policy_qa": _execute_policy_qa,
        "review_ops": _execute_review_ops,
        "knowledge_brief": _execute_knowledge_brief,
        "capability_intro": _execute_capability_intro,
        "inventory_qa": _execute_inventory_qa,
        "ops_status_qa": _execute_ops_status_qa,
        "sensitive_refusal": _execute_sensitive_refusal,
        "abstain": _execute_abstain,
    }
    return mapping.get(executor_name, _execute_skill_pipeline)


def execute_agent_plan(
    session: Session,
    *,
    plan: AgentPlan,
    memories: list[AgentMemory],
    channel: str = "api",
) -> AgentExecutionResult:
    skill = _skill_map().get(plan.selected_skill)
    executor_name = str(plan.metadata.get("executor") or getattr(skill, "executor", "qa_pipeline"))
    executor = _resolve_skill_executor(executor_name)
    qa_result = executor(
        session,
        plan=plan,
    )
    playbook_summary = None
    playbook_meta: dict[str, Any] = {}
    playbook_enabled = bool(plan.metadata.get("playbook_enabled", True))
    existing_playbooks = _existing_playbook_memories(memories, plan.countries)
    resolved_domain = str(plan.metadata.get("resolved_domain") or "")
    if plan.countries and playbook_enabled and resolved_domain == RUNTIME_DOMAIN_POLICY_EVENT:
        playbook_summary, playbook_meta = _build_market_playbook_summary(
            query=plan.query,
            qa_result=qa_result,
            countries=plan.countries,
            memories=memories,
        )

    primary_country = plan.countries[0] if plan.countries else None
    persisted: list[AgentMemory] = []
    if resolved_domain == RUNTIME_DOMAIN_POLICY_EVENT:
        topic_memory = upsert_agent_memory(
            session,
            memory_kind="topic_memory",
            skill_name=plan.selected_skill,
            country=primary_country,
            topic=plan.topic,
            summary=qa_result.answer[:240],
            details={
                "channel": channel,
                "retrieval_mode": qa_result.retrieval_mode,
                "provider": qa_result.provider,
                "used_llm": qa_result.used_llm,
                "plan_reasoning": plan.reasoning,
                "plan_metadata": {
                    "resolved_domain": plan.metadata.get("resolved_domain"),
                    "decision": plan.metadata.get("decision"),
                    "focus_type": plan.metadata.get("focus_type"),
                    "data_surface": plan.metadata.get("data_surface"),
                    "channel": plan.metadata.get("channel"),
                },
            },
            source_event_ids=[str(item.event_id) for item in qa_result.citations],
        )
        persisted.append(topic_memory)

    if primary_country is not None and playbook_summary and playbook_enabled:
        playbook_asset = _build_playbook_asset(
            query=plan.query,
            qa_result=qa_result,
            countries=plan.countries,
            existing_playbooks=existing_playbooks,
            summary=playbook_summary,
            strategy=str(playbook_meta.get("strategy") or "unknown"),
        )
        playbook_memory = upsert_agent_memory(
            session,
            memory_kind="market_playbook",
            skill_name="knowledge_ops",
            country=primary_country,
            topic="market_playbook",
            summary=playbook_summary[:240],
            details={
                **playbook_asset,
                "updated_by_skill": plan.selected_skill,
                **playbook_meta,
            },
            source_event_ids=[str(item.event_id) for item in qa_result.citations],
        )
        persisted.append(playbook_memory)
    else:
        playbook_memory = existing_playbooks[0] if existing_playbooks else None

    card_payload = None
    if channel.startswith("lark") and plan.card_mode != "none":
        card_payload = _build_agent_card(
            question=plan.query,
            result=qa_result,
            requested_countries=plan.countries,
            playbook_summary=playbook_summary,
            card_mode=plan.card_mode,
        )
    session.commit()
    return AgentExecutionResult(
        qa_result=qa_result,
        card_payload=card_payload,
        persisted_memories=persisted,
        playbook_summary=playbook_summary,
    )


def run_agent_query(
    session: Session,
    *,
    query: str,
    countries: list[CountryCode] | None = None,
    channel: str = "api",
    retrieval_limit_override: int | None = None,
    details_context: dict[str, object] | None = None,
) -> AgentRunResult:
    if _is_approval_disabled_query(query):
        qa_result = QAAnswerResult(
            query=query,
            answer=_APPROVAL_DISABLED_STANDARD_REPLY,
            provider="heuristic",
            used_llm=False,
            retrieval_mode="approval_disabled",
            used_fallback=False,
            used_retrieval_fallback=False,
            used_answer_fallback=False,
            citation_count=0,
            citations=[],
            time_scope=None,
        )
        plan = AgentPlan(
            query=query,
            resolved_query=query,
            selected_skill="approval_disabled",
            reasoning="approval is soft-disabled for this release",
            countries=list(countries or []),
            retrieval_limit=0,
            memory_limit=0,
            topic="approval_disabled",
            memory_prompt="",
            metadata={
                "resolved_domain": "approval_disabled",
                "data_surface": "disabled_capability",
            },
        )
        trace = _build_agent_trace(
            plan=plan,
            qa_result=qa_result,
            used_memory=[],
            playbook_summary=None,
        )
        return AgentRunResult(
            query=query,
            resolved_query=query,
            selected_skill="approval_disabled",
            reasoning=plan.reasoning,
            countries=list(countries or []),
            used_memory=[],
            qa_result=qa_result,
            card_payload=None,
            plan=plan.to_dict(),
            trace=trace,
            playbook_summary=None,
        )
    plan, candidate_memories = plan_agent_query(
        session,
        query=query,
        countries=countries,
        channel=channel,
        retrieval_limit_override=retrieval_limit_override,
        details_context=details_context,
    )
    execution = execute_agent_plan(
        session,
        plan=plan,
        memories=candidate_memories,
        channel=channel,
    )
    if str(plan.metadata.get("resolved_domain") or "") in {
        RUNTIME_DOMAIN_POLICY_EVENT,
        RUNTIME_DOMAIN_KNOWLEDGE_OPS,
    }:
        refreshed_memories = get_relevant_agent_memories(
            session,
            query=plan.query,
            skill_name=plan.selected_skill,
            countries=plan.countries,
            limit=plan.memory_limit,
        )
    else:
        refreshed_memories = []
    trace = _build_agent_trace(
        plan=plan,
        qa_result=execution.qa_result,
        used_memory=refreshed_memories,
        playbook_summary=execution.playbook_summary,
    )
    return AgentRunResult(
        query=plan.query,
        resolved_query=plan.resolved_query,
        selected_skill=plan.selected_skill,
        reasoning=plan.reasoning,
        countries=plan.countries,
        used_memory=refreshed_memories,
        qa_result=execution.qa_result,
        card_payload=execution.card_payload,
        plan=plan.to_dict(),
        trace=trace,
        playbook_summary=execution.playbook_summary,
    )


__all__ = [
    "AgentExecutionResult",
    "AgentPlan",
    "AgentRoutePolicy",
    "AgentRouterOverride",
    "AgentRunResult",
    "AgentSkillDefinition",
    "count_agent_memories",
    "execute_agent_plan",
    "get_relevant_agent_memories",
    "list_agent_memories",
    "list_agent_skills",
    "load_agent_route_policy",
    "plan_agent_query",
    "run_agent_query",
    "upsert_agent_memory",
]
