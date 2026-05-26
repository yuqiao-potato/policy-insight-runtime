from __future__ import annotations

from importlib import import_module
from pathlib import Path


def get_policy_insight_package_root() -> Path:
    module = import_module("policy_insight")
    module_file = getattr(module, "__file__", None)
    if not module_file:
        raise RuntimeError("bundled policy_insight package is unavailable")
    return Path(module_file).resolve().parent


def get_policy_insight_seed_path() -> Path:
    return get_policy_insight_package_root() / "bootstrap" / "default_sources.json"
