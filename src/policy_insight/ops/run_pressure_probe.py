from __future__ import annotations

import argparse
import json
import math
import os
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Any

RequestFn = Callable[["PressureEndpoint", float], "PressureAttemptResult"]


@dataclass(slots=True)
class PressureEndpoint:
    name: str
    path: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PressureAttemptResult:
    endpoint_name: str
    status_code: int | None
    latency_ms: int
    response_bytes: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status_code == 200 and self.error is None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"ok": self.ok}


@dataclass(slots=True)
class EndpointPressureSummary:
    name: str
    path: str
    method: str
    total_requests: int
    passed_requests: int
    failed_requests: int
    success_rate: float
    average_latency_ms: float
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    max_latency_ms: int
    average_response_bytes: float
    status_counts: dict[str, int] = field(default_factory=dict)
    error_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PressureThresholds:
    max_failure_rate: float
    max_p95_latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PressureProbeReport:
    concurrency: int
    requests_per_endpoint: int
    total_requests: int
    passed_requests: int
    failed_requests: int
    failure_rate: float
    average_latency_ms: float
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    max_latency_ms: int
    thresholds: PressureThresholds
    passed: bool
    threshold_failures: list[str] = field(default_factory=list)
    endpoints: list[EndpointPressureSummary] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "concurrency": self.concurrency,
            "requests_per_endpoint": self.requests_per_endpoint,
            "total_requests": self.total_requests,
            "passed_requests": self.passed_requests,
            "failed_requests": self.failed_requests,
            "failure_rate": self.failure_rate,
            "average_latency_ms": self.average_latency_ms,
            "p50_latency_ms": self.p50_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "max_latency_ms": self.max_latency_ms,
            "thresholds": self.thresholds.to_dict(),
            "passed": self.passed,
            "threshold_failures": list(self.threshold_failures),
            "endpoints": [item.to_dict() for item in self.endpoints],
        }


