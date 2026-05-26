from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import FeedbackType, OutboxStatus
from policy_insight.domain.events import (
    SOURCE_CRAWL_ALERT_RESOLVED,
    SOURCE_CRAWL_ALERT_TRIGGERED,
)
from policy_insight.integrations.llm import (
    get_llm_resilience_status,
    reset_llm_circuit_breakers,
)
from policy_insight.models.agent import AgentMemory
from policy_insight.models.ops import OutboxEvent, UserFeedback
from policy_insight.services.agent_service import upsert_agent_memory
from policy_insight.services.bitable_sync_service import (
    BITABLE_SYNC_EVENT_NAMES,
    probe_bitable_schema,
    provision_bitable_schema,
)
from policy_insight.services.outbox_ops_service import requeue_outbox_events
from policy_insight.services.qa_service import list_recent_qa_traces

logger = get_logger(__name__)

_AGENT_MEMORY_TABLE_NAME = "agent_memories"
_CAPABILITY_QUERY_HINTS = (
    "介绍",
    "功能",
    "能力边界",
    "怎么用",
    "怎么触发",
    "如何触发",
    "如何使用",
    "问答助手",
    "你能做什么",
    "你会什么",
)
_SAFE_OUTBOX_EVENT_NAMES = tuple(
    dict.fromkeys(
        [
            *BITABLE_SYNC_EVENT_NAMES,
            SOURCE_CRAWL_ALERT_TRIGGERED,
            SOURCE_CRAWL_ALERT_RESOLVED,
        ]
    )
)


@dataclass(slots=True)
class AgentAutonomyFinding:
    key: str
    category: str
    severity: str
    title: str
    summary: str
    recommendation: str
    evidence: dict[str, Any] = field(default_factory=dict)
    auto_fix_available: bool = False
    proposed_fix: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AgentSelfHealAction:
    key: str
    status: str
    description: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AgentSelfImprovementResult:
    lookback_hours: int
    trace_count: int
    manual_review_count: int
    finding_count: int
    improvement_brief: str
    findings: list[AgentAutonomyFinding] = field(default_factory=list)
    persisted_memory_id: str | None = None
    persisted_memory_kind: str | None = None
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["findings"] = [item.to_dict() for item in self.findings]
        return payload


@dataclass(slots=True)
class AgentSelfHealResult:
    dry_run: bool
    finding_count: int
    action_count: int
    executed_action_count: int
    findings: list[AgentAutonomyFinding] = field(default_factory=list)
    actions: list[AgentSelfHealAction] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["findings"] = [item.to_dict() for item in self.findings]
        payload["actions"] = [item.to_dict() for item in self.actions]
        return payload


def _normalize_text(value: object) -> str:
    return " ".join(str(value or "").strip().split()).lower()


def _contains_any(value: str, tokens: tuple[str, ...]) -> bool:
    normalized = _normalize_text(value)
    return any(token.lower() in normalized for token in tokens)


def _safe_ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _severity_from_ratio(rate: float, *, high: float, medium: float) -> str:
    if rate >= high:
        return "high"
    if rate >= medium:
        return "medium"
    return "low"


def _list_recent_manual_review_feedback(
    session: Session,
    *,
    start_at: datetime,
    limit: int,
) -> list[UserFeedback]:
    stmt = (
        sa.select(UserFeedback)
        .where(UserFeedback.created_at >= start_at)
        .where(UserFeedback.feedback_source == "manual_review")
        .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
        .limit(max(1, limit))
    )
    return list(session.scalars(stmt).all())


def _build_improvement_brief(
    *,
    lookback_hours: int,
    findings: list[AgentAutonomyFinding],
    trace_count: int,
    manual_review_count: int,
) -> str:
    if not findings:
        return (
            f"近{lookback_hours}小时共检查 {trace_count} 条 QA trace、"
            f"{manual_review_count} 条人工复核记录，未发现明显自迭代阻塞；"
            "建议继续观察 fallback、零引用回答和人工驳回率。"
        )
    top = findings[:3]
    bullets = "；".join(f"{item.title}：{item.recommendation}" for item in top)
    return (
        f"近{lookback_hours}小时共检查 {trace_count} 条 QA trace、"
        f"{manual_review_count} 条人工复核记录。当前最值得优先收敛的问题是：{bullets}。"
    )[:320]


