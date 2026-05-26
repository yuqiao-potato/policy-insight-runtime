from __future__ import annotations

import argparse
import json

from policy_insight.evaluation.quality import evaluate_quality_samples, format_quality_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline quality evaluation samples.")
    parser.add_argument(
        "--sample-file",
        dest="sample_file",
        default=None,
        help="Optional JSON file with evaluation samples.",
    )
    parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Allow relevance evaluation to call the configured LLM provider.",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Print only the JSON report.",
    )
    args = parser.parse_args()

    report = evaluate_quality_samples(
        use_llm=args.use_llm,
        path=args.sample_file,
    )
    if not args.json_only:
        print(format_quality_report(report))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    if report.failed_samples:
        raise SystemExit(1)
    raise SystemExit(0)


if __name__ == "__main__":
    main()
