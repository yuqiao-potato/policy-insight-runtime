from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

JsonRequestFn = Callable[[str, str, dict[str, Any] | None], tuple[int, Any]]
TextRequestFn = Callable[[str], tuple[int, str]]
SleepFn = Callable[[float], None]

SOURCE_DASHBOARD_PATH = "/api/v1/sources/dashboard?problem_source_limit=5&recent_runs_limit=5"
SOURCES_PATH = "/api/v1/sources/?active_only=true"
EVENTS_PATH = "/api/v1/events?limit=1"
REPORT_LATEST_PATH = "/api/v1/reports/latest?report_type=daily"
PASSING_CRAWL_STATUSES = {"queued", "running", "succeeded"}


@dataclass(slots=True)
class UATCheckResult:
    name: str
    ok: bool
    status_code: int | None = None
    skipped: bool = False
    details: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class UATSmokeReport:
    checks: list[UATCheckResult]

    @property
    def total_checks(self) -> int:
        return len(self.checks)

    @property
    def passed_checks(self) -> int:
        return sum(1 for item in self.checks if item.ok)

    @property
    def skipped_checks(self) -> int:
        return sum(1 for item in self.checks if item.skipped)

    @property
    def failed_checks(self) -> int:
        return sum(1 for item in self.checks if not item.ok and not item.skipped)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_checks": self.total_checks,
            "passed_checks": self.passed_checks,
            "skipped_checks": self.skipped_checks,
            "failed_checks": self.failed_checks,
            "checks": [item.to_dict() for item in self.checks],
        }


