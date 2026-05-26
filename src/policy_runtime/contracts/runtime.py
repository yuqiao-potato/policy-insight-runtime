from pydantic import BaseModel, ConfigDict, Field


class RuntimeDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_type: str
    resolved_domain: str
    answer_mode: str | None = None
    data_surface: str
    country: str | None = None
    country_scope: list[str] = Field(default_factory=list)
    time_scope: str | None = None
    context_used: bool = False


class RuntimeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    citations: list[dict] = Field(default_factory=list)
    trace: dict = Field(default_factory=dict)
    card_payload: dict | None = None
