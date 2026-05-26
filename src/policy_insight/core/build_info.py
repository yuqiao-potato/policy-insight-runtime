from __future__ import annotations

import os
from dataclasses import asdict, dataclass

from policy_insight import __version__
from policy_insight.core.config import get_settings


@dataclass(frozen=True, slots=True)
class BuildInfo:
    app_name: str
    app_env: str
    version: str
    git_sha: str | None
    image_tag: str | None
    build_time: str | None

    def to_dict(self) -> dict[str, str | None]:
        return asdict(self)


def get_build_info() -> BuildInfo:
    settings = get_settings()
    git_sha = str(os.getenv("PI_GIT_SHA", "")).strip() or None
    image_tag = str(os.getenv("PI_IMAGE_TAG", "")).strip() or None
    build_time = str(os.getenv("PI_BUILD_TIME", "")).strip() or None
    return BuildInfo(
        app_name=settings.app_name,
        app_env=settings.app_env,
        version=__version__,
        git_sha=git_sha,
        image_tag=image_tag,
        build_time=build_time,
    )
