from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULTS_PATH = ROOT / "docs" / "audits" / "2026-05-16-single-turn-operator-results.json"


def main() -> int:
    results = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))

    by_bucket = Counter()
    by_decision = Counter()
    by_boundary = Counter()
    with_citations = 0

    for item in results:
        by_bucket[item["bucket"]] += 1
        trace = item.get("trace") or {}
        by_decision[str(trace.get("decision_type") or "missing")] += 1
        by_boundary[str(trace.get("boundary_final") or "missing")] += 1
        if item.get("citations"):
            with_citations += 1

    summary = {
        "total": len(results),
        "with_citations": with_citations,
        "by_bucket": dict(by_bucket),
        "by_decision_type": dict(by_decision),
        "by_boundary_final": dict(by_boundary),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
