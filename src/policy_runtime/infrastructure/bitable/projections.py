from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any


def build_technical_sync_record(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "事件ID": _text(event.get("event_id")),
        "当前状态": _text(event.get("current_state")),
        "影响等级": _text(event.get("impact_rating")),
        "校验状态": _text(event.get("validation_status")),
        "通知状态": _text(event.get("notification_status")),
        "签收状态": _text(event.get("receipt_status")),
        "已签收人数": _int(event.get("receipt_received_count")),
        "待签收人数": _int(event.get("receipt_pending_count")),
        "更新时间": event.get("updated_at"),
    }


def build_operator_event_board_record(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "事件ID": _text(event.get("event_id")),
        "事件标题": _text(event.get("event_title")),
        "国家/地区": _text(event.get("country")),
        "政策类型": _text(event.get("policy_type")),
        "影响等级": _text(event.get("impact_rating")),
        "日期": event.get("date"),
        "发布机构": _text(event.get("issuing_body")),
        "摘要": _text(event.get("summary")),
        "业务洞察": _text(event.get("business_insight")),
        "来源数": _int(event.get("source_count")),
        "签收状态": _text(event.get("receipt_status")),
        "复核状态": _text(event.get("review_status")),
        "更新时间": event.get("updated_at"),
    }


def build_strong_notification_board_record(
    event: dict[str, Any],
    notification: dict[str, Any],
    receipts: list[dict[str, Any]],
    receipt_summary: dict[str, Any] | None = None,
    *,
    as_of: datetime | None = None,
    reminder_after_hours: int = 24,
) -> dict[str, Any] | None:
    notification_id = _text(notification.get("notification_id"))
    if not notification_id:
        return None

    summary = dict(receipt_summary or {})
    normalized_receipts = [_normalize_receipt_state(receipt.get("state")) for receipt in receipts]
    received_count = _int(summary.get("received_count"))
    pending_count = _int(summary.get("pending_count"))
    total_count = _int(summary.get("total_targets"))
    if total_count <= 0 and receipts:
        received_count = sum(1 for state in normalized_receipts if state == "received")
        total_count = len(receipts)
        pending_count = max(total_count - received_count, 0)
    fully_received = bool(summary.get("fully_received"))
    if not fully_received and total_count > 0:
        fully_received = pending_count == 0 and received_count >= total_count
    if total_count <= 0:
        return None
    board_status = _strong_notification_board_status(
        normalized_receipts=normalized_receipts,
        remind_count=_int(notification.get("remind_count")),
        last_reminded_at=notification.get("last_reminded_at"),
        total_count=total_count,
        received_count=received_count,
        pending_count=pending_count,
        fully_received=fully_received,
        confirmed_at=notification.get("confirmed_at"),
        sent_at=notification.get("sent_at"),
        as_of=as_of or datetime.now(UTC),
        reminder_after_hours=reminder_after_hours,
    )

    return {
        "事件ID": _text(event.get("event_id")),
        "事件标题": _text(event.get("event_title")),
        "国家/地区": _text(event.get("country")),
        "政策类型": _text(event.get("policy_type")),
        "影响等级": _text(event.get("impact_rating")),
        "日期": event.get("date"),
        "发布机构": _text(event.get("issuing_body")),
        "摘要": _text(event.get("summary")),
        "业务洞察": _text(event.get("business_insight")),
        "通知类型": _text(notification.get("notification_type")),
        "处理状态": board_status,
        "已签收人数": received_count,
        "待签收人数": pending_count,
        "全部签收时间": notification.get("confirmed_at"),
        "最近通知时间": notification.get("sent_at"),
        "更新时间": notification.get("updated_at") or event.get("updated_at"),
    }


def build_receipt_detail_record(
    event: dict[str, Any],
    notification: dict[str, Any],
    receipt: dict[str, Any],
) -> dict[str, Any]:
    return {
        "回执ID": _text(receipt.get("receipt_id")) or _text(receipt.get("id")),
        "事件ID": _text(event.get("event_id")),
        "事件标题": _text(event.get("event_title")),
        "国家/地区": _text(event.get("country")),
        "影响等级": _text(event.get("impact_rating")),
        "通知ID": _text(notification.get("notification_id")),
        "通知类型": _text(notification.get("notification_type")),
        "接收人": _text(receipt.get("user_id")),
        "接收人类型": _text(receipt.get("receive_id_type")),
        "签收状态": _receipt_status_label(receipt.get("state")),
        "消息ID": _text(receipt.get("message_id")),
        "送达时间": receipt.get("delivered_at") or receipt.get("created_at"),
        "签收时间": receipt.get("receipt_at"),
        "最近更新时间": receipt.get("updated_at") or event.get("updated_at"),
    }


