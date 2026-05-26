from __future__ import annotations

import os
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from policy_insight.db.session import SessionLocal
from policy_insight.ops.run_uat_smoke import format_uat_smoke_report, run_uat_smoke
from policy_insight.services.harness_service import build_harness_snapshot

_REPO_ROOT = Path(__file__).resolve().parents[3]
_OUTPUT_EXCERPT_LIMIT = 4000


@dataclass(slots=True)
class ReleaseCheckStepResult:
    name: str
    ok: bool
    skipped: bool = False
    command: list[str] = field(default_factory=list)
    exit_code: int | None = None
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    output_excerpt: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ReleaseCheckReport:
    generated_at: datetime
    steps: list[ReleaseCheckStepResult]

    @property
    def ok(self) -> bool:
        return all(item.ok for item in self.steps if not item.skipped)

    @property
    def passed_steps(self) -> int:
        return sum(1 for item in self.steps if item.ok and not item.skipped)

    @property
    def failed_steps(self) -> int:
        return sum(1 for item in self.steps if not item.ok and not item.skipped)

    @property
    def skipped_steps(self) -> int:
        return sum(1 for item in self.steps if item.skipped)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "generated_at": self.generated_at.astimezone(UTC).isoformat(),
            "passed_steps": self.passed_steps,
            "failed_steps": self.failed_steps,
            "skipped_steps": self.skipped_steps,
            "steps": [item.to_dict() for item in self.steps],
        }


def _truncate_output(text: str | None) -> str | None:
    if not text:
        return None
    if len(text) <= _OUTPUT_EXCERPT_LIMIT:
        return text
    return f"...\n{text[-_OUTPUT_EXCERPT_LIMIT:]}"


def _run_quality_gate_for_mode(mode: str) -> ReleaseCheckStepResult:
    if mode == "full":
        command = ["make", "check"]
    else:
        command = ["./scripts/run_regression_gate.sh", "pre-push"]
    try:
        completed = subprocess.run(
            command,
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception as exc:  # pragma: no cover
        return ReleaseCheckStepResult(
            name="quality_gate",
            ok=False,
            command=command,
            error=str(exc),
            details={"cwd": str(_REPO_ROOT)},
        )

    output = "\n".join(
        part for part in (completed.stdout.strip(), completed.stderr.strip()) if part
    )
    return ReleaseCheckStepResult(
        name="quality_gate",
        ok=completed.returncode == 0,
        command=command,
        exit_code=completed.returncode,
        details={"cwd": str(_REPO_ROOT), "mode": mode},
        output_excerpt=_truncate_output(output),
    )


def _run_harness_verify(
    *,
    trace_limit: int,
    usage_days: int,
    probe_lark_live: bool,
    probe_llm_live: bool,
) -> ReleaseCheckStepResult:
    with SessionLocal() as session:
        snapshot = build_harness_snapshot(
            session,
            trace_limit=trace_limit,
            usage_days=usage_days,
            probe_lark=probe_lark_live,
            probe_llm=probe_llm_live,
        )
    payload = snapshot.to_dict()
    return ReleaseCheckStepResult(
        name="harness_verify",
        ok=bool(payload.get("release_ready", payload.get("ok"))),
        command=["python", "-m", "policy_insight.cli", "harness", "verify"],
        details=payload,
    )


def _run_uat_smoke_step(
    *,
    base_url: str,
    source_id: str | None,
    event_id: str | None,
    api_key: str | None,
    operator_id: str | None,
    timeout: float,
    crawl_wait_seconds: float,
) -> ReleaseCheckStepResult:
    report = run_uat_smoke(
        base_url,
        source_id=source_id,
        event_id=event_id,
        api_key=api_key,
        operator_id=operator_id,
        timeout=timeout,
        crawl_wait_seconds=crawl_wait_seconds,
    )
    payload = report.to_dict()
    return ReleaseCheckStepResult(
        name="uat_smoke",
        ok=report.failed_checks == 0,
        command=["python", "-m", "policy_insight.ops.run_uat_smoke"],
        details={
            "base_url": base_url,
            "report": payload,
            "summary": format_uat_smoke_report(report),
        },
    )


def run_release_check(
    *,
    quality_mode: str = "incremental",
    run_harness_verify: bool = True,
    trace_limit: int = 10,
    usage_days: int = 7,
    probe_lark_live: bool = False,
    probe_llm_live: bool = False,
    run_uat_smoke_check: bool = False,
    uat_base_url: str | None = None,
    uat_source_id: str | None = None,
    uat_event_id: str | None = None,
    uat_api_key: str | None = None,
    uat_operator_id: str | None = None,
    uat_timeout: float = 60.0,
    uat_crawl_wait_seconds: float = 10.0,
) -> ReleaseCheckReport:
    steps: list[ReleaseCheckStepResult] = []

    if quality_mode not in {"incremental", "full", "skip"}:
        raise ValueError(f"unsupported quality mode: {quality_mode}")

    if quality_mode != "skip":
        steps.append(_run_quality_gate_for_mode(quality_mode))
    else:
        steps.append(
            ReleaseCheckStepResult(
                name="quality_gate",
                ok=True,
                skipped=True,
                details={"reason": "disabled_by_flag", "mode": quality_mode},
            )
        )

    if run_harness_verify:
        steps.append(
            _run_harness_verify(
                trace_limit=trace_limit,
                usage_days=usage_days,
                probe_lark_live=probe_lark_live,
                probe_llm_live=probe_llm_live,
            )
        )
    else:
        steps.append(
            ReleaseCheckStepResult(
                name="harness_verify",
                ok=True,
                skipped=True,
                details={"reason": "disabled_by_flag"},
            )
        )

    if run_uat_smoke_check:
        steps.append(
            _run_uat_smoke_step(
                base_url=uat_base_url or os.getenv("PI_UAT_BASE_URL", "http://localhost:8000"),
                source_id=uat_source_id or os.getenv("PI_UAT_SOURCE_ID"),
                event_id=uat_event_id or os.getenv("PI_UAT_EVENT_ID"),
                api_key=uat_api_key or os.getenv("INTERNAL_API_KEY"),
                operator_id=uat_operator_id or os.getenv("PI_UAT_OPERATOR_ID"),
                timeout=uat_timeout,
                crawl_wait_seconds=uat_crawl_wait_seconds,
            )
        )
    else:
        steps.append(
            ReleaseCheckStepResult(
                name="uat_smoke",
                ok=True,
                skipped=True,
                details={"reason": "disabled_by_flag"},
            )
        )

    return ReleaseCheckReport(
        generated_at=datetime.now(UTC),
        steps=steps,
    )


def format_release_check_report(report: ReleaseCheckReport) -> str:
    lines = [
        (
            "Release check: "
            f"ok={report.ok} "
            f"passed={report.passed_steps} "
            f"failed={report.failed_steps} "
            f"skipped={report.skipped_steps}"
        )
    ]
    for step in report.steps:
        status = "skipped" if step.skipped else ("ok" if step.ok else "failed")
        suffix: list[str] = []
        if step.exit_code is not None:
            suffix.append(f"exit_code={step.exit_code}")
        if step.error:
            suffix.append(f"error={step.error}")
        lines.append(f"- {step.name}: {status}" + (f" ({', '.join(suffix)})" if suffix else ""))
    return "\n".join(lines)


__all__ = [
    "ReleaseCheckReport",
    "ReleaseCheckStepResult",
    "format_release_check_report",
    "run_release_check",
]
