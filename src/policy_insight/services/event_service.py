from __future__ import annotations

from uuid import UUID

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from policy_insight.domain.enums import (
    CountryCode,
    EntityType,
    EventState,
    ImpactRating,
    PolicyType,
)
from policy_insight.models.content import CleanedArticle
from policy_insight.models.event import EventSource, KnowledgeBase, PolicyEvent
from policy_insight.models.ops import ApprovalTask, Notification, NotificationReceipt, UserFeedback
from policy_insight.models.source import Source
from policy_insight.schemas.event import (
    EventApprovalRead,
    EventDetailRead,
    EventFeedbackRead,
    EventListItem,
    EventNotificationRead,
    EventNotificationReceiptRead,
    EventProgressEdgeRead,
    EventProgressGraphRead,
    EventProgressMilestoneRead,
    EventProgressNodeRead,
    EventProgressSummaryRead,
    EventProgressTimelineItemRead,
    EventSourceRead,
)
from policy_insight.services.event_date_policy import event_display_date
from policy_insight.services.notification_service import notification_receipt_summary_payload
from policy_insight.services.state_transition_service import list_state_transitions


def _build_event_list_stmt(
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    policy_type: PolicyType | None = None,
    knowledge_conflict: bool | None = None,
):
    stmt = sa.select(PolicyEvent).where(PolicyEvent.deleted_at.is_(None))
    if state is not None:
        stmt = stmt.where(PolicyEvent.current_state == state)
    if country is not None:
        stmt = stmt.where(PolicyEvent.countries.overlap([country]))
    if impact_rating is not None:
        stmt = stmt.where(PolicyEvent.impact_rating == impact_rating)
    if policy_type is not None:
        stmt = stmt.where(PolicyEvent.policy_type == policy_type)
    if knowledge_conflict is not None:
        stmt = stmt.where(PolicyEvent.knowledge_conflict.is_(knowledge_conflict))
    return stmt


def _event_read_payload(event: PolicyEvent, *, detail: bool = False) -> dict:
    model_cls = EventDetailRead if detail else EventListItem
    payload = model_cls.model_validate(event).model_dump()
    display_date = event_display_date(event)
    payload["effective_date"] = display_date
    payload["display_date"] = display_date
    return payload


