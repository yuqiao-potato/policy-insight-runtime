from __future__ import annotations

from datetime import UTC, datetime

from policy_runtime.infrastructure.bitable.projections import (
    build_country_timeline_record,
    build_management_summary_record,
    build_operator_event_board_record,
    build_operator_followup_record,
    build_policy_archive_event_record,
    build_policy_archive_source_record,
    build_receipt_detail_record,
    build_strong_notification_board_record,
    build_technical_sync_record,
    build_timeline_record,
)


def test_build_technical_sync_record_maps_base_fields_with_display_names() -> None:
    record = build_technical_sync_record(
        {
            "event_id": "evt-1",
            "current_state": "待处理",
            "impact_rating": "高",
            "validation_status": "已校验",
            "notification_status": "已通知",
            "receipt_status": "待签收",
            "receipt_received_count": 3,
            "receipt_pending_count": 2,
            "updated_at": 1716112800000,
        }
    )

    assert record == {
        "事件ID": "evt-1",
        "当前状态": "待处理",
        "影响等级": "高",
        "校验状态": "已校验",
        "通知状态": "已通知",
        "签收状态": "待签收",
        "已签收人数": 3,
        "待签收人数": 2,
        "更新时间": 1716112800000,
    }


def test_build_operator_event_board_record_omits_processing_status() -> None:
    record = build_operator_event_board_record(
        {
            "event_id": "evt-1",
            "event_title": "Kenya telecom tax update",
            "country": "KE",
            "policy_type": "tax_change",
            "impact_rating": "高",
            "date": 1716112800000,
            "issuing_body": "Kenya Treasury",
            "summary": "Draft tax amendment moved to consultation.",
            "business_insight": "需要持续关注咨询结果。",
            "source_count": 2,
            "receipt_status": "待签收",
            "review_status": "待复核",
            "processing_status": "内部处理中",
            "updated_at": 1716112800000,
        }
    )

    assert record == {
        "事件ID": "evt-1",
        "事件标题": "Kenya telecom tax update",
        "国家/地区": "KE",
        "政策类型": "tax_change",
        "影响等级": "高",
        "日期": 1716112800000,
        "发布机构": "Kenya Treasury",
        "摘要": "Draft tax amendment moved to consultation.",
        "业务洞察": "需要持续关注咨询结果。",
        "来源数": 2,
        "签收状态": "待签收",
        "复核状态": "待复核",
        "更新时间": 1716112800000,
    }
    assert "处理状态" not in record


def test_build_strong_notification_board_record_maps_tri_state_statuses() -> None:
    now = datetime(2026, 5, 21, 12, 0, tzinfo=UTC)
    notified = build_strong_notification_board_record(
        event={"event_id": "evt-1"},
        notification={
            "notification_id": "notif-1",
            "notification_key": "breaking-news",
            "notification_type": "important_policy_alert",
            "sent_at": "2026-05-21T11:30:00+00:00",
        },
        receipts=[
            {"state": "待签收"},
            {"state": "待签收"},
        ],
        as_of=now,
    )
    pending = build_strong_notification_board_record(
        event={"event_id": "evt-1"},
        notification={
            "notification_id": "notif-2",
            "notification_key": "breaking-news",
            "notification_type": "important_policy_alert",
            "remind_count": 1,
            "last_reminded_at": 1716112800000,
        },
        receipts=[
            {"state": "待签收"},
            {"state": "待签收"},
        ],
        as_of=now,
    )
    signed = build_strong_notification_board_record(
        event={"event_id": "evt-1"},
        notification={
            "notification_id": "notif-3",
            "notification_key": "breaking-news",
            "notification_type": "important_policy_alert",
        },
        receipts=[
            {"state": "已签收"},
            {"state": "已签收"},
        ],
        as_of=now,
    )

    assert notified is not None
    assert notified["处理状态"] == "已通知"
    assert notified["已签收人数"] == 0
    assert notified["待签收人数"] == 2
    assert pending is not None
    assert pending["处理状态"] == "待签收"
    assert signed is not None
    assert signed["处理状态"] == "已签收"


