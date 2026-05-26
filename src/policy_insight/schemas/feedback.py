from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from policy_insight.domain.enums import FeedbackType


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    feedback_type: FeedbackType
    feedback_by: str = Field(min_length=1, max_length=255)
    notes: str | None = Field(default=None, max_length=4000)
    feedback_source: str | None = Field(default=None, max_length=255)
    feedback_channel: str | None = Field(default=None, max_length=255)
    feedback_priority: str | None = Field(default=None, max_length=255)
    review_status: str | None = Field(default=None, max_length=255)
    reviewed_at: datetime | None = None
    supersedes_ai: bool = False
    metadata: dict = Field(default_factory=dict)

    @field_validator("notes")
    @classmethod
    def _normalize_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value or None

    @field_validator("feedback_source", "feedback_channel", "feedback_priority", "review_status")
    @classmethod
    def _normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: UUID
    feedback_type: FeedbackType
    feedback_by: str
    notes: str | None = None
    feedback_source: str | None = None
    feedback_channel: str | None = None
    feedback_priority: str | None = None
    review_status: str | None = None
    reviewed_at: datetime | None = None
    supersedes_ai: bool = False
    metadata: dict = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