def list_events(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    policy_type: PolicyType | None = None,
    knowledge_conflict: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[EventListItem]:
    stmt = (
        _build_event_list_stmt(
            state=state,
            country=country,
            impact_rating=impact_rating,
            policy_type=policy_type,
            knowledge_conflict=knowledge_conflict,
        )
        .order_by(PolicyEvent.updated_at.desc(), PolicyEvent.created_at.desc())
        .limit(max(1, limit))
        .offset(max(0, offset))
    )

    return [EventListItem(**_event_read_payload(event)) for event in session.scalars(stmt).all()]


def count_events(
    session: Session,
    *,
    state: EventState | None = None,
    country: CountryCode | None = None,
    impact_rating: ImpactRating | None = None,
    policy_type: PolicyType | None = None,
    knowledge_conflict: bool | None = None,
) -> int:
    stmt = _build_event_list_stmt(
        state=state,
        country=country,
        impact_rating=impact_rating,
        policy_type=policy_type,
        knowledge_conflict=knowledge_conflict,
    ).with_only_columns(sa.func.count(PolicyEvent.id))
    return int(session.scalar(stmt) or 0)


def get_event(session: Session, event_id: UUID) -> EventDetailRead:
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    source_rows = session.execute(
        sa.select(
            Source.name,
            Source.base_url,
            EventSource.source_tier,
            EventSource.article_id,
            CleanedArticle.title,
            CleanedArticle.published_at,
            EventSource.added_at,
            EventSource.is_independent,
            EventSource.match_type,
        )
        .join(Source, Source.id == EventSource.source_id)
        .join(CleanedArticle, CleanedArticle.id == EventSource.article_id)
        .where(EventSource.event_id == event_id)
        .order_by(EventSource.added_at.desc())
    ).all()

    notification_rows = session.scalars(
        sa.select(Notification)
        .where(Notification.event_id == event_id)
        .order_by(Notification.created_at.desc())
    ).all()
    notification_receipt_rows = session.scalars(
        sa.select(NotificationReceipt)
        .where(NotificationReceipt.event_id == event_id)
        .order_by(
            NotificationReceipt.created_at.desc(),
            NotificationReceipt.updated_at.desc(),
        )
    ).all()
    feedback_rows = session.scalars(
        sa.select(UserFeedback)
        .where(UserFeedback.event_id == event_id)
        .order_by(UserFeedback.created_at.desc(), UserFeedback.id.desc())
    ).all()

    latest_approval = session.scalar(
        sa.select(ApprovalTask)
        .where(ApprovalTask.event_id == event_id)
        .order_by(ApprovalTask.created_at.desc())
        .limit(1)
    )

    payload = _event_read_payload(event, detail=True)
    payload["sources"] = [
        EventSourceRead(
            source_name=source_name,
            source_base_url=source_base_url,
            source_tier=source_tier,
            article_id=article_id,
            title=title,
            published_at=published_at,
            added_at=added_at,
            is_independent=is_independent,
            match_type=match_type,
        )
        for (
            source_name,
            source_base_url,
            source_tier,
            article_id,
            title,
            published_at,
            added_at,
            is_independent,
            match_type,
        ) in source_rows
    ]
    notification_summary_map = _notification_receipt_summary_map(session, list(notification_rows))
    payload["notifications"] = []
    for notification in notification_rows:
        summary = notification_summary_map.get(str(notification.id), {})
        payload["notifications"].append(
            EventNotificationRead.model_validate(
                {
                    **EventNotificationRead.model_validate(notification).model_dump(mode="json"),
                    "receipt_total_targets": int(summary.get("total_targets") or 0),
                    "receipt_received_count": int(summary.get("received_count") or 0),
                    "receipt_pending_count": int(summary.get("pending_count") or 0),
                    "receipt_fully_received": bool(summary.get("fully_received")),
                    "latest_received_at": summary.get("latest_received_at"),
                    "latest_received_by": summary.get("latest_received_by"),
                }
            )
        )
    payload["notification_receipts"] = [
        EventNotificationReceiptRead.model_validate(item) for item in notification_receipt_rows
    ]
    payload["feedbacks"] = [EventFeedbackRead.model_validate(item) for item in feedback_rows]
    payload["latest_approval"] = (
        EventApprovalRead.model_validate(latest_approval) if latest_approval is not None else None
    )
    return EventDetailRead(**payload)


def list_event_transitions(session: Session, event_id: UUID):
    event = session.get(PolicyEvent, event_id)
    if event is None or event.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    return list_state_transitions(
        session,
        entity_type=EntityType.EVENT,
        entity_id=event.id,
    )


def _state_phase(state: EventState | str | None) -> str:
    value = state.value if hasattr(state, "value") else str(state or "")
    if value in {
        EventState.PENDING_ANALYSIS.value,
        EventState.ANALYZING_T1.value,
        EventState.ANALYZING_T2.value,
    }:
        return "analysis"
    if value in {EventState.VALIDATING.value, EventState.VALIDATED.value}:
        return "validation"
    if value == EventState.NOTIFIED.value:
        return "notification"
    if value == EventState.CONFIRMED.value:
        return "confirmed"
    if value == EventState.NEEDS_REANALYSIS.value:
        return "reanalysis"
    if value == EventState.VALIDATION_FAILED.value:
        return "failed"
    if value == EventState.ERROR.value:
        return "error"
    return "unknown"


def _timeline_sort_key(item: EventProgressTimelineItemRead):
    occurred = item.occurred_at
    return (occurred, item.id)


def _feedback_title(feedback_type: str) -> str:
    mapping = {
        "accurate": "人工反馈：判断准确",
        "rating_too_high": "人工反馈：评级偏高",
        "rating_too_low": "人工反馈：评级偏低",
        "irrelevant": "人工反馈：事件不相关",
        "merge_error": "人工反馈：事件合并错误",
        "review_confirmed": "人工复核：确认事件",
        "review_rejected": "人工复核：驳回事件",
        "review_reanalysis_requested": "人工复核：要求重分析",
        "other": "人工反馈",
    }
    return mapping.get(feedback_type, "人工反馈")


def _enum_scalar(value):
    return value.value if hasattr(value, "value") else value


def _notification_receipt_summary_map(
    session: Session,
    notifications: list[object],
) -> dict[str, dict[str, object]]:
    summary_map: dict[str, dict[str, object]] = {}
    for notification in notifications:
        notification_id = getattr(notification, "id", None)
        if notification_id is None:
            continue
        summary_map[str(notification_id)] = notification_receipt_summary_payload(
            session,
            notification,
        )
    return summary_map


def get_event_progress_graph(session: Session, event_id: UUID) -> EventProgressGraphRead:
    event = get_event(session, event_id)
    event_model = session.get(PolicyEvent, event_id)
    if event_model is None or event_model.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    transitions = list_event_transitions(session, event_id)
    approval_rows = session.scalars(
        sa.select(ApprovalTask)
        .where(ApprovalTask.event_id == event_id)
        .order_by(ApprovalTask.created_at.asc(), ApprovalTask.updated_at.asc())
    ).all()
    receipt_rows = session.scalars(
        sa.select(NotificationReceipt)
        .where(NotificationReceipt.event_id == event_id)
        .order_by(NotificationReceipt.created_at.asc(), NotificationReceipt.updated_at.asc())
    ).all()
    notification_summary_map = _notification_receipt_summary_map(session, list(event.notifications))
    knowledge_rows = session.scalars(
        sa.select(KnowledgeBase)
        .where(KnowledgeBase.source_event_id == event_id)
        .order_by(KnowledgeBase.created_at.asc(), KnowledgeBase.updated_at.asc())
    ).all()

    timeline: list[EventProgressTimelineItemRead] = []
    nodes: list[EventProgressNodeRead] = []
    edges: list[EventProgressEdgeRead] = []
    milestones: list[EventProgressMilestoneRead] = []

    root_node_id = f"event:{event.id}"
    nodes.append(
        EventProgressNodeRead(
            id=root_node_id,
            node_type="event",
            label=event.summary_zh or event.summary_en or str(event.id),
            status=event.current_state.value,
            occurred_at=event.first_seen_at or event.created_at,
            data={
                "countries": [item.value for item in event.countries],
                "policy_type": event.policy_type.value if event.policy_type else None,
                "impact_rating": event.impact_rating.value if event.impact_rating else None,
                "display_date": event.display_date.isoformat() if event.display_date else None,
                "issuing_body": event.issuing_body,
            },
        )
    )

    timeline.append(
        EventProgressTimelineItemRead(
            id=f"event-created:{event.id}",
            item_type="event",
            title="事件创建",
            occurred_at=event.first_seen_at or event.created_at,
            status=event.current_state.value,
            actor="system",
            detail=event.summary_zh or event.summary_en,
            data={
                "revision_no": event.revision_no,
                "display_date": event.display_date.isoformat() if event.display_date else None,
            },
        )
    )

    for source in event.sources:
        node_id = f"source:{source.article_id}"
        occurred_at = source.published_at or source.added_at
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="source_article",
                label=source.title or source.source_name,
                status=source.match_type.value,
                occurred_at=occurred_at,
                data={
                    "source_name": source.source_name,
                    "source_base_url": source.source_base_url,
                    "source_tier": source.source_tier.value,
                    "is_independent": source.is_independent,
                    "added_at": source.added_at.isoformat(),
                    "published_at": source.published_at.isoformat()
                    if source.published_at
                    else None,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=node_id,
                target=root_node_id,
                edge_type="supports",
                label=source.match_type.value,
                occurred_at=source.added_at,
                data={"independent": source.is_independent},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"source:{source.article_id}",
                item_type="source",
                title=f"新增来源：{source.source_name}",
                occurred_at=source.added_at,
                status=source.source_tier.value,
                actor="normalizer",
                detail=source.title,
                data={
                    "article_id": str(source.article_id),
                    "match_type": source.match_type.value,
                    "published_at": source.published_at.isoformat()
                    if source.published_at
                    else None,
                    "source_base_url": source.source_base_url,
                },
            )
        )

    for transition in reversed(transitions):
        node_id = f"transition:{transition.id}"
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="state_transition",
                label=f"{transition.from_state or 'start'} → {transition.to_state}",
                status=transition.to_state,
                occurred_at=transition.created_at,
                data={
                    "triggered_by": transition.triggered_by,
                    "reason": transition.reason,
                    "metadata": transition.metadata_,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=node_id,
                edge_type="state_transition",
                label=transition.to_state,
                occurred_at=transition.created_at,
                data={"from_state": transition.from_state, "to_state": transition.to_state},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"transition:{transition.id}",
                item_type="transition",
                title=f"状态变更：{transition.to_state}",
                occurred_at=transition.created_at,
                status=transition.to_state,
                actor=transition.triggered_by,
                detail=transition.reason,
                data={
                    "from_state": transition.from_state,
                    "to_state": transition.to_state,
                    "metadata": transition.metadata_,
                },
            )
        )

    for notification in event.notifications:
        receipt_summary = notification_summary_map.get(str(notification.id), {})
        node_id = f"notification:{notification.id}"
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="notification",
                label=f"通知：{notification.notification_type.value}",
                status=notification.send_status.value,
                occurred_at=notification.sent_at or notification.created_at,
                data={
                    "channel": notification.channel,
                    "target_user_ids": list(notification.target_user_ids),
                    "sent_at": notification.sent_at.isoformat() if notification.sent_at else None,
                    "receipt_received_count": int(receipt_summary.get("received_count") or 0),
                    "receipt_pending_count": int(receipt_summary.get("pending_count") or 0),
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=node_id,
                edge_type="notification",
                label=notification.notification_type.value,
                occurred_at=notification.sent_at or notification.created_at,
                data={"send_status": notification.send_status.value},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"notification:{notification.id}",
                item_type="notification",
                title=f"通知发送：{notification.notification_type.value}",
                occurred_at=notification.sent_at or notification.created_at,
                status=notification.send_status.value,
                actor=notification.channel,
                detail=",".join(notification.target_user_ids)
                if notification.target_user_ids
                else None,
                data={
                    "channel": notification.channel,
                    "target_user_ids": list(notification.target_user_ids),
                    "receipt_received_count": int(receipt_summary.get("received_count") or 0),
                    "receipt_pending_count": int(receipt_summary.get("pending_count") or 0),
                },
            )
        )

    for receipt in receipt_rows:
        occurred_at = (
            receipt.received_at or receipt.delivered_at or receipt.updated_at or receipt.created_at
        )
        node_id = f"notification-receipt:{receipt.id}"
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="notification_receipt",
                label=f"通知签收：{receipt.target_id}",
                status=_enum_scalar(receipt.status),
                occurred_at=occurred_at,
                data={
                    "notification_id": str(receipt.notification_id),
                    "target_id": receipt.target_id,
                    "target_type": receipt.target_type,
                    "message_id": receipt.message_id,
                    "received_by": receipt.received_by,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=f"notification:{receipt.notification_id}",
                target=node_id,
                edge_type="notification_receipt",
                label=_enum_scalar(receipt.status),
                occurred_at=occurred_at,
                data={"target_id": receipt.target_id},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"notification-receipt:{receipt.id}",
                item_type="notification_receipt",
                title="通知已确认收到"
                if _enum_scalar(receipt.status) == "received"
                else "通知待确认收到",
                occurred_at=occurred_at,
                status=_enum_scalar(receipt.status),
                actor=receipt.received_by or receipt.target_id,
                detail=receipt.target_id,
                data={
                    "notification_id": str(receipt.notification_id),
                    "target_id": receipt.target_id,
                    "target_type": receipt.target_type,
                    "message_id": receipt.message_id,
                },
            )
        )

    for approval in approval_rows:
        node_id = f"approval:{approval.id}"
        decision_at = (
            approval.approved_at
            or approval.rejected_at
            or approval.updated_at
            or approval.created_at
        )
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="approval",
                label="审批任务",
                status=approval.status.value,
                occurred_at=decision_at,
                data={
                    "requested_to": list(approval.requested_to or []),
                    "approved_by": approval.approved_by,
                    "rejected_by": approval.rejected_by,
                    "approval_code": approval.lark_approval_code,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=node_id,
                edge_type="approval",
                label=approval.status.value,
                occurred_at=decision_at,
                data={"requested_to": list(approval.requested_to or [])},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"approval:{approval.id}",
                item_type="approval",
                title=f"审批：{approval.status.value}",
                occurred_at=decision_at,
                status=approval.status.value,
                actor=approval.approved_by or approval.rejected_by,
                detail=",".join(approval.requested_to or []) or None,
                data={
                    "requested_to": list(approval.requested_to or []),
                    "lark_approval_code": approval.lark_approval_code,
                },
            )
        )

    for feedback in event.feedbacks:
        node_id = f"feedback:{feedback.id}"
        occurred_at = feedback.reviewed_at or feedback.created_at
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="feedback",
                label=_feedback_title(feedback.feedback_type.value),
                status=feedback.review_status or feedback.feedback_type.value,
                occurred_at=occurred_at,
                data={
                    "feedback_source": feedback.feedback_source,
                    "feedback_channel": feedback.feedback_channel,
                    "supersedes_ai": feedback.supersedes_ai,
                    "metadata": feedback.metadata,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=node_id,
                edge_type="feedback",
                label=feedback.feedback_type.value,
                occurred_at=occurred_at,
                data={"supersedes_ai": feedback.supersedes_ai},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"feedback:{feedback.id}",
                item_type="feedback",
                title=_feedback_title(feedback.feedback_type.value),
                occurred_at=occurred_at,
                status=feedback.review_status or feedback.feedback_type.value,
                actor=feedback.feedback_by,
                detail=feedback.notes,
                data={
                    "feedback_source": feedback.feedback_source,
                    "feedback_channel": feedback.feedback_channel,
                    "metadata": feedback.metadata,
                },
            )
        )

    unresolved_conflict_count = 0
    conflict_topics: list[str] = []
    conflict_detail = (
        dict(event.knowledge_conflict_detail)
        if isinstance(event.knowledge_conflict_detail, dict)
        else {}
    )
    conflicts = conflict_detail.get("conflicts")
    if isinstance(conflicts, list):
        unresolved_conflict_count = len(conflicts)
        conflict_topics = [
            str(item.get("topic"))
            for item in conflicts
            if isinstance(item, dict) and item.get("topic")
        ]

    for knowledge in knowledge_rows:
        node_id = f"knowledge:{knowledge.id}"
        occurred_at = knowledge.updated_at or knowledge.created_at
        nodes.append(
            EventProgressNodeRead(
                id=node_id,
                node_type="knowledge",
                label=f"知识项：{knowledge.topic}",
                status="confirmed" if knowledge.is_confirmed else "draft",
                occurred_at=occurred_at,
                data={
                    "country": knowledge.country.value if knowledge.country else None,
                    "topic": knowledge.topic,
                    "current_value": knowledge.current_value,
                    "value_type": _enum_scalar(knowledge.value_type),
                    "effective_date": knowledge.effective_date.isoformat()
                    if knowledge.effective_date
                    else None,
                    "previous_value": knowledge.previous_value,
                },
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=node_id,
                edge_type="knowledge_update",
                label=knowledge.topic,
                occurred_at=occurred_at,
                data={"confirmed": knowledge.is_confirmed},
            )
        )
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"knowledge:{knowledge.id}",
                item_type="knowledge",
                title=f"知识库同步：{knowledge.topic}",
                occurred_at=occurred_at,
                status="confirmed" if knowledge.is_confirmed else "draft",
                actor=knowledge.confirmed_by,
                detail=knowledge.current_value,
                data={
                    "country": knowledge.country.value if knowledge.country else None,
                    "value_type": _enum_scalar(knowledge.value_type),
                    "effective_date": knowledge.effective_date.isoformat()
                    if knowledge.effective_date
                    else None,
                },
            )
        )

    if event.knowledge_conflict:
        timeline.append(
            EventProgressTimelineItemRead(
                id=f"knowledge-conflict:{event.id}",
                item_type="knowledge_conflict",
                title="知识冲突待处理",
                occurred_at=event.updated_at,
                status="open",
                actor="system",
                detail="; ".join(conflict_topics) if conflict_topics else None,
                data={"conflict_count": unresolved_conflict_count, "topics": conflict_topics},
            )
        )
        nodes.append(
            EventProgressNodeRead(
                id=f"knowledge-conflict:{event.id}",
                node_type="knowledge_conflict",
                label="知识冲突",
                status="open",
                occurred_at=event.updated_at,
                data={"conflict_count": unresolved_conflict_count, "topics": conflict_topics},
            )
        )
        edges.append(
            EventProgressEdgeRead(
                source=root_node_id,
                target=f"knowledge-conflict:{event.id}",
                edge_type="knowledge_conflict",
                label="conflict",
                occurred_at=event.updated_at,
                data={"conflict_count": unresolved_conflict_count},
            )
        )

    timeline.sort(key=_timeline_sort_key)
    latest_activity_at = (
        timeline[-1].occurred_at if timeline else (event.updated_at or event.created_at)
    )
    started_at = timeline[0].occurred_at if timeline else (event.first_seen_at or event.created_at)
    duration_hours = None
    if started_at is not None and latest_activity_at is not None:
        duration_hours = round(
            max(0.0, (latest_activity_at - started_at).total_seconds() / 3600.0),
            2,
        )

    transition_states = {item.to_state for item in transitions}
    current_state_value = event.current_state.value
    milestones = [
        EventProgressMilestoneRead(
            key="event_created",
            label="事件创建",
            status="done",
            reached_at=event.first_seen_at or event.created_at,
            detail=event.summary_zh or event.summary_en,
            related_node_id=root_node_id,
        ),
        EventProgressMilestoneRead(
            key="analysis_completed",
            label="事件分析",
            status="done"
            if transition_states.intersection(
                {
                    EventState.VALIDATING.value,
                    EventState.VALIDATED.value,
                    EventState.NOTIFIED.value,
                    EventState.CONFIRMED.value,
                    EventState.NEEDS_REANALYSIS.value,
                    EventState.VALIDATION_FAILED.value,
                }
            )
            or current_state_value
            in {
                EventState.VALIDATING.value,
                EventState.VALIDATED.value,
                EventState.NOTIFIED.value,
                EventState.CONFIRMED.value,
                EventState.NEEDS_REANALYSIS.value,
                EventState.VALIDATION_FAILED.value,
            }
            else "pending",
            reached_at=next(
                (
                    item.created_at
                    for item in reversed(transitions)
                    if item.to_state
                    in {
                        EventState.VALIDATING.value,
                        EventState.VALIDATED.value,
                        EventState.NOTIFIED.value,
                        EventState.CONFIRMED.value,
                        EventState.NEEDS_REANALYSIS.value,
                        EventState.VALIDATION_FAILED.value,
                    }
                ),
                None,
            ),
        ),
        EventProgressMilestoneRead(
            key="validated",
            label="校验完成",
            status="done"
            if current_state_value
            in {
                EventState.VALIDATED.value,
                EventState.NOTIFIED.value,
                EventState.CONFIRMED.value,
            }
            else "blocked"
            if current_state_value == EventState.VALIDATION_FAILED.value
            else "pending",
            reached_at=next(
                (
                    item.created_at
                    for item in reversed(transitions)
                    if item.to_state == EventState.VALIDATED.value
                ),
                None,
            ),
        ),
        EventProgressMilestoneRead(
            key="notified",
            label="业务通知",
            status="done" if event.notifications else "pending",
            reached_at=next(
                (item.sent_at or item.created_at for item in event.notifications), None
            ),
        ),
        EventProgressMilestoneRead(
            key="confirmed",
            label="人工确认",
            status="done" if current_state_value == EventState.CONFIRMED.value else "pending",
            reached_at=next(
                (
                    item.created_at
                    for item in reversed(transitions)
                    if item.to_state == EventState.CONFIRMED.value
                ),
                None,
            ),
        ),
    ]
    if event.knowledge_conflict or knowledge_rows:
        milestones.append(
            EventProgressMilestoneRead(
                key="knowledge_sync",
                label="知识库同步",
                status="blocked" if event.knowledge_conflict else "done",
                reached_at=next(
                    (row.updated_at or row.created_at for row in knowledge_rows),
                    event.updated_at if event.knowledge_conflict else None,
                ),
                detail=f"冲突 {unresolved_conflict_count} 项" if event.knowledge_conflict else None,
            )
        )

    summary = EventProgressSummaryRead(
        event_id=event.id,
        current_state=event.current_state,
        current_phase=_state_phase(event.current_state),
        display_date=event.display_date,
        started_at=started_at,
        latest_activity_at=latest_activity_at,
        duration_hours=duration_hours,
        source_count=len(event.sources),
        transition_count=len(transitions),
        notification_count=len(event.notifications),
        notification_receipt_count=len(receipt_rows),
        notification_receipt_pending_count=len(
            [row for row in receipt_rows if _enum_scalar(row.status) == "pending"]
        ),
        approval_count=len(approval_rows),
        feedback_count=len(event.feedbacks),
        knowledge_entry_count=len(knowledge_rows),
        unresolved_conflict_count=unresolved_conflict_count,
    )

    return EventProgressGraphRead(
        event=event,
        summary=summary,
        milestones=milestones,
        timeline=timeline,
        nodes=nodes,
        edges=edges,
    )