def test_build_strong_notification_board_record_uses_summary_when_receipts_are_missing() -> None:
    skipped_without_targets = build_strong_notification_board_record(
        event={"event_id": "evt-4"},
        notification={
            "notification_id": "notif-4",
            "notification_type": "important_policy_alert",
            "confirmed_at": 1716112800000,
        },
        receipts=[],
        receipt_summary={
            "total_targets": 0,
            "received_count": 0,
            "pending_count": 0,
            "fully_received": False,
        },
    )
    skipped_by_confirmed_at = build_strong_notification_board_record(
        event={"event_id": "evt-5"},
        notification={
            "notification_id": "notif-5",
            "notification_type": "important_policy_alert",
            "confirmed_at": 1716112800000,
        },
        receipts=[],
        receipt_summary={
            "total_targets": 0,
            "received_count": 0,
            "pending_count": 0,
            "fully_received": False,
        },
    )
    notified_from_summary = build_strong_notification_board_record(
        event={"event_id": "evt-6"},
        notification={
            "notification_id": "notif-6",
            "notification_type": "important_policy_alert",
            "sent_at": "2026-05-21T11:30:00+00:00",
        },
        receipts=[],
        receipt_summary={
            "total_targets": 1,
            "received_count": 0,
            "pending_count": 1,
            "fully_received": False,
        },
        as_of=datetime(2026, 5, 21, 12, 0, tzinfo=UTC),
    )
    pending_from_summary_after_threshold = build_strong_notification_board_record(
        event={"event_id": "evt-7"},
        notification={
            "notification_id": "notif-7",
            "notification_type": "important_policy_alert",
            "sent_at": "2026-05-19T11:30:00+00:00",
        },
        receipts=[],
        receipt_summary={
            "total_targets": 1,
            "received_count": 0,
            "pending_count": 1,
            "fully_received": False,
        },
        as_of=datetime(2026, 5, 21, 12, 0, tzinfo=UTC),
        reminder_after_hours=24,
    )
    signed_from_summary = build_strong_notification_board_record(
        event={"event_id": "evt-8"},
        notification={
            "notification_id": "notif-8",
            "notification_type": "important_policy_alert",
            "confirmed_at": 1716112800000,
        },
        receipts=[],
        receipt_summary={
            "total_targets": 1,
            "received_count": 1,
            "pending_count": 0,
            "fully_received": True,
        },
    )

    assert skipped_without_targets is None

    assert skipped_by_confirmed_at is None

    assert notified_from_summary is not None
    assert notified_from_summary["处理状态"] == "已通知"
    assert notified_from_summary["已签收人数"] == 0
    assert notified_from_summary["待签收人数"] == 1

    assert pending_from_summary_after_threshold is not None
    assert pending_from_summary_after_threshold["处理状态"] == "待签收"
    assert pending_from_summary_after_threshold["已签收人数"] == 0
    assert pending_from_summary_after_threshold["待签收人数"] == 1

    assert signed_from_summary is not None
    assert signed_from_summary["处理状态"] == "已签收"
    assert signed_from_summary["已签收人数"] == 1
    assert signed_from_summary["待签收人数"] == 0


def test_build_receipt_detail_record_keeps_one_person_one_row() -> None:
    record = build_receipt_detail_record(
        event={
            "event_id": "evt-1",
            "event_title": "TZ license halt",
            "country": "TZ",
            "impact_rating": "高",
        },
        notification={
            "notification_id": "notif-1",
            "notification_type": "important_policy_alert",
        },
        receipt={
            "receipt_id": "rcpt-1",
            "user_id": "ou_1",
            "receive_id_type": "open_id",
            "state": "待签收",
            "message_id": "msg-1",
            "created_at": "2026-05-20T09:00:00+00:00",
            "receipt_at": None,
            "updated_at": "2026-05-20T10:00:00+00:00",
        },
    )

    assert record == {
        "回执ID": "rcpt-1",
        "事件ID": "evt-1",
        "事件标题": "TZ license halt",
        "国家/地区": "TZ",
        "影响等级": "高",
        "通知ID": "notif-1",
        "通知类型": "important_policy_alert",
        "接收人": "ou_1",
        "接收人类型": "open_id",
        "签收状态": "待签收",
        "消息ID": "msg-1",
        "送达时间": "2026-05-20T09:00:00+00:00",
        "签收时间": None,
        "最近更新时间": "2026-05-20T10:00:00+00:00",
    }


def test_build_timeline_record_maps_single_item_fields() -> None:
    record = build_timeline_record(
        {
            "timeline_key": "timeline-1",
            "event_id": "evt-1",
            "stage": "bitable_validation",
            "status": "ok",
            "detail": "runtime live sync validation",
            "updated_at": 1716112800000,
        }
    )

    assert record == {
        "时间线键": "timeline-1",
        "事件ID": "evt-1",
        "阶段": "bitable_validation",
        "状态": "ok",
        "详情": "runtime live sync validation",
        "更新时间": 1716112800000,
    }


