from __future__ import annotations

import sqlalchemy as sa

from policy_insight.db.base import SCHEMA_NAME
from policy_insight.domain.enums import (
    ApprovalStatus,
    ArticleState,
    CountryCode,
    CrawlMethod,
    EntityType,
    EventState,
    FeedbackType,
    ImpactRating,
    JobStatus,
    KnowledgeValueType,
    LLMCallType,
    MatchType,
    ModelTier,
    NotificationChannel,
    NotificationType,
    OutboxStatus,
    PolicyType,
    ProcessingTier,
    ReceiptStatus,
    RelevanceLabel,
    SendStatus,
    SourceTier,
)


def _enum_values(enum_cls: type) -> list[str]:
    return [item.value for item in enum_cls]


country_code_enum = sa.Enum(
    CountryCode, name="country_code", schema=SCHEMA_NAME, values_callable=_enum_values
)
source_tier_enum = sa.Enum(
    SourceTier, name="source_tier", schema=SCHEMA_NAME, values_callable=_enum_values
)
crawl_method_enum = sa.Enum(
    CrawlMethod, name="crawl_method", schema=SCHEMA_NAME, values_callable=_enum_values
)
relevance_label_enum = sa.Enum(
    RelevanceLabel, name="relevance_label", schema=SCHEMA_NAME, values_callable=_enum_values
)
article_state_enum = sa.Enum(
    ArticleState, name="article_state", schema=SCHEMA_NAME, values_callable=_enum_values
)
policy_type_enum = sa.Enum(
    PolicyType, name="policy_type", schema=SCHEMA_NAME, values_callable=_enum_values
)
impact_rating_enum = sa.Enum(
    ImpactRating, name="impact_rating", schema=SCHEMA_NAME, values_callable=_enum_values
)
processing_tier_enum = sa.Enum(
    ProcessingTier, name="processing_tier", schema=SCHEMA_NAME, values_callable=_enum_values
)
event_state_enum = sa.Enum(
    EventState, name="event_state", schema=SCHEMA_NAME, values_callable=_enum_values
)
entity_type_enum = sa.Enum(
    EntityType, name="entity_type", schema=SCHEMA_NAME, values_callable=_enum_values
)
knowledge_value_type_enum = sa.Enum(
    KnowledgeValueType,
    name="knowledge_value_type",
    schema=SCHEMA_NAME,
    values_callable=_enum_values,
)
feedback_type_enum = sa.Enum(
    FeedbackType, name="feedback_type", schema=SCHEMA_NAME, values_callable=_enum_values
)
notification_type_enum = sa.Enum(
    NotificationType,
    name="notification_type",
    schema=SCHEMA_NAME,
    values_callable=_enum_values,
)
notification_channel_enum = sa.Enum(
    NotificationChannel,
    name="notification_channel",
    schema=SCHEMA_NAME,
    values_callable=_enum_values,
)
send_status_enum = sa.Enum(
    SendStatus, name="send_status", schema=SCHEMA_NAME, values_callable=_enum_values
)
receipt_status_enum = sa.Enum(
    ReceiptStatus, name="receipt_status", schema=SCHEMA_NAME, values_callable=_enum_values
)
llm_call_type_enum = sa.Enum(
    LLMCallType, name="llm_call_type", schema=SCHEMA_NAME, values_callable=_enum_values
)
model_tier_enum = sa.Enum(
    ModelTier, name="model_tier", schema=SCHEMA_NAME, values_callable=_enum_values
)
match_type_enum = sa.Enum(
    MatchType, name="match_type", schema=SCHEMA_NAME, values_callable=_enum_values
)
outbox_status_enum = sa.Enum(
    OutboxStatus, name="outbox_status", schema=SCHEMA_NAME, values_callable=_enum_values
)
job_status_enum = sa.Enum(
    JobStatus, name="job_status", schema=SCHEMA_NAME, values_callable=_enum_values
)
approval_status_enum = sa.Enum(
    ApprovalStatus, name="approval_status", schema=SCHEMA_NAME, values_callable=_enum_values
)
