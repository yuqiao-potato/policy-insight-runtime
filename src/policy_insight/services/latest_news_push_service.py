from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from policy_insight.cli import (
    build_daily_briefing_from_latest_items,
    build_latest_news_card,
    find_latest_news_items,
)
from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger
from policy_insight.domain.enums import CountryCode
from policy_insight.integrations.lark import LarkClient
from policy_insight.integrations.lark_delivery import (
    deliver_lark_card_to_targets,
    notification_delivery_targets,
)
from policy_insight.services.source_diagnostics_service import get_source_coverage_diagnostics

logger = get_logger(__name__)


@dataclass(slots=True)
class LatestNewsPushResult:
    sent: bool
    chat_id: str | None
    item_count: int
    message_id: str | None
    request_id: str | None
    status_code: int | None
    target_ids: list[str]
    response_refs: list[str]
    deliveries: list[dict[str, Any]]
    generated_at: str
    items: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sent": self.sent,
            "chat_id": self.chat_id,
            "item_count": self.item_count,
            "message_id": self.message_id,
            "request_id": self.request_id,
            "status_code": self.status_code,
            "target_ids": list(self.target_ids),
            "response_refs": list(self.response_refs),
            "deliveries": list(self.deliveries),
            "generated_at": self.generated_at,
            "items": list(self.items),
        }


def _default_latest_news_targets() -> list[str]:
    settings = get_settings()
    target_groups = (
        getattr(settings, "latest_news_group_targets", []),
        getattr(settings, "latest_news_private_targets", []),
    )
    seen: set[str] = set()
    merged: list[str] = []
    for targets in target_groups:
        for target in list(targets or []):
            normalized = str(target).strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            merged.append(normalized)
    return merged


def send_latest_news_push(
    session: Session,
    *,
    countries: list[CountryCode] | None = None,
    scan_limit: int = 500,
    chat_id: str | None = None,
) -> LatestNewsPushResult:
    items = find_latest_news_items(
        session,
        countries=countries,
        scan_limit=scan_limit,
        total_scan_limit=scan_limit,
    )
    resolved_target_ids = [chat_id] if chat_id else _default_latest_news_targets()
    if not resolved_target_ids:
        raise ValueError("No Lark target provided and no notification targets configured")

    generated_at = datetime.now(UTC)
    if not items:
        logger.info(
            "latest_news.daily_push.skipped_empty",
            target_ids=resolved_target_ids,
        )
        return LatestNewsPushResult(
            sent=False,
            chat_id=None,
            item_count=0,
            message_id=None,
            request_id=None,
            status_code=None,
            target_ids=list(resolved_target_ids),
            response_refs=[],
            deliveries=[],
            generated_at=generated_at.isoformat(),
            items=[],
        )

    source_coverage = get_source_coverage_diagnostics(session)
    briefing = build_daily_briefing_from_latest_items(
        items=items,
        coverage_rows=list(source_coverage.countries),
        settings=get_settings(),
    )

    deliveries = deliver_lark_card_to_targets(
        card=build_latest_news_card(briefing, generated_at=generated_at),
        targets=notification_delivery_targets(resolved_target_ids),
        client=LarkClient(),
    )
    primary_delivery = deliveries[0] if deliveries else {}
    primary_chat_id = next(
        (
            str(item.get("target_id") or "")
            for item in deliveries
            if str(item.get("receive_id_type") or "") == "chat_id"
        ),
        None,
    )
    logger.info(
        "latest_news.daily_push.sent",
        target_ids=resolved_target_ids,
        item_count=len(items),
        message_id=primary_delivery.get("message_id"),
    )
    return LatestNewsPushResult(
        sent=True,
        chat_id=primary_chat_id,
        item_count=len(items),
        message_id=(
            str(primary_delivery.get("message_id"))
            if primary_delivery.get("message_id") is not None
            else None
        ),
        request_id=(
            str(primary_delivery.get("request_id"))
            if primary_delivery.get("request_id") is not None
            else None
        ),
        status_code=(
            int(primary_delivery.get("status_code"))
            if primary_delivery.get("status_code") is not None
            else None
        ),
        target_ids=list(resolved_target_ids),
        response_refs=[
            str(item.get("message_id") or item.get("target_id") or "")
            for item in deliveries
            if str(item.get("message_id") or item.get("target_id") or "").strip()
        ],
        deliveries=list(deliveries),
        generated_at=generated_at.isoformat(),
        items=[item.to_dict() for item in items],
    )
