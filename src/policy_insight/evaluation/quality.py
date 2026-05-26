from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import uuid4

from policy_insight.domain.enums import CountryCode, CrawlMethod, SourceTier
from policy_insight.models.source import Source
from policy_insight.services.cleaning_service import (
    CleanedDocument,
    evaluate_cleaning_pipeline,
    extract_cleaned_document,
)
from policy_insight.services.relevance_service import RelevanceResult


@dataclass(slots=True)
class SampleAssertion:
    field: str
    passed: bool
    expected: object
    actual: object


@dataclass(slots=True)
class SampleEvaluationResult:
    sample_id: str
    source_name: str
    cleaning_assertions: list[SampleAssertion]
    pipeline_assertions: list[SampleAssertion]
    relevance_assertions: list[SampleAssertion]

    @property
    def passed(self) -> bool:
        assertions = self.cleaning_assertions + self.pipeline_assertions + self.relevance_assertions
        return all(assertion.passed for assertion in assertions)


@dataclass(slots=True)
class AssertionStats:
    total_assertions: int
    passed_assertions: int
    failed_assertions: int
    failed_fields: dict[str, int]

    def to_dict(self) -> dict[str, object]:
        return {
            "total_assertions": self.total_assertions,
            "passed_assertions": self.passed_assertions,
            "failed_assertions": self.failed_assertions,
            "failed_fields": dict(self.failed_fields),
        }


@dataclass(slots=True)
class SourceStats:
    source_name: str
    total_samples: int
    passed_samples: int
    failed_samples: int
    total_assertions: int
    failed_assertions: int

    def to_dict(self) -> dict[str, object]:
        return {
            "source_name": self.source_name,
            "total_samples": self.total_samples,
            "passed_samples": self.passed_samples,
            "failed_samples": self.failed_samples,
            "total_assertions": self.total_assertions,
            "failed_assertions": self.failed_assertions,
        }


@dataclass(slots=True)
class QualityEvaluationReport:
    sample_results: list[SampleEvaluationResult]

    def _assertion_stats(self, field_name: str) -> AssertionStats:
        total_assertions = 0
        passed_assertions = 0
        failed_fields: dict[str, int] = {}
        for result in self.sample_results:
            assertions = getattr(result, field_name)
            total_assertions += len(assertions)
            for assertion in assertions:
                if assertion.passed:
                    passed_assertions += 1
                    continue
                failed_fields[assertion.field] = failed_fields.get(assertion.field, 0) + 1
        return AssertionStats(
            total_assertions=total_assertions,
            passed_assertions=passed_assertions,
            failed_assertions=total_assertions - passed_assertions,
            failed_fields=failed_fields,
        )

    @property
    def total_samples(self) -> int:
        return len(self.sample_results)

    @property
    def passed_samples(self) -> int:
        return sum(1 for result in self.sample_results if result.passed)

    @property
    def failed_samples(self) -> int:
        return self.total_samples - self.passed_samples

    @property
    def total_assertions(self) -> int:
        return sum(
            len(result.cleaning_assertions)
            + len(result.pipeline_assertions)
            + len(result.relevance_assertions)
            for result in self.sample_results
        )

    @property
    def passed_assertions(self) -> int:
        return sum(
            sum(
                1
                for assertion in (
                    result.cleaning_assertions
                    + result.pipeline_assertions
                    + result.relevance_assertions
                )
                if assertion.passed
            )
            for result in self.sample_results
        )

    @property
    def failed_assertions(self) -> int:
        return self.total_assertions - self.passed_assertions

    @property
    def cleaning_stats(self) -> AssertionStats:
        return self._assertion_stats("cleaning_assertions")

    @property
    def pipeline_stats(self) -> AssertionStats:
        return self._assertion_stats("pipeline_assertions")

    @property
    def relevance_stats(self) -> AssertionStats:
        return self._assertion_stats("relevance_assertions")

    @property
    def source_stats(self) -> list[SourceStats]:
        grouped: dict[str, dict[str, int]] = {}
        for result in self.sample_results:
            bucket = grouped.setdefault(
                result.source_name,
                {
                    "total_samples": 0,
                    "passed_samples": 0,
                    "failed_samples": 0,
                    "total_assertions": 0,
                    "failed_assertions": 0,
                },
            )
            bucket["total_samples"] += 1
            if result.passed:
                bucket["passed_samples"] += 1
            else:
                bucket["failed_samples"] += 1
            assertions = (
                result.cleaning_assertions
                + result.pipeline_assertions
                + result.relevance_assertions
            )
            bucket["total_assertions"] += len(assertions)
            bucket["failed_assertions"] += sum(
                1 for assertion in assertions if not assertion.passed
            )

        return [
            SourceStats(source_name=source_name, **stats)
            for source_name, stats in sorted(grouped.items())
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_samples": self.total_samples,
            "passed_samples": self.passed_samples,
            "failed_samples": self.failed_samples,
            "total_assertions": self.total_assertions,
            "passed_assertions": self.passed_assertions,
            "failed_assertions": self.failed_assertions,
            "dimensions": {
                "cleaning": self.cleaning_stats.to_dict(),
                "pipeline": self.pipeline_stats.to_dict(),
                "relevance": self.relevance_stats.to_dict(),
            },
            "source_breakdown": [item.to_dict() for item in self.source_stats],
            "samples": [
                {
                    "sample_id": result.sample_id,
                    "source_name": result.source_name,
                    "passed": result.passed,
                    "cleaning_assertions": [
                        {
                            "field": assertion.field,
                            "passed": assertion.passed,
                            "expected": assertion.expected,
                            "actual": assertion.actual,
                        }
                        for assertion in result.cleaning_assertions
                    ],
                    "pipeline_assertions": [
                        {
                            "field": assertion.field,
                            "passed": assertion.passed,
                            "expected": assertion.expected,
                            "actual": assertion.actual,
                        }
                        for assertion in result.pipeline_assertions
                    ],
                    "relevance_assertions": [
                        {
                            "field": assertion.field,
                            "passed": assertion.passed,
                            "expected": assertion.expected,
                            "actual": assertion.actual,
                        }
                        for assertion in result.relevance_assertions
                    ],
                }
                for result in self.sample_results
            ],
        }


