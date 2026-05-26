from __future__ import annotations

import json
import signal
from pathlib import Path

from policy_runtime.runtime.control_plane.service import run_query


ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_PATH = ROOT / "docs" / "audits" / "2026-05-16-single-turn-operator-questions.json"
RESULTS_PATH = ROOT / "docs" / "audits" / "2026-05-16-single-turn-operator-results.json"
QUESTION_TIMEOUT_SECONDS = 20


class QuestionTimeoutError(TimeoutError):
    pass


def _timeout_handler(_signum, _frame):
    raise QuestionTimeoutError(f"question timed out after {QUESTION_TIMEOUT_SECONDS}s")


def main() -> int:
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    results: list[dict] = []
    signal.signal(signal.SIGALRM, _timeout_handler)

    for item in questions:
        query = item["query"]
        try:
            signal.alarm(QUESTION_TIMEOUT_SECONDS)
            result = run_query(query, thread_id=None, channel_type="audit_single_turn")
            payload = {
                "id": item["id"],
                "bucket": item["bucket"],
                "query": query,
                "answer": result.answer,
                "citations": result.citations,
                "trace": result.trace,
                "card_payload": result.card_payload,
                "error": None,
            }
        except Exception as exc:
            payload = {
                "id": item["id"],
                "bucket": item["bucket"],
                "query": query,
                "answer": "",
                "citations": [],
                "trace": {},
                "card_payload": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            signal.alarm(0)

        results.append(payload)
        RESULTS_PATH.write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"{item['id']} done")

    print(str(RESULTS_PATH))
    print(f"generated={len(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