def build_timeline_record(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "时间线键": _text(item.get("timeline_key")) or _text(item.get("id")),
        "事件ID": _text(item.get("event_id")),
        "阶段": _text(item.get("stage")),
        "状态": _text(item.get("status")),
        "详情": _text(item.get("detail")),
        "更新时间": item.get("updated_at"),
    }


def build_policy_archive_event_record(event: dict[str, Any]) -> dict[str, Any]:
    event_title = _archive_display_title(
        event.get("event_title") or event.get("title") or event.get("article_title"),
        source_url=event.get("source_url"),
    )
    return {
        "事件ID": _text(event.get("event_id")),
        "事件标题": event_title,
        "国家/地区": _text(event.get("country")),
        "政策类型": _text(event.get("policy_type")),
        "影响等级": _text(event.get("impact_rating")),
        "发布日期": event.get("date") or event.get("published_at"),
        "发布机构": _text(event.get("issuing_body") or event.get("source_name")),
        "一句结论": _text(event.get("summary")),
        "业务影响": _text(event.get("business_insight")),
        "来源名称": _text(event.get("source_name")),
        "来源链接": _text(event.get("source_url")),
        "来源等级": _text(event.get("source_tier")),
        "来源数": _int(event.get("source_count")) or 1,
        "证据状态": _text(event.get("confidence") or event.get("confidence_score") or event.get("validation_status")),
        "当前状态": _text(event.get("current_state")),
        "更新时间": event.get("updated_at"),
    }


def build_policy_archive_source_record(event: dict[str, Any]) -> dict[str, Any]:
    event_title, article_title = _archive_event_and_article_titles(
        event.get("event_title") or event.get("title"),
        event.get("article_title") or event.get("title"),
        source_url=event.get("source_url"),
    )
    evidence_id = (
        _text(event.get("article_id"))
        or _text(event.get("source_id"))
        or _text(event.get("source_url"))
        or _text(event.get("event_id"))
    )
    return {
        "证据ID": evidence_id,
        "事件ID": _text(event.get("event_id")),
        "事件标题": event_title,
        "文章标题": article_title,
        "国家/地区": _text(event.get("country")),
        "发布时间": event.get("published_at") or event.get("date"),
        "采集时间": event.get("collected_at"),
        "来源名称": _text(event.get("source_name")),
        "来源链接": _text(event.get("source_url")),
        "来源等级": _text(event.get("source_tier")),
        "来源类型": _text(event.get("source_kind")),
        "机构角色": _text(event.get("institution_role")),
        "相关性": _text(event.get("relevance_label")),
        "证据摘要": _text(event.get("article_summary") or event.get("summary")),
    }


def build_country_timeline_record(event: dict[str, Any]) -> dict[str, Any]:
    country = _text(event.get("country"))
    event_id = _text(event.get("event_id"))
    event_date = event.get("date") or event.get("published_at")
    month = _month_key(event_date)
    event_title = _archive_display_title(
        event.get("event_title") or event.get("title") or event.get("article_title"),
        source_url=event.get("source_url"),
    )
    return {
        "时间线键": _text(event.get("timeline_key")) or f"{country}:{month}:{event_id}",
        "国家/地区": country,
        "月份": month,
        "事件ID": event_id,
        "事件标题": event_title,
        "政策类型": _text(event.get("policy_type")),
        "影响等级": _text(event.get("impact_rating")),
        "发布日期": event_date,
        "摘要": _text(event.get("summary")),
        "来源名称": _text(event.get("source_name")),
    }