@dataclass(slots=True)
class PipelineEvaluation:
    state: str
    relevance: RelevanceResult | None
    should_continue: bool


def _coerce_country(value: object) -> CountryCode | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return CountryCode(value.strip().upper())
    except ValueError:
        return None


def _coerce_source_tier(value: object) -> SourceTier:
    return SourceTier(str(value).strip().lower())


def _coerce_crawl_method(value: object) -> CrawlMethod:
    return CrawlMethod(str(value).strip().lower())


def _build_source(sample: dict[str, Any]) -> Source:
    source_data = dict(sample.get("source") or {})
    return Source(
        id=uuid4(),
        name=str(source_data.get("name") or f"Sample {sample.get('id', 'source')}"),
        base_url=str(source_data.get("base_url") or "https://example.com"),
        source_tier=_coerce_source_tier(source_data.get("source_tier") or SourceTier.T3.value),
        weight=Decimal("1.0"),
        country=_coerce_country(source_data.get("country")),
        crawl_method=_coerce_crawl_method(
            source_data.get("crawl_method") or CrawlMethod.CRAWLER.value
        ),
        crawl_interval_hours=int(source_data.get("crawl_interval_hours") or 4),
        crawl_config=dict(source_data.get("crawl_config") or {}),
    )


def load_quality_samples(path: str | None = None) -> list[dict[str, Any]]:
    if path:
        sample_root = Path(path).resolve().parent
        payload = json.loads(Path(path).read_text(encoding="utf-8"))

        def read_relative(file_path: str) -> str:
            return (sample_root / file_path).read_text(encoding="utf-8")
    else:
        fixture_root = files("policy_insight.evaluation.fixtures")
        fixture_path = fixture_root.joinpath("quality_samples.json")
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))

        def read_relative(file_path: str) -> str:
            return fixture_root.joinpath(file_path).read_text(encoding="utf-8")

    samples = list(payload.get("samples") or [])
    for sample in samples:
        raw_html_path = sample.get("raw_html_path")
        if isinstance(raw_html_path, str) and raw_html_path.strip() and not sample.get("raw_html"):
            sample["raw_html"] = read_relative(raw_html_path.strip())
    return samples


def _assert_equal(field: str, expected: object, actual: object) -> SampleAssertion:
    return SampleAssertion(field=field, passed=expected == actual, expected=expected, actual=actual)


def _evaluate_cleaning(
    cleaned: CleanedDocument,
    expected: dict[str, Any],
) -> list[SampleAssertion]:
    assertions: list[SampleAssertion] = []
    if "title" in expected:
        assertions.append(_assert_equal("title", expected["title"], cleaned.title))
    if "author" in expected:
        assertions.append(_assert_equal("author", expected["author"], cleaned.author))
    if "published_at" in expected:
        actual = cleaned.published_at.isoformat() if cleaned.published_at is not None else None
        assertions.append(_assert_equal("published_at", expected["published_at"], actual))
    for snippet in expected.get("clean_text_contains", []):
        assertions.append(
            SampleAssertion(
                field="clean_text_contains",
                passed=str(snippet) in cleaned.clean_text,
                expected=snippet,
                actual=cleaned.clean_text,
            )
        )
    for snippet in expected.get("clean_text_excludes", []):
        assertions.append(
            SampleAssertion(
                field="clean_text_excludes",
                passed=str(snippet) not in cleaned.clean_text,
                expected=snippet,
                actual=cleaned.clean_text,
            )
        )
    return assertions


