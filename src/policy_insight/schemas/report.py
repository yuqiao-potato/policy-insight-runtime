from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from policy_insight.domain.enums import ReportType


class ReportGenerateRequest(BaseModel):
    report_type: ReportType = ReportType.DAILY
    window_end: date | None = None
    force: bool = False
    generation_trigger: str = Field(default="manual", min_length=1, max_length=64)


class ReportSnapshotListItemRead(BaseModel):
    id: UUID
    report_type: ReportType
    window_start: date
    window_end: date
    title: str
    headline: str | None = None
    summary: str | None = None
    generation_trigger: str
    generated_at: datetime
    created_at: datetime
    updated_at: datetime


class ReportSnapshotRead(ReportSnapshotListItemRead):
    payload: dict[str, Any] = Field(default_factory=dict)


class ReportGenerationResponse(BaseModel):
    status: str
    report: ReportSnapshotRead