def build_management_summary_record(event: dict[str, Any]) -> dict[str, Any]:
    event_id = _text(event.get("event_id"))
    return {
        "摘要ID": _text(event.get("summary_id")) or f"summary:{event_id}",
        "国家/地区": _text(event.get("country")),
        "事件ID": event_id,
        "一句结论": _text(event.get("summary") or event.get("event_title") or event.get("title")),
        "为什么重要": _text(event.get("business_insight") or event.get("impact_analysis")),
        "影响等级": _text(event.get("impact_rating")),
        "证据可信度": _text(event.get("confidence") or event.get("confidence_score") or event.get("source_tier")),
        "下一步关注": _text(event.get("next_watch") or event.get("next_action")),
        "来源链接": _text(event.get("source_url")),
        "发布日期": event.get("date") or event.get("published_at"),
    }


def build_operator_followup_record(event: dict[str, Any]) -> dict[str, Any]:
    event_id = _text(event.get("event_id"))
    event_title = _archive_display_title(
        event.get("event_title") or event.get("title") or event.get("article_title"),
        source_url=event.get("source_url"),
    )
    return {
        "跟进ID": _text(event.get("followup_id")) or f"followup:{event_id}",
        "事件ID": event_id,
        "事件标题": event_title,
        "国家/地区": _text(event.get("country")),
        "政策类型": _text(event.get("policy_type")),
        "影响等级": _text(event.get("impact_rating")),
        "负责人": _text(event.get("owner")),
        "下一步动作": _text(event.get("next_action")),
        "通知状态": _text(event.get("notification_status")),
        "签收状态": _text(event.get("receipt_status")),
        "复核状态": _text(event.get("review_status")),
        "最近更新时间": event.get("updated_at"),
    }


def _strong_notification_board_status(
    *,
    normalized_receipts: list[str],
    remind_count: int,
    last_reminded_at: Any,
    total_count: int,
    received_count: int,
    pending_count: int,
    fully_received: bool,
    confirmed_at: Any,
    sent_at: Any,
    as_of: datetime,
    reminder_after_hours: int,
) -> str:
    if fully_received:
        return "已签收"
    if total_count > 0 and received_count >= total_count:
        return "已签收"
    if normalized_receipts and all(state == "received" for state in normalized_receipts):
        return "已签收"
    if confirmed_at not in (None, "") and pending_count == 0:
        return "已签收"
    if remind_count > 0 or last_reminded_at not in (None, ""):
        return "待签收"
    sent_at_dt = _parse_datetime_like(sent_at)
    if sent_at_dt is not None and sent_at_dt <= as_of - timedelta(hours=max(1, reminder_after_hours)):
        return "待签收"
    return "已通知"


def _normalize_receipt_state(value: Any) -> str:
    normalized = _text(value).lower()
    if normalized in {"received", "已签收", "acknowledged"}:
        return "received"
    return "pending"


def _receipt_status_label(value: Any) -> str:
    return "已签收" if _normalize_receipt_state(value) == "received" else "待签收"


def _archive_event_and_article_titles(
    event_title: Any,
    article_title: Any,
    *,
    source_url: Any,
) -> tuple[str, str]:
    normalized_event_title = _text(event_title)
    normalized_article_title = _text(article_title)
    if normalized_article_title and _same_display_text(normalized_event_title, normalized_article_title):
        return _append_source_link(normalized_event_title, source_url), ""
    return (
        normalized_event_title,
        _archive_display_title(normalized_article_title, source_url=source_url),
    )


def _archive_display_title(title: Any, *, source_url: Any) -> str:
    return _append_source_link(_text(title), source_url)


def _append_source_link(text: str, source_url: Any) -> str:
    normalized_url = _text(source_url)
    if not text or not normalized_url:
        return text
    if normalized_url in text:
        return text
    return f"{text}\n原文链接：{normalized_url}"


def _same_display_text(left: str, right: str) -> bool:
    return left.casefold() == right.casefold()


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _parse_datetime_like(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        try:
            timestamp = float(value)
        except (TypeError, ValueError):
            return None
        if timestamp > 10_000_000_000:
            timestamp = timestamp / 1000.0
        return datetime.fromtimestamp(timestamp, tz=UTC)
    text = _text(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _month_key(value: Any) -> str:
    parsed = _parse_datetime_like(value)
    if parsed is not None:
        return parsed.strftime("%Y-%m")
    text = _text(value)
    if len(text) >= 7:
        return text[:7]
    return ""