def _headers(api_key: str | None, operator_id: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api_key:
        headers["X-API-Key"] = api_key
    if operator_id:
        headers["X-Operator-Id"] = operator_id
    return headers


def _request_json_factory(
    base_url: str,
    *,
    api_key: str | None,
    operator_id: str | None,
    timeout: float,
) -> JsonRequestFn:
    headers = _headers(api_key, operator_id)
    normalized_base_url = base_url.rstrip("/")

    def request_json(
        path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        data = None
        request_headers = dict(headers)
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            normalized_base_url + path,
            data=data,
            method=method,
            headers=request_headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                error_payload = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                error_payload = raw
            return exc.code, error_payload

    return request_json


def _request_text_factory(
    base_url: str,
    *,
    api_key: str | None,
    operator_id: str | None,
    timeout: float,
) -> TextRequestFn:
    headers = _headers(api_key, operator_id)
    normalized_base_url = base_url.rstrip("/")

    def request_text(path: str) -> tuple[int, str]:
        request = urllib.request.Request(
            normalized_base_url + path,
            method="GET",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    return request_text


def _append_result(
    checks: list[UATCheckResult],
    *,
    name: str,
    ok: bool,
    status_code: int | None = None,
    skipped: bool = False,
    details: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    checks.append(
        UATCheckResult(
            name=name,
            ok=ok,
            status_code=status_code,
            skipped=skipped,
            details=details or {},
            error=error,
        )
    )


def _discover_source_id(request_json: JsonRequestFn) -> str | None:
    status, payload = request_json(SOURCES_PATH)
    if status != 200 or not isinstance(payload, list) or not payload:
        return None
    first = payload[0]
    if not isinstance(first, dict):
        return None
    source_id = first.get("id")
    return str(source_id) if source_id else None


def _discover_event_id(request_json: JsonRequestFn) -> str | None:
    status, payload = request_json(EVENTS_PATH)
    if status != 200 or not isinstance(payload, dict):
        return None
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        return None
    first = items[0]
    if not isinstance(first, dict):
        return None
    event_id = first.get("id")
    return str(event_id) if event_id else None


def _check_json_endpoint(
    checks: list[UATCheckResult],
    request_json: JsonRequestFn,
    *,
    name: str,
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    details_builder: Callable[[Any], dict[str, Any]] | None = None,
) -> tuple[int | None, Any]:
    try:
        status, response_payload = request_json(path, method, payload)
    except Exception as exc:
        _append_result(checks, name=name, ok=False, error=str(exc))
        return None, None

    details = details_builder(response_payload) if details_builder is not None else {}
    _append_result(
        checks,
        name=name,
        ok=status == 200,
        status_code=status,
        details=details,
    )
    return status, response_payload


def _build_event_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    return {
        "state": payload.get("current_state"),
        "policy_type": payload.get("policy_type"),
        "impact_rating": payload.get("impact_rating"),
        "source_count": payload.get("source_count"),
    }


def _build_workbench_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    details: dict[str, Any] = {}
    for key in ("priority_items", "stale_items", "hot_topics", "providers"):
        value = payload.get(key)
        if isinstance(value, list):
            details[f"{key}_count"] = len(value)
    summary = payload.get("summary")
    if isinstance(summary, dict):
        total_count = summary.get("total_count")
        if total_count is not None:
            details["summary_total_count"] = total_count
    return details


def _build_approval_summary_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    approval_summary = payload.get("approval_summary")
    details: dict[str, Any] = {}
    if isinstance(approval_summary, dict):
        details["total_count"] = approval_summary.get("total_count")
        details["pending_count"] = approval_summary.get("pending_count")
    by_approval_mode = payload.get("by_approval_mode")
    if isinstance(by_approval_mode, list):
        details["approval_modes"] = len(by_approval_mode)
    return details


def _build_llm_resilience_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    providers = payload.get("providers")
    return {
        "fallback_enabled": payload.get("fallback_enabled"),
        "degraded_processing_enabled": payload.get("degraded_processing_enabled"),
        "provider_count": len(providers) if isinstance(providers, list) else 0,
    }


def _build_manual_audit_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    return {
        "total_count": payload.get("total_count"),
        "success_count": payload.get("success_count"),
        "failed_count": payload.get("failed_count"),
    }


def _build_report_generation_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    details = {"status": payload.get("status")}
    report = payload.get("report")
    if isinstance(report, dict):
        details["report_id"] = report.get("id")
        details["report_type"] = report.get("report_type")
    return details


def _build_latest_report_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    return {
        "report_id": payload.get("id"),
        "report_type": payload.get("report_type"),
        "generated_at": payload.get("generated_at"),
    }


def _build_qa_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    return {
        "total_requests": payload.get("total_requests"),
        "llm_requests": payload.get("llm_requests"),
        "heuristic_requests": payload.get("heuristic_requests"),
    }


def _build_agent_bitable_workspace_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    answer = str(payload.get("answer") or "")
    return {
        "selected_skill": payload.get("selected_skill"),
        "resolved_domain": (
            dict(payload.get("trace") or {}).get("resolved_domain")
            if isinstance(payload.get("trace"), dict)
            else None
        ),
        "has_workspace_url": "/base/" in answer,
        "has_technical_table_link": "?table=" in answer and "技术表" in answer,
        "has_operator_table_link": "?table=" in answer and "运营表" in answer,
        "has_timeline_table_link": "?table=" in answer and "时间线表" in answer,
    }


def _build_agent_trace_details(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    trace = dict(payload.get("trace") or {}) if isinstance(payload.get("trace"), dict) else {}
    return {
        "selected_skill": payload.get("selected_skill"),
        "resolved_domain": trace.get("resolved_domain"),
        "focus_type": trace.get("focus_type"),
        "data_surface": trace.get("data_surface"),
        "ambiguity_score": trace.get("ambiguity_score"),
    }


def run_uat_smoke(
    base_url: str,
    *,
    source_id: str | None = None,
    event_id: str | None = None,
    api_key: str | None = None,
    operator_id: str | None = None,
    timeout: float = 60.0,
    crawl_wait_seconds: float = 10.0,
    read_only: bool = False,
    request_json: JsonRequestFn | None = None,
    request_text: TextRequestFn | None = None,
    sleep_fn: SleepFn = time.sleep,
) -> UATSmokeReport:
    json_request = request_json or _request_json_factory(
        base_url,
        api_key=api_key,
        operator_id=operator_id,
        timeout=timeout,
    )
    text_request = request_text or _request_text_factory(
        base_url,
        api_key=api_key,
        operator_id=operator_id,
        timeout=timeout,
    )
    checks: list[UATCheckResult] = []

    _check_json_endpoint(
        checks,
        json_request,
        name="health_live",
        path="/health/live",
        details_builder=lambda payload: payload if isinstance(payload, dict) else {},
    )
    _check_json_endpoint(
        checks,
        json_request,
        name="health_ready",
        path="/health/ready",
        details_builder=lambda payload: payload if isinstance(payload, dict) else {},
    )

    try:
        status, payload = text_request("/metrics")
        _append_result(
            checks,
            name="metrics",
            ok=status == 200 and bool(payload.strip()),
            status_code=status,
            details={"line_count": len(payload.splitlines())},
        )
    except Exception as exc:
        _append_result(checks, name="metrics", ok=False, error=str(exc))

    _check_json_endpoint(
        checks,
        json_request,
        name="source_dashboard",
        path=SOURCE_DASHBOARD_PATH,
        details_builder=lambda payload: (
            {
                "problem_sources": len(payload.get("problem_sources", [])),
                "recent_runs": len(payload.get("recent_runs", [])),
            }
            if isinstance(payload, dict)
            else {}
        ),
    )

    selected_source_id = source_id or _discover_source_id(json_request)
    if read_only:
        _append_result(
            checks,
            name="source_crawl",
            ok=True,
            skipped=True,
            details={"reason": "read_only_mode"},
        )
    elif selected_source_id is None:
        _append_result(
            checks,
            name="source_crawl",
            ok=True,
            skipped=True,
            details={"reason": "no_source_id_available"},
        )
    else:
        try:
            status, payload = json_request(
                f"/api/v1/sources/{selected_source_id}/crawl",
                "POST",
                None,
            )
            details = dict(payload) if isinstance(payload, dict) else {}
            details["source_id"] = selected_source_id
            ok = status == 202
            if ok:
                sleep_fn(crawl_wait_seconds)
                run_status, run_payload = json_request(
                    f"/api/v1/sources/{selected_source_id}/crawl-runs?limit=3"
                )
                latest_run_status = None
                observed_run_count = 0
                if isinstance(run_payload, list):
                    observed_run_count = len(run_payload)
                    if run_payload and isinstance(run_payload[0], dict):
                        latest_run_status = run_payload[0].get("status")
                details["observed_run_count"] = observed_run_count
                details["latest_run_status"] = latest_run_status
                ok = run_status == 200 and latest_run_status in PASSING_CRAWL_STATUSES
            _append_result(
                checks,
                name="source_crawl",
                ok=ok,
                status_code=status,
                details=details,
            )
        except Exception as exc:
            _append_result(checks, name="source_crawl", ok=False, error=str(exc))

    selected_event_id = event_id or _discover_event_id(json_request)
    if selected_event_id is None:
        _append_result(
            checks,
            name="event_detail",
            ok=True,
            skipped=True,
            details={"reason": "no_event_id_available"},
        )
        _append_result(
            checks,
            name="event_transitions",
            ok=True,
            skipped=True,
            details={"reason": "no_event_id_available"},
        )
    else:
        _check_json_endpoint(
            checks,
            json_request,
            name="event_detail",
            path=f"/api/v1/events/{selected_event_id}",
            details_builder=_build_event_details,
        )
        _check_json_endpoint(
            checks,
            json_request,
            name="event_transitions",
            path=f"/api/v1/events/{selected_event_id}/transitions",
            details_builder=lambda payload: (
                {
                    "transition_count": len(payload),
                }
                if isinstance(payload, list)
                else {}
            ),
        )

    for name, path, details_builder in (
        ("review_workbench", "/api/v1/review/workbench", _build_workbench_details),
        ("knowledge_workbench", "/api/v1/knowledge/workbench", _build_workbench_details),
        ("llm_resilience", "/api/v1/ops/llm/resilience", _build_llm_resilience_details),
        (
            "manual_audits_summary",
            "/api/v1/ops/manual-audits/summary",
            _build_manual_audit_details,
        ),
        ("qa_summary", "/api/v1/qa/summary", _build_qa_details),
        ):
        _check_json_endpoint(
            checks,
            json_request,
            name=name,
            path=path,
            details_builder=details_builder,
        )

    try:
        status, payload = json_request(
            "/api/v1/agent/run",
            "POST",
            {
                "query": "飞书表格地址是什么",
                "countries": [],
                "channel": "api",
            },
        )
        details = _build_agent_bitable_workspace_details(payload)
        answer = str(payload.get("answer") or "") if isinstance(payload, dict) else ""
        ok = (
            status == 200
            and "总入口" in answer
            and "技术表" in answer
            and "运营表" in answer
            and "时间线表" in answer
            and "?table=" in answer
        )
        _append_result(
            checks,
            name="agent_query_bitable_workspace",
            ok=ok,
            status_code=status,
            details=details,
        )
    except Exception as exc:
        _append_result(checks, name="agent_query_bitable_workspace", ok=False, error=str(exc))

    try:
        status, payload = json_request(
            "/api/v1/agent/run",
            "POST",
            {
                "query": "肯尼亚最近有哪些博彩监管政策变化",
                "countries": ["KE"],
                "channel": "api",
            },
        )
        answer = str(payload.get("answer") or "") if isinstance(payload, dict) else ""
        trace = dict(payload.get("trace") or {}) if isinstance(payload, dict) else {}
        _append_result(
            checks,
            name="agent_query_daily_briefing",
            ok=(
                status == 200
                and payload.get("selected_skill") == "latest_news"
                and str(trace.get("focus_type") or "") == "briefing"
                and str(trace.get("data_surface") or "") == "daily_briefing"
                and "重点关注" in answer
            ),
            status_code=status,
            details=_build_agent_trace_details(payload),
        )
    except Exception as exc:
        _append_result(checks, name="agent_query_daily_briefing", ok=False, error=str(exc))

    try:
        status, payload = json_request(
            "/api/v1/agent/run",
            "POST",
            {
                "query": "这条再详细说一下",
                "countries": [],
                "channel": "api",
            },
        )
        answer = str(payload.get("answer") or "") if isinstance(payload, dict) else ""
        trace = dict(payload.get("trace") or {}) if isinstance(payload, dict) else {}
        _append_result(
            checks,
            name="agent_query_unbound_followup",
            ok=(
                status == 200
                and payload.get("selected_skill") == "abstain"
                and str(trace.get("resolved_domain") or "") == "abstain"
                and float(trace.get("ambiguity_score") or 0.0) >= 0.8
                and "无法基于安全且明确的证据" in answer
            ),
            status_code=status,
            details=_build_agent_trace_details(payload),
        )
    except Exception as exc:
        _append_result(checks, name="agent_query_unbound_followup", ok=False, error=str(exc))

    if read_only:
        _append_result(
            checks,
            name="llm_circuit_breaker_reset",
            ok=True,
            skipped=True,
            details={"reason": "read_only_mode"},
        )
        _append_result(
            checks,
            name="reports_generate",
            ok=True,
            skipped=True,
            details={"reason": "read_only_mode"},
        )
    else:
        _check_json_endpoint(
            checks,
            json_request,
            name="llm_circuit_breaker_reset",
            path="/api/v1/ops/llm/circuit-breakers/reset",
            method="POST",
            details_builder=lambda payload: (
                {
                    "reset_count": payload.get("reset_count"),
                }
                if isinstance(payload, dict)
                else {}
            ),
        )
        _check_json_endpoint(
            checks,
            json_request,
            name="reports_generate",
            path="/api/v1/reports/generate",
            method="POST",
            payload={
                "report_type": "daily",
                "generation_trigger": "uat.smoke",
            },
            details_builder=_build_report_generation_details,
        )
    _check_json_endpoint(
        checks,
        json_request,
        name="reports_latest",
        path=REPORT_LATEST_PATH,
        details_builder=_build_latest_report_details,
    )

    return UATSmokeReport(checks=checks)


def format_uat_smoke_report(report: UATSmokeReport) -> str:
    lines = [
        (
            "UAT smoke: "
            f"passed={report.passed_checks} "
            f"failed={report.failed_checks} "
            f"skipped={report.skipped_checks} "
            f"total={report.total_checks}"
        )
    ]
    for item in report.checks:
        if item.skipped:
            status_label = "SKIP"
        elif item.ok:
            status_label = "PASS"
        else:
            status_label = "FAIL"
        details = []
        if item.status_code is not None:
            details.append(f"status={item.status_code}")
        if item.error:
            details.append(f"error={item.error}")
        elif item.details:
            details.append(json.dumps(item.details, ensure_ascii=False, sort_keys=True))
        suffix = f" ({'; '.join(details)})" if details else ""
        lines.append(f"- [{status_label}] {item.name}{suffix}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run operational UAT smoke checks.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("PI_UAT_BASE_URL", "http://localhost:8000"),
        help="Base URL for the Policy Insight API.",
    )
    parser.add_argument("--source-id", default=os.getenv("PI_UAT_SOURCE_ID"))
    parser.add_argument("--event-id", default=os.getenv("PI_UAT_EVENT_ID"))
    parser.add_argument("--api-key", default=os.getenv("INTERNAL_API_KEY"))
    parser.add_argument(
        "--operator-id",
        default=os.getenv("PI_UAT_OPERATOR_ID") or os.getenv("OPS_OPERATOR_ID"),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Per-request timeout in seconds.",
    )
    parser.add_argument(
        "--crawl-wait-seconds",
        type=float,
        default=10.0,
        help="Wait time before polling crawl runs.",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Run only production-safe read-only checks and skip write-side probes.",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Print only the JSON report.",
    )
    args = parser.parse_args()

    report = run_uat_smoke(
        args.base_url,
        source_id=args.source_id,
        event_id=args.event_id,
        api_key=args.api_key,
        operator_id=args.operator_id,
        timeout=args.timeout,
        crawl_wait_seconds=args.crawl_wait_seconds,
        read_only=args.read_only,
    )
    if not args.json_only:
        print(format_uat_smoke_report(report))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    raise SystemExit(1 if report.failed_checks else 0)


if __name__ == "__main__":
    main()
