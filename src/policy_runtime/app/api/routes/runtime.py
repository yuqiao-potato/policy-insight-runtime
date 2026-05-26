from fastapi import APIRouter

from policy_runtime.contracts.api import RuntimeQueryRequest, RuntimeQueryResponse
from policy_runtime.runtime.control_plane.service import run_query


router = APIRouter(prefix="/runtime", tags=["runtime"])


@router.post("/query", response_model=RuntimeQueryResponse)
def query_runtime(request: RuntimeQueryRequest) -> RuntimeQueryResponse:
    result = run_query(
        request.query,
        thread_id=request.thread_id,
        channel_type=request.channel,
    )
    return RuntimeQueryResponse(
        answer=result.answer,
        citations=result.citations,
        trace=result.trace,
        card_payload=result.card_payload,
    )
