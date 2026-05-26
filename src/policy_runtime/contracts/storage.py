from pydantic import BaseModel, ConfigDict


class StoredTraceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolved_domain: str
    decision_type: str
