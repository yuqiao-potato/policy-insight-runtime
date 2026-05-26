from __future__ import annotations

import json
from pathlib import Path

from policy_runtime.runtime.control_plane.service import run_query


ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = ROOT / "docs" / "audits" / "2026-05-17-multi-turn-context-cases.json"
RESULTS_PATH = ROOT / "docs" / "audits" / "2026-05-17-multi-turn-context-results.json"


def main() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results: list[dict] = []

    for case in cases:
        turns_output: list[dict] = []
        for index, turn in enumerate(case.get("turns", []), start=1):
            query = turn["query"]
            thread_id = turn.get("thread_id")
            try:
                result = run_query(
                    query,
                    thread_id=thread_id,
                    channel_type="audit_multi_turn",
                )
                payload = {
                    "turn_index": index,
                    "query": query,
                    "thread_id": thread_id,
                    "answer": result.answer,
                    "citations": result.citations,
                    "trace": result.trace,
                    "card_payload": result.card_payload,
                    "error": None,
                }
            except Exception as exc:
                payload = {
                    "turn_index": index,
                    "query": query,
                    "thread_id": thread_id,
                    "answer": "",
                    "citations": [],
                    "trace": {},
                    "card_payload": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            turns_output.append(payload)

        results.append(
            {
                "id": case["id"],
                "bucket": case["bucket"],
                "turns": turns_output,
            }
        )
        RESULTS_PATH.write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"{case['id']} done")

    print(str(RESULTS_PATH))
    print(f"generated={len(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