def run_agent_self_improvement(
    session: Session,
    *,
    lookback_hours: int = 72,
    max_traces: int = 50,
    max_manual_reviews: int = 50,
    persist_memory: bool = True,
) -> AgentSelfImprovementResult:
    effective_lookback = max(1, int(lookback_hours))
    now = datetime.now(UTC)
    start_at = now - timedelta(hours=effective_lookback)
    traces = list_recent_qa_traces(
        session,
        limit=max(1, max_traces),
        start_at=start_at,
    )
    review_rows = _list_recent_manual_review_feedback(
        session,
        start_at=start_at,
        limit=max(1, max_manual_reviews),
    )

    findings: list[AgentAutonomyFinding] = []
    trace_count = len(traces)
    manual_review_count = len(review_rows)

    if trace_count:
        fallback_count = sum(
            1
            for row in traces
            if bool(getattr(row, "used_retrieval_fallback", False))
            or bool(getattr(row, "used_answer_fallback", False))
            or not bool(getattr(row, "success", True))
        )
        fallback_rate = _safe_ratio(fallback_count, trace_count)
        if trace_count >= 6 and fallback_rate >= 0.2:
            findings.append(
                AgentAutonomyFinding(
                    key="qa_fallback_rate_elevated",
                    category="self_improvement",
                    severity=_severity_from_ratio(fallback_rate, high=0.35, medium=0.2),
                    title="QA fallback 比例偏高",
                    summary=(
                        f"近{effective_lookback}小时 {trace_count} 条 QA trace 中，"
                        f"{fallback_count} 条走了 retrieval/answer fallback 或失败。"
                    ),
                    recommendation=(
                        "优先检查 LLM 主备可用性、知识检索质量和近期 prompt 变更；"
                        "必要时先看 `/api/v1/ops/llm/resilience` 和 recent traces。"
                    ),
                    evidence={
                        "trace_count": trace_count,
                        "fallback_count": fallback_count,
                        "fallback_rate": fallback_rate,
                    },
                    auto_fix_available=True,
                    proposed_fix="self_heal.reset_llm_circuit_breakers",
                )
            )

        zero_citation_count = sum(
            1
            for row in traces
            if str(getattr(row, "retrieval_mode", "") or "") != "capability_intro"
            and int(getattr(row, "citation_count", 0) or 0) == 0
        )
        zero_citation_rate = _safe_ratio(zero_citation_count, trace_count)
        if trace_count >= 6 and zero_citation_rate >= 0.25:
            findings.append(
                AgentAutonomyFinding(
                    key="zero_citation_answers_elevated",
                    category="self_improvement",
                    severity=_severity_from_ratio(zero_citation_rate, high=0.45, medium=0.25),
                    title="零引用回答占比偏高",
                    summary=(
                        f"近{effective_lookback}小时 {zero_citation_count} 条回答没有拿到事件引用，"
                        "说明检索、过滤或路由仍有损耗。"
                    ),
                    recommendation=(
                        "优先排查 source coverage、query routing 和时间窗过滤，"
                        "避免新闻类问题退化为泛回答。"
                    ),
                    evidence={
                        "trace_count": trace_count,
                        "zero_citation_count": zero_citation_count,
                        "zero_citation_rate": zero_citation_rate,
                    },
                )
            )

        capability_mismatch_rows = [
            row
            for row in traces
            if _contains_any(getattr(row, "query_text", ""), _CAPABILITY_QUERY_HINTS)
            and str(getattr(row, "agent_trace", {}).get("selected_skill") or "")
            != "capability_intro"
        ]
        if capability_mismatch_rows:
            findings.append(
                AgentAutonomyFinding(
                    key="capability_route_mismatch",
                    category="self_improvement",
                    severity="medium" if len(capability_mismatch_rows) >= 2 else "low",
                    title="功能介绍类问题仍有误路由",
                    summary=(
                        f"检测到 {len(capability_mismatch_rows)} 条功能/使用方式类问题"
                        "没有路由到 capability_intro。"
                    ),
                    recommendation=(
                        "继续补强 `skills.md` 的 capability trigger patterns 和 router override，"
                        "避免功能问法被 latest_news / policy_qa 吞掉。"
                    ),
                    evidence={
                        "mismatch_count": len(capability_mismatch_rows),
                        "sample_queries": [
                            str(getattr(row, "query_text", "") or "")
                            for row in capability_mismatch_rows[:3]
                        ],
                    },
                )
            )

    if manual_review_count:
        friction_count = sum(
            1
            for row in review_rows
            if getattr(row, "feedback_type", None)
            in {
                FeedbackType.REVIEW_REJECTED,
                FeedbackType.REVIEW_REANALYSIS_REQUESTED,
            }
        )
        friction_rate = _safe_ratio(friction_count, manual_review_count)
        if manual_review_count >= 3 and friction_rate >= 0.25:
            findings.append(
                AgentAutonomyFinding(
                    key="manual_review_friction_elevated",
                    category="self_improvement",
                    severity=_severity_from_ratio(friction_rate, high=0.5, medium=0.25),
                    title="人工复核摩擦偏高",
                    summary=(
                        f"近{effective_lookback}小时 {manual_review_count} 条人工复核中，"
                        f"{friction_count} 条为拒绝或要求重分析。"
                    ),
                    recommendation=(
                        "优先回看被驳回事件的国家、事件类型和摘要模板，"
                        "把错误模式沉淀到 skill / prompt / validation 规则。"
                    ),
                    evidence={
                        "manual_review_count": manual_review_count,
                        "friction_count": friction_count,
                        "friction_rate": friction_rate,
                    },
                )
            )

    findings.sort(
        key=lambda item: (
            {"critical": 4, "high": 3, "medium": 2, "low": 1}.get(item.severity, 0),
            item.key,
        ),
        reverse=True,
    )
    brief = _build_improvement_brief(
        lookback_hours=effective_lookback,
        findings=findings,
        trace_count=trace_count,
        manual_review_count=manual_review_count,
    )

    persisted_memory_id: str | None = None
    persisted_memory_kind: str | None = None
    if persist_memory:
        memory = upsert_agent_memory(
            session,
            memory_kind="autonomy_reflection",
            skill_name="knowledge_ops",
            country=None,
            topic="agent_self_improvement",
            summary=brief[:240],
            details={
                "lookback_hours": effective_lookback,
                "trace_count": trace_count,
                "manual_review_count": manual_review_count,
                "findings": [item.to_dict() for item in findings],
                "generated_at": now.isoformat(),
            },
            source_event_ids=[],
        )
        session.commit()
        persisted_memory_id = str(getattr(memory, "id", None) or "") or None
        persisted_memory_kind = str(getattr(memory, "memory_kind", "") or "") or None

    return AgentSelfImprovementResult(
        lookback_hours=effective_lookback,
        trace_count=trace_count,
        manual_review_count=manual_review_count,
        finding_count=len(findings),
        improvement_brief=brief,
        findings=findings,
        persisted_memory_id=persisted_memory_id,
        persisted_memory_kind=persisted_memory_kind,
        generated_at=now,
    )