def _evaluate_relevance(
    relevance: RelevanceResult | None,
    expected: dict[str, Any],
) -> list[SampleAssertion]:
    assertions: list[SampleAssertion] = []
    if relevance is None:
        if "label" in expected:
            assertions.append(_assert_equal("label", expected["label"], None))
        if "countries" in expected:
            assertions.append(_assert_equal("countries", list(expected["countries"]), []))
        if "event_type_hint" in expected:
            assertions.append(_assert_equal("event_type_hint", expected["event_type_hint"], None))
        return assertions
    if "label" in expected:
        assertions.append(_assert_equal("label", expected["label"], relevance.label.value))
    if "countries" in expected:
        assertions.append(
            _assert_equal(
                "countries",
                list(expected["countries"]),
                [country.value for country in relevance.countries],
            )
        )
    if "event_type_hint" in expected:
        actual = relevance.event_type_hint.value if relevance.event_type_hint is not None else None
        assertions.append(_assert_equal("event_type_hint", expected["event_type_hint"], actual))
    return assertions


def _evaluate_pipeline(
    source: Source,
    cleaned: CleanedDocument,
    *,
    use_llm: bool,
) -> PipelineEvaluation:
    decision, relevance = evaluate_cleaning_pipeline(
        cleaned,
        source=source,
        use_llm=use_llm,
    )
    return PipelineEvaluation(
        state=decision.state.value,
        relevance=relevance,
        should_continue=decision.should_continue,
    )


def _evaluate_pipeline_assertions(
    pipeline: PipelineEvaluation,
    expected: dict[str, Any],
) -> list[SampleAssertion]:
    assertions: list[SampleAssertion] = []
    if "state" in expected:
        assertions.append(_assert_equal("pipeline_state", expected["state"], pipeline.state))
    if "should_continue" in expected:
        assertions.append(
            _assert_equal(
                "pipeline_should_continue",
                expected["should_continue"],
                pipeline.should_continue,
            )
        )
    if "relevance_label" in expected:
        actual = pipeline.relevance.label.value if pipeline.relevance is not None else None
        assertions.append(
            _assert_equal("pipeline_relevance_label", expected["relevance_label"], actual)
        )
    return assertions


def evaluate_quality_samples(
    samples: list[dict[str, Any]] | None = None,
    *,
    use_llm: bool = False,
    path: str | None = None,
) -> QualityEvaluationReport:
    sample_results: list[SampleEvaluationResult] = []
    evaluated_samples = samples if samples is not None else load_quality_samples(path)
    for sample in evaluated_samples:
        source = _build_source(sample)
        metadata = dict(sample.get("metadata") or {})
        cleaned = extract_cleaned_document(
            str(sample.get("raw_html") or ""),
            source,
            metadata=metadata,
        )
        pipeline = _evaluate_pipeline(source, cleaned, use_llm=use_llm)
        sample_results.append(
            SampleEvaluationResult(
                sample_id=str(sample.get("id") or "unknown"),
                source_name=str(source.name),
                cleaning_assertions=_evaluate_cleaning(
                    cleaned,
                    dict(sample.get("expected_cleaning") or {}),
                ),
                pipeline_assertions=_evaluate_pipeline_assertions(
                    pipeline,
                    dict(sample.get("expected_pipeline") or {}),
                ),
                relevance_assertions=_evaluate_relevance(
                    pipeline.relevance,
                    dict(sample.get("expected_relevance") or {}),
                ),
            )
        )
    return QualityEvaluationReport(sample_results=sample_results)


def format_quality_report(report: QualityEvaluationReport) -> str:
    failure_fields: dict[str, int] = {}
    for stats in (
        report.cleaning_stats,
        report.pipeline_stats,
        report.relevance_stats,
    ):
        for field, count in stats.failed_fields.items():
            failure_fields[field] = failure_fields.get(field, 0) + count

    lines = [
        (
            "Quality evaluation: "
            f"samples={report.total_samples} "
            f"passed={report.passed_samples} failed={report.failed_samples} "
            f"assertions={report.passed_assertions}/{report.total_assertions}"
        ),
        (
            "Dimensions: "
            f"cleaning={report.cleaning_stats.passed_assertions}/"
            f"{report.cleaning_stats.total_assertions} "
            f"pipeline={report.pipeline_stats.passed_assertions}/"
            f"{report.pipeline_stats.total_assertions} "
            f"relevance={report.relevance_stats.passed_assertions}/"
            f"{report.relevance_stats.total_assertions}"
        ),
        f"Source coverage: sources={len(report.source_stats)}",
        (
            "Failure fields: "
            + (
                ", ".join(f"{field}={count}" for field, count in sorted(failure_fields.items()))
                if failure_fields
                else "none"
            )
        ),
    ]
    for result in report.sample_results:
        lines.append(
            f"- {result.sample_id} [{result.source_name}]: {'PASS' if result.passed else 'FAIL'}"
        )
        for assertion in (
            result.cleaning_assertions + result.pipeline_assertions + result.relevance_assertions
        ):
            if assertion.passed:
                continue
            lines.append(
                f"  {assertion.field}: expected={assertion.expected!r} actual={assertion.actual!r}"
            )
    return "\n".join(lines)
