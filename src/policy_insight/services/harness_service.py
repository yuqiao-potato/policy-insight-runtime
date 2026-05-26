from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.core.config import get_settings
from policy_insight.integrations.lark import get_lark_runtime_status, probe_lark_connection
from policy_insight.integrations.llm import get_llm_resilience_status, probe_llm_connection
from policy_insight.services.approval_service import (
    enrich_approval_readiness_with_recent_activity,
    get_approval_readiness,
)
from policy_insight.services.bitable_sync_service import probe_bitable_schema
from policy_insight.services.manual_audit_service import get_manual_operation_audit_summary
from policy_insight.services.policy_stats_service import get_policy_stats_snapshot
from policy_insight.services.qa_service import (
    get_qa_usage_summary,
    list_recent_qa_traces,
    list_recent_qa_traces_window,
)
from policy_insight.services.quality_governance_service import build_quality_governance_snapshot
from policy_insight.services.runtime_governance_service import get_lark_ingress_runtime_status
from policy_insight.services.source_diagnostics_service import get_source_coverage_diagnostics


@dataclass(slots=True)
class HarnessCheckResult:
    key: str
    ok: bool
    severity: str = "error"
    summary: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HarnessSnapshot:
    generated_at: datetime
    health: dict[str, Any]
    approval_readiness: dict[str, Any]
    lark_runtime: dict[str, Any]
    bitable: dict[str, Any]
    llm_resilience: dict[str, Any]
    qa_usage: dict[str, Any]
    recent_traces: list[dict[str, Any]]
    recent_traces_meta: dict[str, Any]
    manual_audit_summary: dict[str, Any]
    source_coverage: dict[str, Any]
    policy_stats: dict[str, Any]
    quality_governance: dict[str, Any]
    runtime_governance: dict[str, Any]
    probes: dict[str, Any] = field(default_factory=dict)
    checks: list[HarnessCheckResult] = field(default_factory=list)

    @property
    def runtime_ok(self) -> bool:
        return all(item.ok for item in self.checks if item.severity != "warning")

    @property
    def release_ready(self) -> bool:
        settings = get_settings()
        governance = dict(self.quality_governance or {})
        thresholds = {
            "review_over_72h_count": int(
                getattr(settings, "release_max_review_over_72h", 10) or 10
            ),
            "single_source_high_impact_count": int(
                getattr(settings, "release_max_single_source_high_impact", 5) or 5
            ),
            "degraded_processing_count": int(
                getattr(settings, "release_max_degraded_processing", 10) or 10
            ),
            "knowledge_conflict_count": int(
                getattr(settings, "release_max_open_knowledge_conflicts", 5) or 5
            ),
        }
        current = {
            "review_over_72h_count": int(governance.get("review_over_72h_count") or 0),
            "single_source_high_impact_count": int(
                governance.get("single_source_high_impact_count") or 0
            ),
            "degraded_processing_count": int(governance.get("degraded_processing_count") or 0),
            "knowledge_conflict_count": int(governance.get("knowledge_conflict_count") or 0),
        }
        return self.runtime_ok and all(
            current[key] <= threshold for key, threshold in thresholds.items()
        )

    @property
    def release_blockers(self) -> list[dict[str, Any]]:
        settings = get_settings()
        governance = dict(self.quality_governance or {})
        runtime_governance = dict(self.runtime_governance or {})
        blockers: list[dict[str, Any]] = []
        for key in list(runtime_governance.get("release_blockers") or []):
            blockers.append({"key": str(key), "scope": "runtime"})
        threshold_map = {
            "review_over_72h_count": (
                "review_backlog_over_72h_exceeded",
                int(getattr(settings, "release_max_review_over_72h", 10) or 10),
            ),
            "single_source_high_impact_count": (
                "single_source_high_impact_exceeded",
                int(getattr(settings, "release_max_single_source_high_impact", 5) or 5),
            ),
            "degraded_processing_count": (
                "degraded_processing_exceeded",
                int(getattr(settings, "release_max_degraded_processing", 10) or 10),
            ),
            "knowledge_conflict_count": (
                "open_knowledge_conflicts_exceeded",
                int(getattr(settings, "release_max_open_knowledge_conflicts", 5) or 5),
            ),
        }
        for source_key, (blocker_key, threshold) in threshold_map.items():
            current = int(governance.get(source_key) or 0)
            if current > threshold:
                blockers.append(
                    {
                        "key": blocker_key,
                        "scope": "release",
                        "metric": source_key,
                        "current": current,
                        "threshold": threshold,
                    }
                )
        return blockers

    @property
    def ok(self) -> bool:
        return self.runtime_ok

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.runtime_ok,
            "runtime_ok": self.runtime_ok,
            "release_ready": self.release_ready,
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "health": self.health,
            "approval_readiness": self.approval_readiness,
            "lark_runtime": self.lark_runtime,
            "bitable": self.bitable,
            "llm_resilience": self.llm_resilience,
            "qa_usage": self.qa_usage,
            "recent_traces": self.recent_traces,
            "recent_traces_meta": self.recent_traces_meta,
            "manual_audit_summary": self.manual_audit_summary,
            "source_coverage": self.source_coverage,
            "policy_stats": self.policy_stats,
            "quality_governance": self.quality_governance,
            "runtime_governance": self.runtime_governance,
            "probes": self.probes,
            "release_blockers": self.release_blockers,
            "checks": [item.to_dict() for item in self.checks],
        }


