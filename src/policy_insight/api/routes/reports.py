from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from policy_insight.api.deps import OpsAccessDep, SessionDep
from policy_insight.domain.enums import ReportType
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.schemas.report import (
    ReportGenerateRequest,
    ReportGenerationResponse,
    ReportSnapshotListItemRead,
    ReportSnapshotRead,
)
from policy_insight.services.manual_audit_service import record_manual_operation
from policy_insight.services.report_service import (
    count_report_snapshots,
    generate_report_snapshot,
    get_latest_report_snapshot,
    get_report_snapshot,
    list_report_snapshots,
)

router = APIRouter(prefix="/reports")


@router.get("/", response_model=OffsetPageRead[ReportSnapshotListItemRead])
def list_reports(
    session: SessionDep,
    _access: OpsAccessDep,
    report_type: Annotated[ReportType | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[ReportSnapshotListItemRead]:
    return OffsetPageRead[ReportSnapshotListItemRead].model_validate(
        {
            "items": [
                ReportSnapshotListItemRead.model_validate(item.to_list_item_dict())
                for item in list_report_snapshots(
                    session,
                    report_type=report_type,
                    limit=limit,
                    offset=offset,
                )
            ],
            "total": count_report_snapshots(session, report_type=report_type),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/latest", response_model=ReportSnapshotRead)
def get_latest_report(
    session: SessionDep,
    _access: OpsAccessDep,
    report_type: Annotated[ReportType, Query()] = ReportType.DAILY,
) -> ReportSnapshotRead:
    return ReportSnapshotRead.model_validate(
        get_latest_report_snapshot(session, report_type=report_type).to_dict()
    )


@router.get("/{report_id}", response_model=ReportSnapshotRead)
def get_report(
    session: SessionDep,
    _access: OpsAccessDep,
    report_id: UUID,
) -> ReportSnapshotRead:
    return ReportSnapshotRead.model_validate(get_report_snapshot(session, report_id).to_dict())


@router.post("/generate", response_model=ReportGenerationResponse)
def generate_report(
    session: SessionDep,
    access: OpsAccessDep,
    payload: ReportGenerateRequest,
) -> ReportGenerationResponse:
    response = ReportGenerationResponse.model_validate(
        generate_report_snapshot(
            session,
            report_type=payload.report_type,
            window_end=payload.window_end,
            force=payload.force,
            generation_trigger=payload.generation_trigger,
        ).to_dict()
    )
    record_manual_operation(
        session,
        operation_type="reports.generate",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="report_snapshot",
        resource_id=response.report.id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response
