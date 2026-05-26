from __future__ import annotations

from policy_insight.db.session import SessionLocal
from policy_insight.services.source_seed_service import seed_default_sources


def main() -> None:
    with SessionLocal() as session:
        result = seed_default_sources(session, force_update=False)
        print(
            f"Seeded default sources: created={result.created_count}, "
            f"updated={result.updated_count}, unchanged={result.unchanged_count}"
        )


if __name__ == "__main__":
    main()
