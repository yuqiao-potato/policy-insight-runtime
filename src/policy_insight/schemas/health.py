from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    checks: dict[str, str | bool]


class VersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    app_name: str
    app_env: str
    version: str
    git_sha: str | None
    image_tag: str | None
    build_time: str | None
