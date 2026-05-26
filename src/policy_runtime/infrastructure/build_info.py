import os

from policy_runtime import __version__


def get_build_info() -> dict[str, str]:
    return {
        "service": "policy-insight-runtime",
        "version": __version__,
        "git_sha": os.getenv("PI_GIT_SHA", "unknown"),
        "image_tag": os.getenv("PI_IMAGE_TAG", "unknown"),
        "build_time": os.getenv("PI_BUILD_TIME", "unknown"),
    }