def _probe_agent_memory_table(session: Session) -> dict[str, Any]:
    try:
        session.scalars(sa.select(AgentMemory).limit(1)).all()
        return {"ready": True, "error": None}
    except DBAPIError as exc:
        if _AGENT_MEMORY_TABLE_NAME not in str(exc):
            raise
        session.rollback()
        logger.warning("agent.autonomy.memory_table_missing")
        return {
            "ready": False,
            "error": "agent_memories table missing",
            "recommended_fix": "alembic upgrade head",
        }


def _collect_safe_outbox_backlog(session: Session) -> dict[str, Any]:
    stmt = (
        sa.select(OutboxEvent)
        .where(OutboxEvent.event_name.in_(_SAFE_OUTBOX_EVENT_NAMES))
        .where(OutboxEvent.status.in_([OutboxStatus.FAILED, OutboxStatus.DEAD_LETTER]))
        .order_by(OutboxEvent.available_at.asc(), OutboxEvent.created_at.asc())
    )
    rows = list(session.scalars(stmt).all())
    by_event_name = Counter(str(getattr(row, "event_name", "") or "") for row in rows)
    by_status = Counter(
        getattr(getattr(row, "status", None), "value", getattr(row, "status", None)) or ""
        for row in rows
    )
    return {
        "total_failed": len(rows),
        "event_names": list(_SAFE_OUTBOX_EVENT_NAMES),
        "by_event_name": dict(by_event_name),
        "by_status": dict(by_status),
        "sample_event_ids": [str(getattr(row, "id", "")) for row in rows[:10]],
    }


