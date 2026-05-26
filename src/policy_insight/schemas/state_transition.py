from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import EntityType


class StateTransitionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    entity_type: EntityType
    entity_id: UUID
    from_state: str | None = None
    to_state: str
    triggered_by: str
    reason: str | None = None
    metadata_: dict = Field(default_factory=dict, serialization_alias="metadata")
    created_at: datetime
