from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULTS_PATH = ROOT / "docs" / "audits" / "2026-05-17-multi-turn-context-results.json"


def main() -> int:
    cases = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    total_turns = 0
    followup_turns = 0
    context_used_turns = 0
    decision_types = Counter()
    by_bucket = Counter()
    errors = 0

    for case in cases:
        by_bucket[case["bucket"]] += 1
        for turn in case.get("turns", []):
            total_turns += 1
            trace = turn.get("trace") or {}
            decision_types[str(trace.get("decision_type") or "missing")] += 1
            if turn.get("thread_id") and turn["turn_index"] > 1:
                followup_turns += 1
            if trace.get("context_used") is True:
                context_used_turns += 1
            if turn.get("error"):
                errors += 1

    summary = {
        "cases": len(cases),
        "total_turns": total_turns,
        "followup_turns": followup_turns,
        "context_used_turns": context_used_turns,
        "errors": errors,
        "by_bucket": dict(by_bucket),
        "by_decision_type": dict(decision_types),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
