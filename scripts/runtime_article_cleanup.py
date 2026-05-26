from __future__ import annotations

import argparse
import json

from policy_runtime.domains.crawling.article_cleanup import (
    build_runtime_article_cleanup_report,
    execute_runtime_article_cleanup,
)
from policy_runtime.infrastructure.db.session import SessionLocal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="runtime-article-cleanup")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    with SessionLocal() as session:
        if args.execute:
            deleted = execute_runtime_article_cleanup(session)
            session.commit()
            payload = {"mode": "execute", "deleted": deleted}
        else:
            payload = build_runtime_article_cleanup_report(session)

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