def test_build_policy_archive_event_record_maps_management_ready_fields() -> None:
    record = build_policy_archive_event_record(
        {
            "event_id": "evt-1",
            "event_title": "TZ slot licence halt",
            "country": "TZ",
            "policy_type": "licensing",
            "impact_rating": "high",
            "date": "2026-04-10T00:00:00+00:00",
            "issuing_body": "Gaming Board of Tanzania",
            "summary": "暂停向新申请人发放老虎机/线路运营牌照。",
            "business_insight": "新进入者需等待牌照恢复时间表。",
            "source_count": 2,
            "source_name": "Gaming Board of Tanzania",
            "source_url": "https://example.test/tz-slot",
            "source_tier": "tier_1",
            "confidence": "高",
            "current_state": "collected",
            "updated_at": "2026-05-20T10:00:00+00:00",
        }
    )

    assert record == {
        "事件ID": "evt-1",
        "事件标题": "TZ slot licence halt\n原文链接：https://example.test/tz-slot",
        "国家/地区": "TZ",
        "政策类型": "licensing",
        "影响等级": "high",
        "发布日期": "2026-04-10T00:00:00+00:00",
        "发布机构": "Gaming Board of Tanzania",
        "一句结论": "暂停向新申请人发放老虎机/线路运营牌照。",
        "业务影响": "新进入者需等待牌照恢复时间表。",
        "来源名称": "Gaming Board of Tanzania",
        "来源链接": "https://example.test/tz-slot",
        "来源等级": "tier_1",
        "来源数": 2,
        "证据状态": "高",
        "当前状态": "collected",
        "更新时间": "2026-05-20T10:00:00+00:00",
    }


def test_build_policy_archive_source_record_preserves_source_traceability() -> None:
    record = build_policy_archive_source_record(
        {
            "event_id": "evt-1",
            "article_id": "runtime-article:abc",
            "event_title": "NG advertising MoU",
            "article_title": "ARCON, state gaming regulators sign MoU",
            "country": "NG",
            "published_at": "2026-04-12T08:00:00+00:00",
            "collected_at": "2026-04-12T09:30:00+00:00",
            "source_name": "BusinessDay Nigeria",
            "source_url": "https://example.test/ng-arcon",
            "source_tier": "tier_2",
            "source_kind": "media",
            "institution_role": "media",
            "relevance_label": "event_news",
            "article_summary": "广告监管将趋于统一。",
        }
    )

    assert record == {
        "证据ID": "runtime-article:abc",
        "事件ID": "evt-1",
        "事件标题": "NG advertising MoU",
        "文章标题": "ARCON, state gaming regulators sign MoU\n原文链接：https://example.test/ng-arcon",
        "国家/地区": "NG",
        "发布时间": "2026-04-12T08:00:00+00:00",
        "采集时间": "2026-04-12T09:30:00+00:00",
        "来源名称": "BusinessDay Nigeria",
        "来源链接": "https://example.test/ng-arcon",
        "来源等级": "tier_2",
        "来源类型": "media",
        "机构角色": "media",
        "相关性": "event_news",
        "证据摘要": "广告监管将趋于统一。",
    }


