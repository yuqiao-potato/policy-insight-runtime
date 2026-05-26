from __future__ import annotations

from fastapi import APIRouter

from policy_insight.api.routes.agent import router as agent_router
from policy_insight.api.routes.approvals import router as approvals_router
from policy_insight.api.routes.events import router as events_router
from policy_insight.api.routes.feedback import router as feedback_router
from policy_insight.api.routes.health import router as health_router
from policy_insight.api.routes.knowledge import router as knowledge_router
from policy_insight.api.routes.lark import router as lark_router
from policy_insight.api.routes.ops import router as ops_router
from policy_insight.api.routes.qa import router as qa_router
from policy_insight.api.routes.reports import router as reports_router
from policy_insight.api.routes.review import router as review_router
from policy_insight.api.routes.sources import router as sources_router
from policy_insight.core.config import get_settings

settings = get_settings()

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])

v1_router = APIRouter(prefix=settings.api_v1_prefix)
v1_router.include_router(agent_router, tags=["agent"])
v1_router.include_router(approvals_router, tags=["approvals"], include_in_schema=False)
v1_router.include_router(events_router, prefix="/events", tags=["events"])
v1_router.include_router(feedback_router, tags=["feedback"])
v1_router.include_router(knowledge_router, tags=["knowledge"])
v1_router.include_router(lark_router, tags=["lark"])
v1_router.include_router(ops_router, tags=["ops"])
v1_router.include_router(qa_router, tags=["qa"])
v1_router.include_router(reports_router, tags=["reports"])
v1_router.include_router(review_router, tags=["review"])
v1_router.include_router(sources_router, prefix="/sources", tags=["sources"])

api_router.include_router(v1_router)
