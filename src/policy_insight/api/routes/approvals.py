from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, status

from policy_insight.api.deps import ReviewAccessDep, SessionDep
from policy_insight.domain.enums import ApprovalStatus, EventState, ImpactRating
from policy_insight.schemas.approval import (
    ApprovalCreate,
    ApprovalHistorySummaryRead,
    ApprovalOpsProcessRead,
    ApprovalRead,
    ApprovalRecordRead,
)
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.services.approval_service import (
    _resolve_approval_mode,
    apply_approval_callback,
    count_approval_records,
    get_approval_history_summary,
    get_approval_task,
    list_approval_records,
    list_approvals_for_event,
    parse_lark_approval_callback_envelope,
    process_pending_approval_tasks,
    redeliver_lark_card_approval,
    request_event_approval,
    sync_lark_approval_callback,
    try_parse_manual_approval_callback,
)
from policy_insight.services.manual_audit_service import record_manual_operation

router = APIRouter()


def _serialize_approval_read(task, *, approval_mode: str | None = None) -> ApprovalRead:
    payload = ApprovalRead.model_validate(task).model_dump(mode="json")
    payload["approval_mode"] = approval_mode or payload.get("approval_mode")
    return ApprovalRead.model_validate(payload)


@router.get("/approvals", response_model=OffsetPageRead[ApprovalRecordRead])
def list_approval_history(
    session: SessionDep,
    _access: ReviewAccessDep,
    event_id: Annotated[UUID | None, Query()] = None,
    notification_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[ApprovalStatus | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    current_state: Annotated[EventState | None, Query()] = None,
    approval_mode: Annotated[
        Literal["mock", "lark", "lark_card", "pending_delivery"] | None,
        Query(),
    ] = None,
    requested_to: Annotated[str | None, Query()] = None,
    operator: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort_by: Annotated[
        Literal["created_at", "updated_at", "approved_at", "rejected_at", "summary_zh"],
        Query(),
    ] = "created_at",
    sort_order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> OffsetPageRead[ApprovalRecordRead]:
    normalized_impact_rating = impact_rating.value if impact_rating is not None else None
    normalized_current_state = current_state.value if current_state is not None else None
    return OffsetPageRead[ApprovalRecordRead].model_validate(
        {
            "items": [
                ApprovalRecordRead.model_validate(item.to_dict())
                for item in list_approval_records(
                    session,
                    event_id=event_id,
                    notification_id=notification_id,
                    status=status,
                    impact_rating=normalized_impact_rating,
                    current_state=normalized_current_state,
                    approval_mode=approval_mode,
                    requested_to=requested_to,
                    operator=operator,
                    limit=limit,
                    offset=offset,
                    sort_by=sort_by,
                    sort_order=sort_order,
                )
            ],
            "total": count_approval_records(
                session,
                event_id=event_id,
                notification_id=notification_id,
                status=status,
                impact_rating=normalized_impact_rating,
                current_state=normalized_current_state,
                approval_mode=approval_mode,
                requested_to=requested_to,
                operator=operator,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/approvals/summary", response_model=ApprovalHistorySummaryRead)
def get_approval_summary(
    session: SessionDep,
    _access: ReviewAccessDep,
    event_id: Annotated[UUID | None, Query()] = None,
    notification_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[ApprovalStatus | None, Query()] = None,
    impact_rating: Annotated[ImpactRating | None, Query()] = None,
    current_state: Annotated[EventState | None, Query()] = None,
    approval_mode: Annotated[
        Literal["mock", "lark", "lark_card", "pending_delivery"] | None,
        Query(),
    ] = None,
    requested_to: Annotated[str | None, Query()] = None,
    operator: Annotated[str | None, Query()] = None,
    lookback_hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    top_n: Annotated[int, Query(ge=1, le=50)] = 10,
) -> ApprovalHistorySummaryRead:
    return ApprovalHistorySummaryRead.model_validate(
        get_approval_history_summary(
            session,
            event_id=event_id,
            notification_id=notification_id,
            status=status,
            impact_rating=impact_rating.value if impact_rating is not None else None,
            current_state=current_state.value if current_state is not None else None,
            approval_mode=approval_mode,
            requested_to=requested_to,
            operator=operator,
            lookback_hours=lookback_hours,
            top_n=top_n,
        ).to_dict()
    )


@router.get("/events/{event_id}/approvals", response_model=list[ApprovalRead])
def list_event_approvals(
    session: SessionDep,
    _access: ReviewAccessDep,
    event_id: UUID,
) -> list[ApprovalRead]:
    return [
        _serialize_approval_read(
            item,
            approval_mode=_resolve_approval_mode(item),
        )
        for item in list_approvals_for_event(session, event_id)
    ]


@router.post(
    "/events/{event_id}/approvals",
    response_model=ApprovalRead,
    status_code=status.HTTP_201_CREATED,
)
def create_event_approval(
    session: SessionDep,
    access: ReviewAccessDep,
    event_id: UUID,
    payload: ApprovalCreate,
) -> ApprovalRead:
    result = request_event_approval(session, event_id, requested_to=payload.requested_to)
    response = _serialize_approval_read(
        get_approval_task(session, UUID(result.approval_task_id)),
        approval_mode=result.approval_mode,
    )
    record_manual_operation(
        session,
        operation_type="approvals.create",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="approval_task",
        resource_id=response.id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post(
    "/approvals/{approval_task_id}/resend-card",
    response_model=ApprovalRead,
)
def resend_approval_card(
    session: SessionDep,
    access: ReviewAccessDep,
    approval_task_id: UUID,
    payload: ApprovalCreate,
) -> ApprovalRead:
    approval_task = redeliver_lark_card_approval(
        session,
        approval_task_id,
        requested_to=payload.requested_to,
    )
    response = _serialize_approval_read(approval_task, approval_mode="lark_card")
    record_manual_operation(
        session,
        operation_type="approvals.resend_card",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="approval_task",
        resource_id=response.id,
        payload_snapshot=payload.model_dump(mode="json"),
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/approvals/process-pending", response_model=ApprovalOpsProcessRead)
def process_pending_approvals(
    session: SessionDep,
    access: ReviewAccessDep,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> ApprovalOpsProcessRead:
    response = ApprovalOpsProcessRead.model_validate(
        process_pending_approval_tasks(session, limit=limit).to_dict()
    )
    record_manual_operation(
        session,
        operation_type="approvals.process_pending",
        operator_id=access.operator_id,
        auth_mode=access.auth_mode,
        resource_type="approval_task",
        payload_snapshot={"limit": limit},
        result_summary=response.model_dump(mode="json"),
    )
    session.commit()
    return response


@router.post("/approvals/{approval_task_id}/callback", response_model=ApprovalRead | dict[str, str])
async def handle_approval_callback(
    session: SessionDep,
    approval_task_id: UUID,
    request: Request,
) -> ApprovalRead | dict[str, str]:
    raw_body = await request.body()
    manual_payload = try_parse_manual_approval_callback(raw_body)
    if manual_payload is not None:
        approval_task = apply_approval_callback(session, approval_task_id, manual_payload)
        return _serialize_approval_read(
            approval_task,
            approval_mode=_resolve_approval_mode(approval_task),
        )

    envelope = parse_lark_approval_callback_envelope(
        raw_body=raw_body,
        headers=dict(request.headers),
    )
    if envelope.is_url_verification and envelope.challenge is not None:
        return {"challenge": envelope.challenge}
    approval_task = sync_lark_approval_callback(
        session,
        approval_task_id,
        payload=envelope.payload,
    )
    return _serialize_approval_read(
        approval_task,
        approval_mode=_resolve_approval_mode(approval_task),
    )
