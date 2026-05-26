from fastapi import APIRouter, FastAPI

from policy_runtime.app.api.routes.health import router as health_router
from policy_runtime.app.api.routes.lark import router as lark_router
from policy_runtime.app.api.routes.runtime import router as runtime_router
from policy_runtime.domains.crawling.source_repository import bootstrap_runtime_crawling


router = APIRouter()
router.include_router(health_router)
router.include_router(runtime_router)
router.include_router(lark_router)


def create_app() -> FastAPI:
    app = FastAPI(title="policy-insight-runtime")
    app.include_router(router)

    @app.on_event("startup")
    def _bootstrap_runtime_crawling() -> None:
        bootstrap_runtime_crawling()

    return app


app = create_app()