def run_agent_self_heal(
    session: Session,
    *,
    dry_run: bool = True,
    fix_llm_circuit_breakers: bool = True,
    fix_bitable_schema: bool = True,
    fix_safe_outbox_backlog: bool = True,
    outbox_limit_per_event: int = 20,
) -> AgentSelfHealResult:
    now = datetime.now(UTC)
    findings: list[AgentAutonomyFinding] = []
    actions: list[AgentSelfHealAction] = []

    llm_resilience = get_llm_resilience_status().to_dict()
    open_circuits = [
        item
        for item in list(llm_resilience.get("providers") or [])
        if bool(item.get("circuit_open"))
    ]

    try:
        bitable = probe_bitable_schema()
    except Exception as exc:  # pragma: no cover
        bitable = {"ok": False, "error": str(exc), "missing_expected_fields": []}

    try:
        safe_outbox_backlog = _collect_safe_outbox_backlog(session)
    except Exception as exc:  # pragma: no cover
        safe_outbox_backlog = {
            "total_failed": 0,
            "event_names": list(_SAFE_OUTBOX_EVENT_NAMES),
            "error": str(exc),
        }

    memory_probe = _probe_agent_memory_table(session)
    diagnostics = {
        "llm_resilience": llm_resilience,
        "bitable": bitable,
        "safe_outbox_backlog": safe_outbox_backlog,
        "agent_memory_table": memory_probe,
    }

    if open_circuits:
        findings.append(
            AgentAutonomyFinding(
                key="llm_circuit_open",
                category="self_heal",
                severity="medium",
                title="LLM 熔断器处于打开状态",
                summary=(
                    f"检测到 {len(open_circuits)} 个 provider circuit 处于打开状态，"
                    "后续问答可能持续退化到 fallback/heuristic。"
                ),
                recommendation="可先执行 circuit reset，再观察 fallback ratio 是否回落。",
                evidence={"open_circuits": open_circuits},
                auto_fix_available=True,
                proposed_fix="reset_llm_circuit_breakers",
            )
        )
        if fix_llm_circuit_breakers:
            if dry_run:
                actions.append(
                    AgentSelfHealAction(
                        key="reset_llm_circuit_breakers",
                        status="proposed",
                        description="重置已打开的 LLM circuit breakers",
                        details={"open_circuit_count": len(open_circuits)},
                    )
                )
            else:
                reset_count = reset_llm_circuit_breakers()
                actions.append(
                    AgentSelfHealAction(
                        key="reset_llm_circuit_breakers",
                        status="executed",
                        description="已重置 LLM circuit breakers",
                        details={"reset_count": reset_count},
                    )
                )

    missing_fields = list(bitable.get("missing_expected_fields") or [])
    if missing_fields:
        findings.append(
            AgentAutonomyFinding(
                key="bitable_schema_missing_fields",
                category="self_heal",
                severity="medium",
                title="Bitable 字段缺失",
                summary=(
                    f"当前 Bitable 缺少 {len(missing_fields)} 个预期字段，"
                    "可能导致同步失败或字段为空。"
                ),
                recommendation="可执行 Bitable schema provision，自动补齐缺失字段。",
                evidence={"missing_expected_fields": missing_fields},
                auto_fix_available=True,
                proposed_fix="provision_bitable_schema",
            )
        )
        if fix_bitable_schema:
            if dry_run:
                actions.append(
                    AgentSelfHealAction(
                        key="provision_bitable_schema",
                        status="proposed",
                        description="补齐 Bitable 缺失字段",
                        details={"missing_expected_fields": missing_fields},
                    )
                )
            else:
                try:
                    payload = provision_bitable_schema()
                    actions.append(
                        AgentSelfHealAction(
                            key="provision_bitable_schema",
                            status="executed",
                            description="已补齐 Bitable 缺失字段",
                            details=payload,
                        )
                    )
                except Exception as exc:
                    actions.append(
                        AgentSelfHealAction(
                            key="provision_bitable_schema",
                            status="failed",
                            description="Bitable schema 补齐失败",
                            details={"error": str(exc)},
                        )
                    )

    backlog_total = int(safe_outbox_backlog.get("total_failed") or 0)
    if backlog_total > 0:
        findings.append(
            AgentAutonomyFinding(
                key="safe_outbox_backlog_detected",
                category="self_heal",
                severity="medium" if backlog_total < 20 else "high",
                title="安全范围内的 outbox 失败积压",
                summary=(
                    f"检测到 {backlog_total} 条失败/dead-letter outbox，"
                    "当前仅覆盖 Bitable sync 与 crawl alert 这两类安全操作。"
                ),
                recommendation="可对这两类安全 outbox 执行 requeue，观察 backlog 是否回落。",
                evidence=safe_outbox_backlog,
                auto_fix_available=True,
                proposed_fix="requeue_safe_outbox_events",
            )
        )
        if fix_safe_outbox_backlog:
            if dry_run:
                actions.append(
                    AgentSelfHealAction(
                        key="requeue_safe_outbox_events",
                        status="proposed",
                        description="重排安全范围内失败的 outbox 事件",
                        details={
                            "total_failed": backlog_total,
                            "limit_per_event": outbox_limit_per_event,
                        },
                    )
                )
            else:
                requeue_results: list[dict[str, Any]] = []
                for event_name in _SAFE_OUTBOX_EVENT_NAMES:
                    result = requeue_outbox_events(
                        session,
                        event_name=event_name,
                        statuses=[OutboxStatus.FAILED, OutboxStatus.DEAD_LETTER],
                        limit=max(1, outbox_limit_per_event),
                        reset_attempt_count=True,
                    )
                    if result.requeued_count <= 0:
                        continue
                    requeue_results.append(
                        {
                            "event_name": event_name,
                            "matched_count": result.matched_count,
                            "requeued_count": result.requeued_count,
                            "updated_ids": [str(item) for item in result.updated_ids],
                        }
                    )
                actions.append(
                    AgentSelfHealAction(
                        key="requeue_safe_outbox_events",
                        status="executed" if requeue_results else "noop",
                        description="已重排安全范围内失败的 outbox 事件",
                        details={
                            "limit_per_event": outbox_limit_per_event,
                            "results": requeue_results,
                        },
                    )
                )

    if not bool(memory_probe.get("ready")):
        findings.append(
            AgentAutonomyFinding(
                key="agent_memory_table_missing",
                category="self_heal",
                severity="high",
                title="agent_memories 表缺失",
                summary=(
                    "记忆表缺失会导致 agent 无法稳定做 memory/writeback，"
                    "但当前系统会降级跳过。"
                ),
                recommendation=(
                    "执行数据库 migration，例如 `alembic upgrade head`，"
                    "再做一次 smoke test。"
                ),
                evidence=memory_probe,
                auto_fix_available=False,
            )
        )

    executed_action_count = sum(1 for item in actions if item.status == "executed")
    return AgentSelfHealResult(
        dry_run=dry_run,
        finding_count=len(findings),
        action_count=len(actions),
        executed_action_count=executed_action_count,
        findings=findings,
        actions=actions,
        diagnostics=diagnostics,
        generated_at=now,
    )


__all__ = [
    "AgentAutonomyFinding",
    "AgentSelfHealAction",
    "AgentSelfHealResult",
    "AgentSelfImprovementResult",
    "run_agent_self_heal",
    "run_agent_self_improvement",
]