def _model_like_dict(item: object) -> dict[str, Any]:
    if hasattr(item, "to_dict"):
        return dict(item.to_dict())
    if hasattr(item, "model_dump"):
        return dict(item.model_dump(mode="json"))
    if isinstance(item, dict):
        return dict(item)
    return dict(vars(item))


def _usage_summary_dict(usage: Any) -> dict[str, Any]:
    return {
        "days": int(getattr(usage, "days", 0) or 0),
        "start_date": getattr(getattr(usage, "start_date", None), "isoformat", lambda: None)(),
        "end_date": getattr(getattr(usage, "end_date", None), "isoformat", lambda: None)(),
        "total_requests": int(getattr(usage, "total_requests", 0) or 0),
        "successful_requests": int(getattr(usage, "successful_requests", 0) or 0),
        "llm_requests": int(getattr(usage, "llm_requests", 0) or 0),
        "heuristic_requests": int(getattr(usage, "heuristic_requests", 0) or 0),
        "retrieval_fallback_requests": int(getattr(usage, "retrieval_fallback_requests", 0) or 0),
        "answer_fallback_requests": int(getattr(usage, "answer_fallback_requests", 0) or 0),
        "average_citation_count": float(getattr(usage, "average_citation_count", 0.0) or 0.0),
        "average_latency_ms": float(getattr(usage, "average_latency_ms", 0.0) or 0.0),
        "by_provider": [
            _model_like_dict(item) for item in list(getattr(usage, "by_provider", []) or [])
        ],
        "by_retrieval_mode": [
            _model_like_dict(item) for item in list(getattr(usage, "by_retrieval_mode", []) or [])
        ],
        "daily_usage": [
            _model_like_dict(item) for item in list(getattr(usage, "daily_usage", []) or [])
        ],
    }


def _database_health(session: Session) -> dict[str, Any]:
    try:
        session.execute(sa.text("SELECT 1"))
        return {"ok": True}
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "error": str(exc)}


