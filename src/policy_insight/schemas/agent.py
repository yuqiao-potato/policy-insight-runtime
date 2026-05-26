from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from policy_insight.domain.enums import CountryCode


class AgentMemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    memory_kind: str
    scope_key: str
    skill_name: str
    country: CountryCode | None = None
    topic: str
    summary: str
    details: dict = Field(default_factory=dict)
    source_event_ids: list[str] = Field(default_factory=list)
    last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AgentSkillDefinitionRead(BaseModel):
    name: str
    description: str
    trigger_patterns: list[str] = Field(default_factory=list)
    input_contract: dict = Field(default_factory=dict)
    output_contract: dict = Field(default_factory=dict)
    keywords: list[str] = Field(default_factory=list)
    negative_keywords: list[str] = Field(default_factory=list)
    priority: int = 0
    retrieval_limit: int = 3
    memory_limit: int = 4
    playbook_enabled: bool = True
    executor: str = "qa_pipeline"
    card_mode: str = "default"
    source: str = "builtin"


class AgentSkillRegistryDiagnosticsRead(BaseModel):
    runtime_registry_source: str
    runtime_skill_names: list[str] = Field(default_factory=list)
    dev_skill_dirs_detected: list[str] = Field(default_factory=list)
    dev_skills_runtime_loaded: bool = False
    warning: str = ""


class AgentRouterOverrideRead(BaseModel):
    name: str
    select_skill: str
    match_any: list[str] = Field(default_factory=list)
    match_all: list[str] = Field(default_factory=list)
    exclude_any: list[str] = Field(default_factory=list)
    priority: int = 0
    reason: str = ""


class AgentRoutePolicyRead(BaseModel):
    description: str
    llm_enabled: bool = True
    llm_threshold: int = 12
    overrides: list[AgentRouterOverrideRead] = Field(default_factory=list)
    source: str = "builtin"


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1)
    countries: list[CountryCode] = Field(default_factory=list)
    channel: Literal["lark_group", "lark_private", "api", "cli"] = "api"
    user_id: str | None = None
    chat_id: str | None = None


class AgentRunResponseRead(BaseModel):
    query: str
    resolved_query: str
    selected_skill: str
    reasoning: str
    countries: list[CountryCode] = Field(default_factory=list)
    used_memory: list[AgentMemoryRead] = Field(default_factory=list)
    answer: str
    card_payload: dict | None = None
    plan: dict = Field(default_factory=dict)
    trace: dict = Field(default_factory=dict)
    playbook_summary: str | None = None
