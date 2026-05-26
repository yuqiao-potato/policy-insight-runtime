from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from policy_insight.models.ops import ManualOperationAudit


@dataclass(slots=True)
class ManualAuditOperationSummary:
    operation_type: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ManualAuditOperatorSummary:
    operator_id: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ManualAuditAuthModeSummary:
    auth_mode: str
    count: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class ManualAuditSummary:
    lookback_hours: int
    window_start: datetime
    as_of: datetime
    total_count: int
    unique_operator_count: int
    success_count: int
    failed_count: int
    by_operation: list[ManualAuditOperationSummary]
    by_operator: list[ManualAuditOperatorSummary]
    by_auth_mode: list[ManualAuditAuthModeSummary]

    def to_dict(self) -> dict[str, object]:
        return {
            "lookback_hours": self.lookback_hours,
            "window_start": self.window_start,
            "as_of": self.as_of,
            "total_count": self.total_count,
            "unique_operator_count": self.unique_operator_count,
            "success_count": self.success_count,
            "failed_count": self.failed_count,
            "by_operation": [item.to_dict() for item in self.by_operation],
            "by_operator": [item.to_dict() for item in self.by_operator],
            "by_auth_mode": [item.to_dict() for item in self.by_auth_mode],
        }


def record_manual_operation(
    session: Session,
    *,
    operation_type: str,
    operator_id: str,
    auth_mode: str = "open",
    resource_type: str | None = None,
    resource_id: UUID | None = None,
    result_status: str = "succeeded",
    payload_snapshot: dict | None = None,
    result_summary: dict | None = None,
) -> ManualOperationAudit:
    audit = ManualOperationAudit(
        operation_type=operation_type,
        resource_type=resource_type,
        resource_id=resource_id,
        operator_id=operator_id,
        auth_mode=auth_mode,
        result_status=result_status,
        payload_snapshot=dict(payload_snapshot or {}),
        result_summary=dict(result_summary or {}),
    )
    session.add(audit)
    session.flush()
    return audit


def list_manual_operation_audits(
    session: Session,
    *,
    operation_type: str | None = None,
    operator_id: str | None = None,
    auth_mode: str | None = None,
    resource_type: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[ManualOperationAudit]:
    stmt = sa.select(ManualOperationAudit)
    if operation_type is not None:
        stmt = stmt.where(ManualOperationAudit.operation_type == operation_type)
    if operator_id is not None:
        stmt = stmt.where(ManualOperationAudit.operator_id == operator_id)
    if auth_mode is not None:
        stmt = stmt.where(ManualOperationAudit.auth_mode == auth_mode)
    if resource_type is not None:
        stmt = stmt.where(ManualOperationAudit.resource_type == resource_type)
    stmt = (
        stmt.order_by(ManualOperationAudit.created_at.desc(), ManualOperationAudit.id.desc())
        .limit(max(1, limit))
        .offset(max(0, offset))
    )
    return list(session.scalars(stmt).all())


def count_manual_operation_audits(
    session: Session,
    *,
    operation_type: str | None = None,
    operator_id: str | None = None,
    auth_mode: str | None = None,
    resource_type: str | None = None,
) -> int:
    stmt = sa.select(ManualOperationAudit)
    if operation_type is not None:
        stmt = stmt.where(ManualOperationAudit.operation_type == operation_type)
    if operator_id is not None:
        stmt = stmt.where(ManualOperationAudit.operator_id == operator_id)
    if auth_mode is not None:
        stmt = stmt.where(ManualOperationAudit.auth_mode == auth_mode)
    if resource_type is not None:
        stmt = stmt.where(ManualOperationAudit.resource_type == resource_type)
    stmt = stmt.with_only_columns(sa.func.count(ManualOperationAudit.id)).order_by(None)
    return int(session.scalar(stmt) or 0)


def get_manual_operation_audit_summary(
    session: Session,
    *,
    lookback_hours: int = 24,
    operation_type: str | None = None,
    operator_id: str | None = None,
    auth_mode: str | None = None,
    resource_type: str | None = None,
    top_n: int = 10,
) -> ManualAuditSummary:
    as_of = datetime.now(UTC)
    window_start = as_of - timedelta(hours=max(1, lookback_hours))
    stmt = sa.select(ManualOperationAudit).where(ManualOperationAudit.created_at >= window_start)
    if operation_type is not None:
        stmt = stmt.where(ManualOperationAudit.operation_type == operation_type)
    if operator_id is not None:
        stmt = stmt.where(ManualOperationAudit.operator_id == operator_id)
    if auth_mode is not None:
        stmt = stmt.where(ManualOperationAudit.auth_mode == auth_mode)
    if resource_type is not None:
        stmt = stmt.where(ManualOperationAudit.resource_type == resource_type)
    rows = list(session.scalars(stmt.order_by(ManualOperationAudit.created_at.desc())).all())

    operation_counts: dict[str, int] = {}
    operator_counts: dict[str, int] = {}
    auth_mode_counts: dict[str, int] = {}
    success_count = 0
    failed_count = 0
    for row in rows:
        operation_counts[row.operation_type] = operation_counts.get(row.operation_type, 0) + 1
        operator_counts[row.operator_id] = operator_counts.get(row.operator_id, 0) + 1
        auth_mode_counts[row.auth_mode] = auth_mode_counts.get(row.auth_mode, 0) + 1
        if row.result_status == "succeeded":
            success_count += 1
        else:
            failed_count += 1

    top_operations = sorted(
        operation_counts.items(),
        key=lambda item: (-item[1], item[0]),
    )[:top_n]
    top_operators = sorted(
        operator_counts.items(),
        key=lambda item: (-item[1], item[0]),
    )[:top_n]
    auth_mode_breakdown = sorted(
        auth_mode_counts.items(),
        key=lambda item: (-item[1], item[0]),
    )

    return ManualAuditSummary(
        lookback_hours=max(1, lookback_hours),
        window_start=window_start,
        as_of=as_of,
        total_count=len(rows),
        unique_operator_count=len(operator_counts),
        success_count=success_count,
        failed_count=failed_count,
        by_operation=[
            ManualAuditOperationSummary(operation_type=name, count=count)
            for name, count in top_operations
        ],
        by_operator=[
            ManualAuditOperatorSummary(operator_id=name, count=count)
            for name, count in top_operators
        ],
        by_auth_mode=[
            ManualAuditAuthModeSummary(auth_mode=name, count=count)
            for name, count in auth_mode_breakdown
        ],
    )


__all__ = [
    "ManualAuditSummary",
    "count_manual_operation_audits",
    "get_manual_operation_audit_summary",
    "list_manual_operation_audits",
    "record_manual_operation",
]
