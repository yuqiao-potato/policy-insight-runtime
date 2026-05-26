from __future__ import annotations

import sys
from importlib import import_module


def test_runtime_crawler_modules_import_without_legacy_dependency() -> None:
    module_paths = [
        "policy_runtime.infrastructure.crawlers",
        "policy_runtime.infrastructure.crawlers.base",
        "policy_runtime.infrastructure.crawlers.discovery",
        "policy_runtime.infrastructure.crawlers.fetch",
        "policy_runtime.infrastructure.crawlers.rss",
        "policy_runtime.infrastructure.crawlers.web",
        "policy_runtime.infrastructure.crawlers.api",
        "policy_runtime.infrastructure.crawlers.pdf",
    ]

    legacy_before = {name for name in sys.modules if name == "policy_insight" or name.startswith("policy_insight.")}

    modules = {path: import_module(path) for path in module_paths}

    legacy_after = {name for name in sys.modules if name == "policy_insight" or name.startswith("policy_insight.")}

    assert set(modules) == set(module_paths)
    assert legacy_after == legacy_before