def test_archive_display_deduplicates_matching_titles_and_appends_source_link() -> None:
    duplicate_source = build_policy_archive_source_record(
        {
            "event_id": "evt-dup",
            "article_id": "runtime-article:dup",
            "event_title": "Nigeria gaming market update",
            "article_title": "Nigeria gaming market update",
            "country": "NG",
            "source_url": "https://example.test/ng-gaming",
        }
    )
    distinct_source = build_policy_archive_source_record(
        {
            "event_id": "evt-distinct",
            "article_id": "runtime-article:distinct",
            "event_title": "Nigeria regulatory update",
            "article_title": "ARCON signs advertising MoU",
            "country": "NG",
            "source_url": "https://example.test/ng-arcon",
        }
    )

    assert duplicate_source["事件标题"] == (
        "Nigeria gaming market update\n原文链接：https://example.test/ng-gaming"
    )
    assert duplicate_source["文章标题"] == ""
    assert distinct_source["事件标题"] == "Nigeria regulatory update"
    assert distinct_source["文章标题"] == (
        "ARCON signs advertising MoU\n原文链接：https://example.test/ng-arcon"
    )

    archive_event = build_policy_archive_event_record(
        {
            "event_id": "evt-dup",
            "event_title": "Nigeria gaming market update",
            "article_title": "Nigeria gaming market update",
            "country": "NG",
            "source_url": "https://example.test/ng-gaming",
        }
    )
    timeline = build_country_timeline_record(
        {
            "event_id": "evt-dup",
            "event_title": "Nigeria gaming market update",
            "country": "NG",
            "date": "2026-05-20T08:00:00+00:00",
            "source_url": "https://example.test/ng-gaming",
        }
    )
    followup = build_operator_followup_record(
        {
            "event_id": "evt-dup",
            "event_title": "Nigeria gaming market update",
            "country": "NG",
            "source_url": "https://example.test/ng-gaming",
        }
    )

    assert archive_event["事件标题"] == (
        "Nigeria gaming market update\n原文链接：https://example.test/ng-gaming"
    )
    assert timeline["事件标题"] == (
        "Nigeria gaming market update\n原文链接：https://example.test/ng-gaming"
    )
    assert followup["事件标题"] == (
        "Nigeria gaming market update\n原文链接：https://example.test/ng-gaming"
    )


def test_build_country_timeline_record_uses_stable_event_month_key() -> None:
    record = build_country_timeline_record(
        {
            "event_id": "evt-1",
            "event_title": "NG advertising MoU",
            "country": "NG",
            "policy_type": "advertising",
            "impact_rating": "medium",
            "date": "2026-04-12T08:00:00+00:00",
            "summary": "广告监管将趋于统一。",
            "source_name": "BusinessDay Nigeria",
        }
    )

    assert record == {
        "时间线键": "NG:2026-04:evt-1",
        "国家/地区": "NG",
        "月份": "2026-04",
        "事件ID": "evt-1",
        "事件标题": "NG advertising MoU",
        "政策类型": "advertising",
        "影响等级": "medium",
        "发布日期": "2026-04-12T08:00:00+00:00",
        "摘要": "广告监管将趋于统一。",
        "来源名称": "BusinessDay Nigeria",
    }


def test_build_management_summary_record_leads_with_why_it_matters() -> None:
    record = build_management_summary_record(
        {
            "event_id": "evt-1",
            "event_title": "NG advertising MoU",
            "country": "NG",
            "impact_rating": "medium",
            "date": "2026-04-12T08:00:00+00:00",
            "summary": "广告监管将趋于统一。",
            "business_insight": "需要提前检查投放审批和素材合规口径。",
            "confidence": "高",
            "next_watch": "关注4月执行细则和州级落地差异。",
            "source_url": "https://example.test/ng-arcon",
        }
    )

    assert record == {
        "摘要ID": "summary:evt-1",
        "国家/地区": "NG",
        "事件ID": "evt-1",
        "一句结论": "广告监管将趋于统一。",
        "为什么重要": "需要提前检查投放审批和素材合规口径。",
        "影响等级": "medium",
        "证据可信度": "高",
        "下一步关注": "关注4月执行细则和州级落地差异。",
        "来源链接": "https://example.test/ng-arcon",
        "发布日期": "2026-04-12T08:00:00+00:00",
    }


def test_build_operator_followup_record_keeps_task_oriented_status() -> None:
    record = build_operator_followup_record(
        {
            "event_id": "evt-1",
            "event_title": "TZ slot licence halt",
            "country": "TZ",
            "impact_rating": "high",
            "policy_type": "licensing",
            "receipt_status": "待签收",
            "review_status": "pending",
            "notification_status": "sent",
            "owner": "市场准入负责人",
            "next_action": "确认牌照暂停解除时间表。",
            "updated_at": "2026-05-20T10:00:00+00:00",
        }
    )

    assert record == {
        "跟进ID": "followup:evt-1",
        "事件ID": "evt-1",
        "事件标题": "TZ slot licence halt",
        "国家/地区": "TZ",
        "政策类型": "licensing",
        "影响等级": "high",
        "负责人": "市场准入负责人",
        "下一步动作": "确认牌照暂停解除时间表。",
        "通知状态": "sent",
        "签收状态": "待签收",
        "复核状态": "pending",
        "最近更新时间": "2026-05-20T10:00:00+00:00",
    }