def _build_harness_checks(snapshot: HarnessSnapshot) -> list[HarnessCheckResult]:
    approval = dict(snapshot.approval_readiness or {})
    lark_runtime = dict(snapshot.lark_runtime or {})
    runtime_governance = dict(snapshot.runtime_governance or {})
    bitable = dict(snapshot.bitable or {})
    llm = dict(snapshot.llm_resilience or {})
    source_coverage = dict(snapshot.source_coverage or {})
    qa_usage = dict(snapshot.qa_usage or {})
    quality_governance = dict(snapshot.quality_governance or {})
    traces = list(snapshot.recent_traces or [])
    probes = dict(snapshot.probes or {})

    source_issues = list(source_coverage.get("issues") or [])
    warnings = int(source_coverage.get("generated_count") or 0)
    qa_total = int(qa_usage.get("total_requests") or 0)
    retrieval_fallback = int(qa_usage.get("retrieval_fallback_requests") or 0)
    answer_fallback = int(qa_usage.get("answer_fallback_requests") or 0)

    checks = [
        HarnessCheckResult(
            key="database_ready",
            ok=bool(snapshot.health.get("database", {}).get("ok")),
            summary="Database readiness",
            details=snapshot.health.get("database", {}),
        ),
        HarnessCheckResult(
            key="approval_routing_ready",
            ok=bool(approval.get("routing_ready")),
            summary="Approval callback routing",
            details={"recommended_mode": approval.get("recommended_mode")},
        ),
        HarnessCheckResult(
            key="approval_card_ready",
            ok=bool(approval.get("ready_for_card")),
            summary="Approval card delivery readiness",
            details={"configured_targets": approval.get("configured_targets", [])},
        ),
        HarnessCheckResult(
            key="lark_credentials_ready",
            ok=bool(lark_runtime.get("app_credentials_ready")),
            summary="Lark app credentials",
            details=lark_runtime,
        ),
        HarnessCheckResult(
            key="message_ingress_ready",
            ok=bool(runtime_governance.get("message_ingress_ready")),
            summary="Lark message ingress readiness",
            details={
                "configured_mode": runtime_governance.get("configured_mode"),
                "detected_mode": runtime_governance.get("detected_mode"),
            },
        ),
        HarnessCheckResult(
            key="card_action_ingress_ready",
            ok=bool(runtime_governance.get("card_action_ingress_ready")),
            summary="Lark card-action ingress readiness",
            details={
                "configured_mode": runtime_governance.get("configured_mode"),
                "detected_mode": runtime_governance.get("detected_mode"),
                "release_blockers": list(runtime_governance.get("release_blockers") or []),
            },
        ),
        HarnessCheckResult(
            key="bitable_schema_ready",
            ok=bool(bitable.get("ok")),
            summary="Bitable schema probe",
            details={
                "missing_expected_fields": bitable.get("missing_expected_fields", []),
                "status_code": bitable.get("status_code"),
            },
        ),
        HarnessCheckResult(
            key="llm_provider_configured",
            ok=bool(list(llm.get("providers") or [])),
            summary="LLM provider runtime config",
            details={"fallback_enabled": llm.get("fallback_enabled")},
        ),
        HarnessCheckResult(
            key="qa_recent_activity_visible",
            ok=bool(qa_total > 0 or traces),
            severity="warning",
            summary="Recent QA trace visibility",
            details={"total_requests": qa_total, "recent_trace_count": len(traces)},
        ),
        HarnessCheckResult(
            key="qa_fallback_rate_reasonable",
            ok=bool(
                qa_total == 0
                or (
                    retrieval_fallback <= qa_total
                    and answer_fallback <= qa_total
                )
            ),
            severity="warning",
            summary="QA fallback counters sanity",
            details={
                "total_requests": qa_total,
                "retrieval_fallback_requests": retrieval_fallback,
                "answer_fallback_requests": answer_fallback,
            },
        ),
        HarnessCheckResult(
            key="source_coverage_clean",
            ok=not source_issues,
            severity="warning",
            summary="Official source coverage diagnostics",
            details={"generated_count": warnings, "issue_count": len(source_issues)},
        ),
        HarnessCheckResult(
            key="strong_notification_ready",
            ok=bool(
                quality_governance.get("notification_policy", {}).get(
                    "ready_for_strong_notification"
                )
            ),
            summary="Strong notification policy readiness",
            details=quality_governance.get("notification_policy", {}),
        ),
        HarnessCheckResult(
            key="review_backlog_controlled",
            ok=int(quality_governance.get("review_over_72h_count") or 0) == 0,
            severity="warning",
            summary="Review backlog over 72h",
            details={
                "review_over_72h_count": int(quality_governance.get("review_over_72h_count") or 0),
                "review_queue_total": int(quality_governance.get("review_queue_total") or 0),
            },
        ),
        HarnessCheckResult(
            key="high_risk_single_source_visible",
            ok=int(quality_governance.get("single_source_high_impact_count") or 0) == 0,
            severity="warning",
            summary="Single-source high-impact events under review",
            details={
                "single_source_high_impact_count": int(
                    quality_governance.get("single_source_high_impact_count") or 0
                ),
            },
        ),
    ]

    if "lark" in probes:
        checks.append(
            HarnessCheckResult(
                key="lark_probe_ok",
                ok=bool(dict(probes["lark"]).get("ok")),
                summary="Lark live probe",
                details=dict(probes["lark"]),
            )
        )
    if "llm" in probes:
        checks.append(
            HarnessCheckResult(
                key="llm_probe_ok",
                ok=bool(dict(probes["llm"]).get("ok")),
                summary="LLM live probe",
                details=dict(probes["llm"]),
            )
        )
    return checks


