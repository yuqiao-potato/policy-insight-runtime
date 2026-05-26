from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from policy_insight.api.deps import SessionDep
from policy_insight.domain.enums import CountryCode
from policy_insight.schemas.agent import (
    AgentMemoryRead,
    AgentRoutePolicyRead,
    AgentRunRequest,
    AgentRunResponseRead,
    AgentSkillDefinitionRead,
    AgentSkillRegistryDiagnosticsRead,
)
from policy_insight.schemas.pagination import OffsetPageRead
from policy_insight.services.agent_service import (
    count_agent_memories,
    get_agent_skill_registry_diagnostics,
    list_agent_memories,
    list_agent_skills,
    load_agent_route_policy,
    run_agent_query,
)

router = APIRouter(prefix="/agent")


@router.get("/skills", response_model=list[AgentSkillDefinitionRead])
def get_agent_skills() -> list[AgentSkillDefinitionRead]:
    return [item.to_schema() for item in list_agent_skills()]


@router.get("/skills/diagnostics", response_model=AgentSkillRegistryDiagnosticsRead)
def get_agent_skills_diagnostics() -> AgentSkillRegistryDiagnosticsRead:
    return AgentSkillRegistryDiagnosticsRead.model_validate(get_agent_skill_registry_diagnostics())


@router.get("/route-policy", response_model=AgentRoutePolicyRead)
def get_agent_route_policy() -> AgentRoutePolicyRead:
    return AgentRoutePolicyRead.model_validate(load_agent_route_policy().to_runtime_payload())


@router.get("/memory", response_model=OffsetPageRead[AgentMemoryRead])
def get_agent_memories(
    session: SessionDep,
    memory_kind: Annotated[str | None, Query()] = None,
    country: Annotated[CountryCode | None, Query()] = None,
    skill_name: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OffsetPageRead[AgentMemoryRead]:
    return OffsetPageRead[AgentMemoryRead].model_validate(
        {
            "items": [
                AgentMemoryRead.model_validate(item)
                for item in list_agent_memories(
                    session,
                    memory_kind=memory_kind,
                    country=country,
                    skill_name=skill_name,
                    limit=limit,
                    offset=offset,
                )
            ],
            "total": count_agent_memories(
                session,
                memory_kind=memory_kind,
                country=country,
                skill_name=skill_name,
            ),
            "limit": limit,
            "offset": offset,
        }
    )


@router.post("/run", response_model=AgentRunResponseRead)
def run_agent(
    session: SessionDep,
    payload: AgentRunRequest,
) -> AgentRunResponseRead:
    result = run_agent_query(
        session,
        query=payload.query,
        countries=payload.countries,
        channel=payload.channel,
    )
    return AgentRunResponseRead.model_validate(result.to_dict())
