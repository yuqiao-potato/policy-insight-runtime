from __future__ import annotations

from enum import StrEnum


class CountryCode(StrEnum):
    NG = "NG"
    KE = "KE"
    TZ = "TZ"
    UG = "UG"


class SourceTier(StrEnum):
    T1 = "t1"
    T2 = "t2"
    T3 = "t3"
    T4 = "t4"


class CrawlMethod(StrEnum):
    CRAWLER = "crawler"
    RSS = "rss"
    API = "api"


class RelevanceLabel(StrEnum):
    YES = "yes"
    NO = "no"
    UNCERTAIN = "uncertain"


class ArticleState(StrEnum):
    RAW_QUEUED = "raw_queued"
    CLEANING = "cleaning"
    FILTERED = "filtered"
    MATCHING = "matching"
    MERGED = "merged"
    ERROR = "error"


class PolicyType(StrEnum):
    LICENSE_CHANGE = "license_change"
    TAX_CHANGE = "tax_change"
    OPERATING_COMPLIANCE = "operating_compliance"
    ADVERTISING_RESTRICTION = "advertising_restriction"
    CONSUMER_PROTECTION = "consumer_protection"
    AML_COMPLIANCE = "aml_compliance"
    MARKET_ACCESS_RESTRICTION = "market_access_restriction"
    ENFORCEMENT_PENALTY = "enforcement_penalty"
    OTHER = "other"


class ImpactRating(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ProcessingTier(StrEnum):
    TIER1 = "tier1"
    TIER2 = "tier2"


class EventState(StrEnum):
    PENDING_ANALYSIS = "pending_analysis"
    ANALYZING_T1 = "analyzing_t1"
    ANALYZING_T2 = "analyzing_t2"
    VALIDATING = "validating"
    VALIDATED = "validated"
    NOTIFIED = "notified"
    CONFIRMED = "confirmed"
    NEEDS_REANALYSIS = "needs_reanalysis"
    VALIDATION_FAILED = "validation_failed"
    ERROR = "error"


class EntityType(StrEnum):
    ARTICLE = "article"
    EVENT = "event"


class KnowledgeValueType(StrEnum):
    PERCENTAGE = "percentage"
    CURRENCY = "currency"
    TEXT = "text"
    DATE = "date"


class FeedbackType(StrEnum):
    ACCURATE = "accurate"
    RATING_TOO_HIGH = "rating_too_high"
    RATING_TOO_LOW = "rating_too_low"
    IRRELEVANT = "irrelevant"
    MERGE_ERROR = "merge_error"
    REVIEW_CONFIRMED = "review_confirmed"
    REVIEW_REJECTED = "review_rejected"
    REVIEW_REANALYSIS_REQUESTED = "review_reanalysis_requested"
    OTHER = "other"


class NotificationType(StrEnum):
    NEW = "new"
    UPDATE = "update"
    ESCALATION = "escalation"


class ReceiptStatus(StrEnum):
    PENDING = "pending"
    RECEIVED = "received"


class NotificationChannel(StrEnum):
    LARK_MESSAGE = "lark_message"
    LARK_APPROVAL = "lark_approval"


class ReportType(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


class SendStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class LLMCallType(StrEnum):
    SEMANTIC_RELEVANCE = "semantic_relevance"
    EVENT_MATCHING = "event_matching"
    TIER1_ANALYSIS = "tier1_analysis"
    TIER2_ANALYSIS = "tier2_analysis"
    RAG_QA = "rag_qa"
    REPORT_GENERATION = "report_generation"


class ModelTier(StrEnum):
    LIGHT = "light"
    POWER = "power"
    EMBEDDING = "embedding"


class MatchType(StrEnum):
    AUTO_HIGH_SIMILARITY = "auto_high_similarity"
    LLM_CONFIRMED = "llm_confirmed"
    INITIAL_CREATION = "initial_creation"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DELIVERED = "delivered"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