def build_harness_snapshot(
    session: Session,
    *,
    trace_limit: int = 10,
    usage_days: int = 7,
    probe_lark: bool = False,
    probe_llm: bool = False,
) -> HarnessSnapshot:
    approval_readiness = enrich_approval_readiness_with_recent_activity(
        session,
        get_approval_readiness(),
    )
    lark_runtime = get_lark_runtime_status().to_dict()
    runtime_governance = get_lark_ingress_runtime_status()
    bitable = probe_bitable_schema()
    llm_resilience = get_llm_resilience_status().to_dict()
    qa_usage = _usage_summary_dict(get_qa_usage_summary(session, days=usage_days))
    try:
        recent_trace_window = list_recent_qa_traces_window(session, limit=max(1, trace_limit))
        recent_traces = [_model_like_dict(item) for item in recent_trace_window.traces]
        recent_traces_meta = _model_like_dict(recent_trace_window.meta)
    except Exception:  # pragma: no cover
        recent_traces = [
            _model_like_dict(item)
            for item in list_recent_qa_traces(
                session,
                limit=max(1, trace_limit),
            )
        ]
        recent_traces_meta = {
            "limit": max(1, trace_limit),
            "offset": 0,
            "scanned_rows": len(recent_traces),
            "max_scan_rows": len(recent_traces),
            "batch_size": len(recent_traces),
            "matched_count": len(recent_traces),
            "returned_count": len(recent_traces),
            "truncated": False,
        }
    manual_audit_summary = get_manual_operation_audit_summary(
        session,
        lookback_hours=24,
        top_n=10,
    ).to_dict()
    source_coverage = get_source_coverage_diagnostics(session).to_dict()
    policy_stats = get_policy_stats_snapshot(session, window_days=30).to_dict()
    quality_governance = build_quality_governance_snapshot(session).to_dict()
    probes: dict[str, Any] = {}
    if probe_lark:
        probes["lark"] = probe_lark_connection()
    if probe_llm:
        probes["llm"] = probe_llm_connection()

    snapshot = HarnessSnapshot(
        generated_at=datetime.now(UTC),
        health={"database": _database_health(session)},
        approval_readiness=approval_readiness,
        lark_runtime=lark_runtime,
        bitable=bitable,
        llm_resilience=llm_resilience,
        qa_usage=qa_usage,
        recent_traces=recent_traces,
        recent_traces_meta=recent_traces_meta,
        manual_audit_summary=manual_audit_summary,
        source_coverage=source_coverage,
        policy_stats=policy_stats,
        quality_governance=quality_governance,
        runtime_governance=runtime_governance,
        probes=probes,
    )
    snapshot.checks = _build_harness_checks(snapshot)
    return snapshot


__all__ = [
    "HarnessCheckResult",
    "HarnessSnapshot",
    "build_harness_snapshot",
]
