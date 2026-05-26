from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class DomainEvent:
    name: str
    aggregate_type: str
    aggregate_id: str
    payload: dict[str, Any] = field(default_factory=dict)


RAW_CONTENT_CREATED = "raw_content.created"
CLEANED_ARTICLE_FILTERED = "cleaned_article.filtered"
CLEANED_ARTICLE_READY_FOR_MATCHING = "cleaned_article.ready_for_matching"
POLICY_EVENT_CREATED = "policy_event.created"
POLICY_EVENT_MERGED = "policy_event.merged"
POLICY_EVENT_NEEDS_REANALYSIS = "policy_event.needs_reanalysis"
POLICY_EVENT_TIER1_ANALYZED = "policy_event.tier1_analyzed"
POLICY_EVENT_TIER2_ANALYZED = "policy_event.tier2_analyzed"
POLICY_EVENT_VALIDATED = "policy_event.validated"
BITABLE_SYNC_REQUESTED = "bitable.sync_requested"
NOTIFICATION_REQUESTED = "notification.requested"
NOTIFICATION_SENT = "notification.sent"
NOTIFICATION_RECEIPT_CONFIRMED = "notification.receipt_confirmed"
NOTIFICATION_RECEIPT_REMINDER_SENT = "notification.receipt_reminder_sent"
APPROVAL_REQUESTED = "approval.requested"
APPROVAL_DECIDED = "approval.decided"
APPROVAL_REMINDER_SENT = "approval.reminder_sent"
USER_FEEDBACK_RECORDED = "user_feedback.recorded"
POLICY_EVENT_REVIEW_DECIDED = "policy_event.review_decided"
SOURCE_CRAWL_ALERT_TRIGGERED = "source_crawl.alert_triggered"
SOURCE_CRAWL_ALERT_RESOLVED = "source_crawl.alert_resolved"
KNOWLEDGE_BASE_UPDATE_REQUESTED = "knowledge_base.update_requested"
