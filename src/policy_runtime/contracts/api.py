from pydantic import BaseModel, Field


class RuntimeQueryRequest(BaseModel):
    query: str
    channel: str = "api"
    thread_id: str | None = None


class RuntimeQueryResponse(BaseModel):
    answer: str
    citations: list[dict] = Field(default_factory=list)
    trace: dict
    card_payload: dict | None = None