def _headers(api_key: str | None, operator_id: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api_key:
        headers["X-API-Key"] = api_key
    if operator_id:
        headers["X-Operator-Id"] = operator_id
    return headers


def _default_endpoints(
    *,
    api_key: str | None,
    operator_id: str | None,
    review_operator_id: str | None,
    ops_operator_id: str | None,
) -> list[PressureEndpoint]:
    effective_review_operator = review_operator_id or operator_id
    effective_ops_operator = ops_operator_id or operator_id
    public_headers = _headers(None, None)
    review_headers = _headers(api_key, effective_review_operator)
    ops_headers = _headers(api_key, effective_ops_operator)
    return [
        PressureEndpoint("health_live", "/health/live", headers=public_headers),
        PressureEndpoint("health_ready", "/health/ready", headers=public_headers),
        PressureEndpoint("metrics", "/metrics", headers=public_headers),
        PressureEndpoint("events_latest", "/api/v1/events?limit=5", headers=public_headers),
        PressureEndpoint(
            "source_dashboard",
            "/api/v1/sources/dashboard?problem_source_limit=5&recent_runs_limit=5",
            headers=ops_headers,
        ),
        PressureEndpoint("review_workbench", "/api/v1/review/workbench", headers=review_headers),
        PressureEndpoint(
            "knowledge_workbench",
            "/api/v1/knowledge/workbench",
            headers=review_headers,
        ),
        PressureEndpoint(
            "llm_resilience",
            "/api/v1/ops/llm/resilience",
            headers=ops_headers,
        ),
        PressureEndpoint("qa_summary", "/api/v1/qa/summary", headers=public_headers),
    ]


def _percentile(values: list[int], percentile: float) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    rank = max(1, math.ceil((percentile / 100) * len(sorted_values)))
    index = min(len(sorted_values) - 1, rank - 1)
    return float(sorted_values[index])


def _average(values: list[int]) -> float:
    if not values:
        return 0.0
    return round(sum(values) / len(values), 2)


def _request_factory(base_url: str) -> RequestFn:
    normalized_base_url = base_url.rstrip("/")

    def request(endpoint: PressureEndpoint, timeout: float) -> PressureAttemptResult:
        request = urllib.request.Request(
            normalized_base_url + endpoint.path,
            method=endpoint.method,
            headers=dict(endpoint.headers),
        )
        started_at = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
                return PressureAttemptResult(
                    endpoint_name=endpoint.name,
                    status_code=response.status,
                    latency_ms=latency_ms,
                    response_bytes=len(body),
                )
        except urllib.error.HTTPError as exc:
            body = exc.read()
            latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
            return PressureAttemptResult(
                endpoint_name=endpoint.name,
                status_code=exc.code,
                latency_ms=latency_ms,
                response_bytes=len(body),
            )
        except Exception as exc:
            latency_ms = max(0, int((time.perf_counter() - started_at) * 1000))
            return PressureAttemptResult(
                endpoint_name=endpoint.name,
                status_code=None,
                latency_ms=latency_ms,
                error=str(exc),
            )

    return request


def _summarize_endpoint(
    endpoint: PressureEndpoint,
    attempts: list[PressureAttemptResult],
) -> EndpointPressureSummary:
    latencies = [item.latency_ms for item in attempts]
    response_sizes = [item.response_bytes for item in attempts]
    passed_requests = sum(1 for item in attempts if item.ok)
    failed_requests = len(attempts) - passed_requests
    status_counter = Counter(
        str(item.status_code) if item.status_code is not None else "transport_error"
        for item in attempts
    )
    error_counter = Counter(item.error for item in attempts if item.error)
    return EndpointPressureSummary(
        name=endpoint.name,
        path=endpoint.path,
        method=endpoint.method,
        total_requests=len(attempts),
        passed_requests=passed_requests,
        failed_requests=failed_requests,
        success_rate=round((passed_requests / len(attempts)) if attempts else 0.0, 4),
        average_latency_ms=_average(latencies),
        p50_latency_ms=_percentile(latencies, 50),
        p95_latency_ms=_percentile(latencies, 95),
        max_latency_ms=max(latencies) if latencies else 0,
        average_response_bytes=_average(response_sizes),
        status_counts=dict(status_counter),
        error_counts=dict(error_counter),
    )


def run_pressure_probe(
    base_url: str,
    *,
    api_key: str | None = None,
    operator_id: str | None = None,
    review_operator_id: str | None = None,
    ops_operator_id: str | None = None,
    timeout: float = 15.0,
    concurrency: int = 8,
    requests_per_endpoint: int = 20,
    max_failure_rate: float = 0.0,
    max_p95_latency_ms: float | None = None,
    endpoints: list[PressureEndpoint] | None = None,
    request_fn: RequestFn | None = None,
) -> PressureProbeReport:
    selected_endpoints = endpoints or _default_endpoints(
        api_key=api_key,
        operator_id=operator_id,
        review_operator_id=review_operator_id,
        ops_operator_id=ops_operator_id,
    )
    request = request_fn or _request_factory(base_url)
    attempts_by_endpoint = {endpoint.name: [] for endpoint in selected_endpoints}
    scheduled_endpoints = [
        endpoint for endpoint in selected_endpoints for _ in range(max(1, requests_per_endpoint))
    ]

    def execute(endpoint: PressureEndpoint) -> PressureAttemptResult:
        try:
            return request(endpoint, timeout)
        except Exception as exc:
            return PressureAttemptResult(
                endpoint_name=endpoint.name,
                status_code=None,
                latency_ms=0,
                error=str(exc),
            )

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as executor:
        futures = [executor.submit(execute, endpoint) for endpoint in scheduled_endpoints]
        for future in as_completed(futures):
            attempt = future.result()
            attempts_by_endpoint.setdefault(attempt.endpoint_name, []).append(attempt)

    endpoint_summaries = [
        _summarize_endpoint(endpoint, attempts_by_endpoint.get(endpoint.name, []))
        for endpoint in selected_endpoints
    ]
    all_attempts = [
        attempt
        for endpoint in selected_endpoints
        for attempt in attempts_by_endpoint.get(endpoint.name, [])
    ]
    all_latencies = [item.latency_ms for item in all_attempts]
    total_requests = len(all_attempts)
    passed_requests = sum(1 for item in all_attempts if item.ok)
    failed_requests = total_requests - passed_requests
    failure_rate = round((failed_requests / total_requests) if total_requests else 0.0, 4)
    thresholds = PressureThresholds(
        max_failure_rate=max(0.0, max_failure_rate),
        max_p95_latency_ms=max_p95_latency_ms,
    )

    threshold_failures: list[str] = []
    if failure_rate > thresholds.max_failure_rate:
        threshold_failures.append(
            f"overall failure_rate {failure_rate:.4f} > {thresholds.max_failure_rate:.4f}"
        )

    overall_p95 = _percentile(all_latencies, 95)
    if thresholds.max_p95_latency_ms is not None and overall_p95 is not None:
        if overall_p95 > thresholds.max_p95_latency_ms:
            threshold_failures.append(
                f"overall p95_latency_ms {overall_p95:.2f} > {thresholds.max_p95_latency_ms:.2f}"
            )

    if thresholds.max_p95_latency_ms is not None:
        for item in endpoint_summaries:
            if item.p95_latency_ms is None:
                continue
            if item.p95_latency_ms > thresholds.max_p95_latency_ms:
                threshold_failures.append(
                    f"{item.name} p95_latency_ms {item.p95_latency_ms:.2f} > "
                    f"{thresholds.max_p95_latency_ms:.2f}"
                )

    return PressureProbeReport(
        concurrency=max(1, concurrency),
        requests_per_endpoint=max(1, requests_per_endpoint),
        total_requests=total_requests,
        passed_requests=passed_requests,
        failed_requests=failed_requests,
        failure_rate=failure_rate,
        average_latency_ms=_average(all_latencies),
        p50_latency_ms=_percentile(all_latencies, 50),
        p95_latency_ms=overall_p95,
        max_latency_ms=max(all_latencies) if all_latencies else 0,
        thresholds=thresholds,
        passed=not threshold_failures,
        threshold_failures=threshold_failures,
        endpoints=endpoint_summaries,
    )


def format_pressure_probe_report(report: PressureProbeReport) -> str:
    lines = [
        (
            "Pressure probe: "
            f"passed={'yes' if report.passed else 'no'} "
            f"requests={report.total_requests} "
            f"failed={report.failed_requests} "
            f"failure_rate={report.failure_rate:.2%} "
            f"p95={report.p95_latency_ms if report.p95_latency_ms is not None else 'n/a'}ms "
            f"concurrency={report.concurrency}"
        )
    ]
    for failure in report.threshold_failures:
        lines.append(f"- [FAIL] {failure}")
    for item in report.endpoints:
        lines.append(
            "- "
            f"{item.name}: success_rate={item.success_rate:.2%} "
            f"p95={item.p95_latency_ms if item.p95_latency_ms is not None else 'n/a'}ms "
            f"max={item.max_latency_ms}ms "
            f"status={json.dumps(item.status_counts, ensure_ascii=False, sort_keys=True)}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a read-only HTTP pressure probe.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("PI_UAT_BASE_URL", "http://localhost:8000"),
        help="Base URL for the Policy Insight API.",
    )
    parser.add_argument("--api-key", default=os.getenv("INTERNAL_API_KEY"))
    parser.add_argument(
        "--operator-id",
        default=os.getenv("PI_UAT_OPERATOR_ID") or os.getenv("OPS_OPERATOR_ID"),
    )
    parser.add_argument(
        "--review-operator-id",
        default=os.getenv("REVIEW_OPERATOR_ID"),
    )
    parser.add_argument(
        "--ops-operator-id",
        default=os.getenv("OPS_OPERATOR_ID"),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request timeout in seconds.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=8,
        help="Number of concurrent worker threads.",
    )
    parser.add_argument(
        "--requests-per-endpoint",
        type=int,
        default=20,
        help="How many requests to send to each default endpoint.",
    )
    parser.add_argument(
        "--max-failure-rate",
        type=float,
        default=0.0,
        help="Fail the run when overall failure rate exceeds this ratio.",
    )
    parser.add_argument(
        "--max-p95-latency-ms",
        type=float,
        default=None,
        help="Optional p95 latency threshold in milliseconds.",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Print only the JSON report.",
    )
    args = parser.parse_args()

    report = run_pressure_probe(
        args.base_url,
        api_key=args.api_key,
        operator_id=args.operator_id,
        review_operator_id=args.review_operator_id,
        ops_operator_id=args.ops_operator_id,
        timeout=args.timeout,
        concurrency=args.concurrency,
        requests_per_endpoint=args.requests_per_endpoint,
        max_failure_rate=args.max_failure_rate,
        max_p95_latency_ms=args.max_p95_latency_ms,
    )
    if not args.json_only:
        print(format_pressure_probe_report(report))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    raise SystemExit(0 if report.passed else 1)


if __name__ == "__main__":
    main()
