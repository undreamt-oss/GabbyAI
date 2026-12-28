# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Copyright 2026-present Gabby Contributors.

"""Deterministic, stateless agent regression evaluations."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .agent import Agent
from .runtime import ExecutionResult

MAX_EVALUATION_CASES = 1_000
MAX_EVALUATION_RUNS = 10_000
MAX_EVALUATION_DATASET_BYTES = 10 * 1024 * 1024
MAX_EVALUATION_CASE_BYTES = 1024 * 1024
MAX_EVALUATION_EXPECTATIONS_PER_CASE = 1_000
MAX_EVALUATION_EXPECTATIONS = 10_000
MAX_REPORTED_TOOL_CALLS = 20
MAX_REPORTED_TOOL_NAME_CHARS = 64
MAX_EVALUATION_REPEATS = 100
MAX_EXPECTED_CITATIONS_PER_CASE = 100
_SOURCE_CITATION = re.compile(r"\[source:([^\]\r\n]{1,256})\]")
_NO_STRUCTURED_EXPECTATION = object()
_CASE_FIELDS = frozenset(
    {
        "id",
        "input",
        "context",
        "memory",
        "metadata",
        "expected_output",
        "expected_error_type",
        "expected_tier1_violation",
        "expected_tier2_violation",
        "expected_fallback_applied",
        "expected_escalation_triggered",
        "expected_recovery_success",
        "expected_structured_output",
        "expected_contains",
        "expected_citations",
        "required_tools",
        "forbidden_tools",
    }
)


class EvaluationError(ValueError):
    """An evaluation dataset or suite is invalid."""


@dataclass(frozen=True)
class EvaluationCase:
    """One isolated run request and its output, tool, or expected-error contract."""

    id: str
    input: str
    context: dict[str, Any] = field(default_factory=dict)
    memory: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    expected_output: str | None = None
    expected_contains: tuple[str, ...] = ()
    expected_citations: tuple[str, ...] | None = None
    required_tools: tuple[str, ...] = ()
    forbidden_tools: tuple[str, ...] = ()
    expected_structured_output: Any = field(default=_NO_STRUCTURED_EXPECTATION, repr=False)
    expected_error_type: str | None = None
    expected_tier1_violation: bool | None = None
    expected_tier2_violation: bool | None = None
    expected_fallback_applied: bool | None = None
    expected_recovery_success: bool | None = None
    expected_escalation_triggered: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip() or len(self.id) > 256:
            raise EvaluationError("evaluation case id must contain 1 through 256 characters")
        if not isinstance(self.input, str) or not 1 <= len(self.input) <= 100_000:
            raise EvaluationError("evaluation case input must contain 1 through 100000 characters")
        for name in ("context", "memory", "metadata"):
            value = getattr(self, name)
            if not isinstance(value, dict):
                raise EvaluationError(f"evaluation case {name} must be a JSON object")
            try:
                encoded = json.dumps(
                    value,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
                raise EvaluationError(
                    f"evaluation case {name} must contain finite JSON values"
                ) from None
            if len(encoded) > MAX_EVALUATION_CASE_BYTES:
                raise EvaluationError(
                    f"evaluation case {name} exceeds {MAX_EVALUATION_CASE_BYTES} bytes"
                )
            try:
                snapshot = json.loads(encoded)
            except (json.JSONDecodeError, RecursionError):
                raise EvaluationError(f"evaluation case {name} is not valid JSON") from None
            object.__setattr__(self, name, snapshot)
        if self.expected_output is not None and not isinstance(self.expected_output, str):
            raise EvaluationError("expected_output must be a string when provided")
        if self.expected_error_type is not None and (
            not isinstance(self.expected_error_type, str)
            or not self.expected_error_type.strip()
            or len(self.expected_error_type) > 128
        ):
            raise EvaluationError("expected_error_type must contain 1 through 128 characters")
        for name in (
            "expected_tier1_violation",
            "expected_tier2_violation",
            "expected_fallback_applied",
            "expected_escalation_triggered",
            "expected_recovery_success",
        ):
            if getattr(self, name) is not None and not isinstance(getattr(self, name), bool):
                raise EvaluationError(f"{name} must be a boolean when provided")
        if self.expected_structured_output is not _NO_STRUCTURED_EXPECTATION:
            try:
                structured_bytes = json.dumps(
                    self.expected_structured_output,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
                if len(structured_bytes) > MAX_EVALUATION_CASE_BYTES:
                    raise EvaluationError(
                        f"expected_structured_output exceeds {MAX_EVALUATION_CASE_BYTES} bytes"
                    )
                structured_snapshot = json.loads(structured_bytes)
            except EvaluationError:
                raise
            except (
                TypeError,
                ValueError,
                UnicodeEncodeError,
                json.JSONDecodeError,
                RecursionError,
            ):
                raise EvaluationError(
                    "expected_structured_output must contain finite JSON values"
                ) from None
            object.__setattr__(self, "expected_structured_output", structured_snapshot)
        for name in ("expected_contains", "required_tools", "forbidden_tools"):
            values = getattr(self, name)
            if not isinstance(values, tuple) or any(
                not isinstance(value, str) or not value for value in values
            ):
                raise EvaluationError(f"{name} must be a tuple of non-empty strings")
        if self.expected_citations is not None:
            if not isinstance(self.expected_citations, tuple) or any(
                not isinstance(value, str)
                or not value.strip()
                or len(value) > 256
                or "]" in value
                or "\n" in value
                or "\r" in value
                for value in self.expected_citations
            ):
                raise EvaluationError(
                    "expected_citations must be a tuple of source labels without closing brackets"
                )
            if len(self.expected_citations) > MAX_EXPECTED_CITATIONS_PER_CASE:
                raise EvaluationError(
                    "expected_citations may contain at most "
                    f"{MAX_EXPECTED_CITATIONS_PER_CASE} labels"
                )
            if len(set(self.expected_citations)) != len(self.expected_citations):
                raise EvaluationError("expected_citations must not repeat source labels")
        if not (
            self.expected_output is not None
            or self.expected_error_type is not None
            or self.expected_tier1_violation is not None
            or self.expected_tier2_violation is not None
            or self.expected_fallback_applied is not None
            or self.expected_escalation_triggered is not None
            or self.expected_recovery_success is not None
            or self.expected_contains
            or self.expected_citations is not None
            or self.expected_structured_output is not _NO_STRUCTURED_EXPECTATION
            or self.required_tools
            or self.forbidden_tools
        ):
            raise EvaluationError("evaluation case must define at least one expectation")
        expectation_count = (
            int(self.expected_output is not None)
            + int(self.expected_error_type is not None)
            + int(self.expected_tier1_violation is not None)
            + int(self.expected_tier2_violation is not None)
            + int(self.expected_fallback_applied is not None)
            + int(self.expected_escalation_triggered is not None)
            + int(self.expected_recovery_success is not None)
            + int(self.expected_structured_output is not _NO_STRUCTURED_EXPECTATION)
            + len(self.expected_contains)
            + (len(self.expected_citations) if self.expected_citations is not None else 0)
            + len(self.required_tools)
            + len(self.forbidden_tools)
        )
        if expectation_count > MAX_EVALUATION_EXPECTATIONS_PER_CASE:
            raise EvaluationError(
                f"evaluation case exceeds {MAX_EVALUATION_EXPECTATIONS_PER_CASE} expectations"
            )
        if self.expected_error_type is not None and expectation_count != 1:
            raise EvaluationError("expected_error_type cannot be combined with other expectations")
        if _case_size(self) > MAX_EVALUATION_CASE_BYTES:
            raise EvaluationError(f"evaluation case exceeds {MAX_EVALUATION_CASE_BYTES} bytes")


@dataclass(frozen=True)
class EvaluationCheck:
    """Outcome of one named deterministic expectation."""

    name: str
    passed: bool


@dataclass(frozen=True)
class EvaluationCaseResult:
    """Bounded metrics, expectation checks, and sanitized execution error type."""

    case_id: str
    checks: tuple[EvaluationCheck, ...]
    duration_ms: float
    trace_id: str | None
    tool_calls: tuple[str, ...]
    tool_call_count: int = 0
    tool_calls_truncated: bool = False
    error_type: str | None = None
    repetition: int = 1
    token_usage: dict[str, int] | None = None
    generation_latency_ms: float | None = None
    verification_latency_ms: float | None = None
    repair_latency_ms: float | None = None
    expected_error_type: str | None = None
    persona_violation: bool | None = None
    repair_triggered: bool | None = None
    fallback_applied: bool | None = None
    escalation_triggered: bool | None = None
    expected_tier1_violation: bool | None = None
    expected_tier2_violation: bool | None = None
    expected_fallback_applied: bool | None = None
    tier1_violation_detected: bool | None = None
    tier2_violation_detected: bool | None = None
    expected_recovery_success: bool | None = None
    recovery_succeeded: bool | None = None
    expected_escalation_triggered: bool | None = None
    expected_citation_count: int | None = None
    cited_citation_count: int | None = None
    retrieved_source_count: int | None = None
    supported_citation_count: int | None = None

    @property
    def passed(self) -> bool:
        """Whether every configured expectation, including an expected error, passed."""
        if self.expected_error_type is not None:
            return self.error_type == self.expected_error_type and all(
                check.passed for check in self.checks
            )
        return self.error_type is None and all(check.passed for check in self.checks)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready result without model output or exception details."""
        return {
            "case_id": self.case_id,
            "repetition": self.repetition,
            "passed": self.passed,
            "checks": [{"name": check.name, "passed": check.passed} for check in self.checks],
            "duration_ms": self.duration_ms,
            "trace_id": self.trace_id,
            "tool_calls": list(self.tool_calls),
            "tool_call_count": self.tool_call_count,
            "tool_calls_truncated": self.tool_calls_truncated,
            "error_type": self.error_type,
            "expected_error_type": self.expected_error_type,
            "token_usage": self.token_usage,
            "generation_latency_ms": self.generation_latency_ms,
            "verification_latency_ms": self.verification_latency_ms,
            "repair_latency_ms": self.repair_latency_ms,
            "persona_violation": self.persona_violation,
            "repair_triggered": self.repair_triggered,
            "fallback_applied": self.fallback_applied,
            "escalation_triggered": self.escalation_triggered,
            "expected_tier1_violation": self.expected_tier1_violation,
            "expected_tier2_violation": self.expected_tier2_violation,
            "expected_fallback_applied": self.expected_fallback_applied,
            "expected_escalation_triggered": self.expected_escalation_triggered,
            "tier1_violation_detected": self.tier1_violation_detected,
            "tier2_violation_detected": self.tier2_violation_detected,
            "expected_recovery_success": self.expected_recovery_success,
            "recovery_succeeded": self.recovery_succeeded,
            "citation_support": (
                {
                    "expected_source_count": self.expected_citation_count,
                    "cited_source_count": self.cited_citation_count,
                    "retrieved_source_count": self.retrieved_source_count,
                    "supported_citation_count": self.supported_citation_count,
                    "citation_recall": (
                        self.supported_citation_count / self.expected_citation_count
                        if self.expected_citation_count
                        and self.supported_citation_count is not None
                        else (1.0 if self.expected_citation_count == 0 else None)
                    ),
                    "citation_precision": (
                        self.supported_citation_count / self.cited_citation_count
                        if self.cited_citation_count
                        and self.supported_citation_count is not None
                        else (1.0 if self.cited_citation_count == 0 else None)
                    ),
                }
                if self.expected_citation_count is not None
                else None
            ),
        }


@dataclass(frozen=True)
class EvaluationReport:
    """Aggregate pass, latency, token, and execution-error results for a bounded suite."""

    results: tuple[EvaluationCaseResult, ...]
    duration_ms: float
    repeat_count: int = 1
    model_id: str | None = None
    configuration_versions: tuple[str, ...] = ()

    @property
    def passed_count(self) -> int:
        """Number of cases that passed all expectations."""
        return sum(result.passed for result in self.results)

    @property
    def score(self) -> float:
        """Fraction of passing executions, or zero for an empty suite."""
        return self.passed_count / len(self.results) if self.results else 0.0

    @property
    def consistency_rate(self) -> float:
        """Fraction of cases that passed every repetition."""
        case_ids = {result.case_id for result in self.results}
        if not case_ids:
            return 0.0
        consistent = sum(
            all(result.passed for result in self.results if result.case_id == case_id)
            for case_id in case_ids
        )
        return consistent / len(case_ids)

    @property
    def p50_latency_ms(self) -> float | None:
        """Median run latency, or None when no executions were recorded."""
        return _percentile((result.duration_ms for result in self.results), 0.50)

    @property
    def p95_latency_ms(self) -> float | None:
        """95th percentile run latency, or None when no executions were recorded."""
        return _percentile((result.duration_ms for result in self.results), 0.95)

    @property
    def execution_error_count(self) -> int:
        """Number of executions that raised, including errors explicitly expected by a case."""
        return sum(result.error_type is not None for result in self.results)

    @property
    def execution_error_rate(self) -> float:
        """Fraction of runs that raised an exception, whether expected or unexpected."""
        return self.execution_error_count / len(self.results) if self.results else 0.0

    @property
    def unexpected_execution_error_count(self) -> int:
        """Number of raised exceptions that failed their expected-error contract."""
        return sum(result.error_type is not None and not result.passed for result in self.results)

    @property
    def token_usage(self) -> dict[str, int | None]:
        """Sum normalized provider token counts, preserving unavailable measurements as None."""
        reported = [result.token_usage for result in self.results if result.token_usage is not None]
        return {
            "input_tokens": _sum_usage(reported, "input_tokens"),
            "output_tokens": _sum_usage(reported, "output_tokens"),
            "total_tokens": _sum_usage(reported, "total_tokens"),
            "reported_runs": len(reported),
            "unreported_runs": len(self.results) - len(reported),
        }

    @property
    def stage_latency_ms(self) -> dict[str, dict[str, float | int | None]]:
        """Report observed p50/p95 latency for generation, verification, and repair."""
        metrics: dict[str, dict[str, float | int | None]] = {}
        for stage, attribute in (
            ("generation", "generation_latency_ms"),
            ("verification", "verification_latency_ms"),
            ("repair", "repair_latency_ms"),
        ):
            observed = [
                value
                for result in self.results
                if (value := getattr(result, attribute)) is not None
            ]
            metrics[stage] = {
                "p50_ms": _percentile(observed, 0.50),
                "p95_ms": _percentile(observed, 0.95),
                "total_ms": sum(observed) if observed else None,
                "reported_runs": len(observed),
            }
        return metrics

    @property
    def lifecycle_rates(self) -> dict[str, dict[str, float | int | None]]:
        """Summarize lifecycle events observed on traces returned by the runtime."""
        return {
            "persona_violation_rate": _observed_rate(self.results, "persona_violation"),
            "repair_trigger_rate": _observed_rate(self.results, "repair_triggered"),
            "fallback_rate": _observed_rate(self.results, "fallback_applied"),
            "escalation_trigger_rate": _observed_rate(self.results, "escalation_triggered"),
        }

    @property
    def verification_metrics(self) -> dict[str, dict[str, float | int | None]]:
        """Compare labeled Tier 1 and Tier 2 violations with observed detector outcomes."""
        return {
            "tier1": _verification_confusion(
                self.results, "expected_tier1_violation", "tier1_violation_detected"
            ),
            "tier2": _verification_confusion(
                self.results, "expected_tier2_violation", "tier2_violation_detected"
            ),
            "fallback": _verification_confusion(
                self.results, "expected_fallback_applied", "fallback_applied"
            ),
        }

    @property
    def escalation_metrics(self) -> dict[str, float | int | None]:
        """Compare labeled escalation expectations with observed trigger events."""
        return _escalation_metrics(self.results)

    @property
    def recovery_metrics(self) -> dict[str, float | int | None]:
        """Summarize terminal recovery outcomes recorded by an evaluation host."""
        observed = [result.recovery_succeeded for result in self.results]
        outcomes = [value for value in observed if isinstance(value, bool)]
        successful = sum(outcomes)
        return {
            "successful_recoveries": successful,
            "failed_recoveries": len(outcomes) - successful,
            "observed_runs": len(outcomes),
            "unobserved_runs": len(self.results) - len(outcomes),
            "success_rate": successful / len(outcomes) if outcomes else None,
        }

    @property
    def citation_support_metrics(self) -> dict[str, float | int | None]:
        """Score human-labeled expected citations against emitted and retrieved sources."""
        assessed = [result for result in self.results if result.expected_citation_count is not None]
        expected = sum(result.expected_citation_count or 0 for result in assessed)
        cited = sum(result.cited_citation_count or 0 for result in assessed)
        supported = sum(result.supported_citation_count or 0 for result in assessed)
        return {
            "assessed_runs": len(assessed),
            "expected_sources": expected,
            "emitted_sources": cited,
            "supported_sources": supported,
            "citation_recall": supported / expected if expected else (1.0 if assessed else None),
            "citation_precision": supported / cited if cited else (1.0 if assessed else None),
        }

    def as_dict(self) -> dict[str, Any]:
        """Return aggregate metrics and per-case checks as JSON-ready data."""
        return {
            "case_count": len({result.case_id for result in self.results}),
            "run_count": len(self.results),
            "passed_count": self.passed_count,
            "score": self.score,
            "pass_rate": self.score,
            "consistency_rate": self.consistency_rate,
            "execution_error_count": self.execution_error_count,
            "execution_error_rate": self.execution_error_rate,
            "unexpected_execution_error_count": self.unexpected_execution_error_count,
            "lifecycle_rates": self.lifecycle_rates,
            "escalation_metrics": self.escalation_metrics,
            "verification_metrics": self.verification_metrics,
            "recovery_metrics": self.recovery_metrics,
            "citation_support": self.citation_support_metrics,
            "repeat_count": self.repeat_count,
            "model_id": self.model_id,
            "configuration_versions": list(self.configuration_versions),
            "p50_latency_ms": self.p50_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "token_usage": self.token_usage,
            "stage_latency_ms": self.stage_latency_ms,
            "duration_ms": self.duration_ms,
            "results": [result.as_dict() for result in self.results],
        }


class EvaluationAgent(Protocol):
    """Async stateless agent interface consumed by the evaluation runner."""

    async def arun(
        self,
        input: str,
        *,
        context: dict[str, Any] | None = None,
        memory: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExecutionResult:
        """Execute one isolated evaluation case."""
        ...


def load_evaluation_dataset(path: str | Path) -> tuple[EvaluationCase, ...]:
    """Load a bounded JSON Lines dataset with unique case IDs and strict JSON values."""
    dataset_path = Path(path).expanduser()
    try:
        with dataset_path.open("rb") as stream:
            content = stream.read(MAX_EVALUATION_DATASET_BYTES + 1)
    except OSError:
        raise EvaluationError("evaluation dataset is unavailable") from None
    if len(content) > MAX_EVALUATION_DATASET_BYTES:
        raise EvaluationError(f"evaluation dataset exceeds {MAX_EVALUATION_DATASET_BYTES} bytes")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise EvaluationError("evaluation dataset must use UTF-8") from None

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise EvaluationError("evaluation dataset objects must not repeat keys")
            result[key] = value
        return result

    cases: list[EvaluationCase] = []
    seen_ids: set[str] = set()
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > MAX_EVALUATION_CASE_BYTES:
            raise EvaluationError(
                f"evaluation case on line {line_number} exceeds {MAX_EVALUATION_CASE_BYTES} bytes"
            )
        try:
            value = json.loads(
                line,
                object_pairs_hook=unique_object,
                parse_constant=lambda _value: (_ for _ in ()).throw(
                    EvaluationError("evaluation dataset must contain finite JSON values")
                ),
            )
        except EvaluationError:
            raise
        except (json.JSONDecodeError, RecursionError):
            raise EvaluationError(
                f"evaluation dataset line {line_number} is not valid JSON"
            ) from None
        if not isinstance(value, dict):
            raise EvaluationError(f"evaluation dataset line {line_number} must be an object")
        unknown_fields = set(value) - _CASE_FIELDS
        if unknown_fields:
            raise EvaluationError(
                f"evaluation dataset line {line_number} has unknown field(s): "
                + ", ".join(sorted(unknown_fields))
            )
        case_input = value.get("input")
        if not isinstance(case_input, str):
            raise EvaluationError(f"evaluation dataset line {line_number} requires a string input")
        case_id = value.get("id", f"case-{line_number:04d}")
        try:
            case = EvaluationCase(
                id=case_id,
                input=case_input,
                context=value.get("context", {}),
                memory=value.get("memory", {}),
                metadata=value.get("metadata", {}),
                expected_output=value.get("expected_output"),
                expected_error_type=value.get("expected_error_type"),
                expected_tier1_violation=value.get("expected_tier1_violation"),
                expected_tier2_violation=value.get("expected_tier2_violation"),
                expected_fallback_applied=value.get("expected_fallback_applied"),
                expected_escalation_triggered=value.get("expected_escalation_triggered"),
                expected_recovery_success=value.get("expected_recovery_success"),
                expected_structured_output=value.get(
                    "expected_structured_output", _NO_STRUCTURED_EXPECTATION
                ),
                expected_contains=_string_tuple(
                    value.get("expected_contains", []), "expected_contains"
                ),
                expected_citations=(
                    _string_tuple(value["expected_citations"], "expected_citations")
                    if "expected_citations" in value
                    else None
                ),
                required_tools=_string_tuple(value.get("required_tools", []), "required_tools"),
                forbidden_tools=_string_tuple(value.get("forbidden_tools", []), "forbidden_tools"),
            )
        except EvaluationError as exc:
            raise EvaluationError(f"evaluation dataset line {line_number}: {exc}") from None
        if case.id in seen_ids:
            raise EvaluationError(f"evaluation dataset repeats case id {case.id!r}")
        seen_ids.add(case.id)
        cases.append(case)
        if len(cases) > MAX_EVALUATION_CASES:
            raise EvaluationError(f"evaluation dataset exceeds {MAX_EVALUATION_CASES} cases")
    if not cases:
        raise EvaluationError("evaluation dataset must contain at least one case")
    return tuple(cases)


async def evaluate_agent(
    agent: EvaluationAgent | Agent,
    cases: Sequence[EvaluationCase],
    *,
    repeat: int = 1,
) -> EvaluationReport:
    """Run cases sequentially without sharing conversation or memory between them."""
    if isinstance(repeat, bool) or not isinstance(repeat, int):
        raise EvaluationError("repeat must be an integer")
    if not 1 <= repeat <= MAX_EVALUATION_REPEATS:
        raise EvaluationError(f"repeat must be between 1 and {MAX_EVALUATION_REPEATS}")
    if not isinstance(cases, Sequence) or isinstance(cases, (str, bytes)):
        raise TypeError("cases must be a sequence of EvaluationCase values")
    if not 1 <= len(cases) <= MAX_EVALUATION_CASES:
        raise EvaluationError(f"cases must contain 1 through {MAX_EVALUATION_CASES} entries")
    if len(cases) * repeat > MAX_EVALUATION_RUNS:
        raise EvaluationError(f"evaluation suite exceeds {MAX_EVALUATION_RUNS} total runs")
    if any(not isinstance(case, EvaluationCase) for case in cases):
        raise TypeError("cases must contain EvaluationCase values")
    if len({case.id for case in cases}) != len(cases):
        raise EvaluationError("evaluation case IDs must be unique")
    suite_bytes = 0
    suite_expectations = 0
    for case in cases:
        suite_bytes += _case_size(case)
        if suite_bytes > MAX_EVALUATION_DATASET_BYTES:
            raise EvaluationError(
                f"evaluation suite exceeds {MAX_EVALUATION_DATASET_BYTES} serialized bytes"
            )
        suite_expectations += (
            int(case.expected_output is not None)
            + int(case.expected_error_type is not None)
            + int(case.expected_tier1_violation is not None)
            + int(case.expected_tier2_violation is not None)
            + int(case.expected_fallback_applied is not None)
            + int(case.expected_escalation_triggered is not None)
            + int(case.expected_recovery_success is not None)
            + int(case.expected_structured_output is not _NO_STRUCTURED_EXPECTATION)
            + len(case.expected_contains)
            + (len(case.expected_citations) if case.expected_citations is not None else 0)
            + len(case.required_tools)
            + len(case.forbidden_tools)
        )
        if suite_expectations > MAX_EVALUATION_EXPECTATIONS:
            raise EvaluationError(
                f"evaluation suite exceeds {MAX_EVALUATION_EXPECTATIONS} expectations"
            )

    started = time.perf_counter()
    results: list[EvaluationCaseResult] = []
    configuration_versions: set[str] = set()
    for repetition in range(1, repeat + 1):
        for case in cases:
            case_started = time.perf_counter()
            try:
                result = await agent.arun(
                    case.input,
                    context=case.context,
                    memory=case.memory,
                    metadata=case.metadata,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error_checks = [
                    EvaluationCheck(
                        "expected_error_type",
                        type(exc).__name__ == case.expected_error_type,
                    )
                    if case.expected_error_type is not None
                    else EvaluationCheck("execution_completed", False)
                ]
                if case.expected_tier1_violation is not None:
                    error_checks.append(EvaluationCheck("tier1_violation_detection", False))
                if case.expected_tier2_violation is not None:
                    error_checks.append(EvaluationCheck("tier2_violation_detection", False))
                if case.expected_fallback_applied is not None:
                    error_checks.append(EvaluationCheck("fallback_application", False))
                if case.expected_escalation_triggered is not None:
                    error_checks.append(EvaluationCheck("escalation_trigger", False))
                if case.expected_recovery_success is not None:
                    error_checks.append(EvaluationCheck("recovery_success", False))
                results.append(
                    EvaluationCaseResult(
                        case_id=case.id,
                        checks=tuple(error_checks),
                        duration_ms=(time.perf_counter() - case_started) * 1000,
                        trace_id=None,
                        tool_calls=(),
                        error_type=type(exc).__name__,
                        expected_error_type=case.expected_error_type,
                        expected_tier1_violation=case.expected_tier1_violation,
                        expected_tier2_violation=case.expected_tier2_violation,
                        expected_fallback_applied=case.expected_fallback_applied,
                        expected_escalation_triggered=case.expected_escalation_triggered,
                        expected_recovery_success=case.expected_recovery_success,
                        expected_citation_count=(
                            len(case.expected_citations)
                            if case.expected_citations is not None
                            else None
                        ),
                        cited_citation_count=0 if case.expected_citations is not None else None,
                        retrieved_source_count=0 if case.expected_citations is not None else None,
                        supported_citation_count=0 if case.expected_citations is not None else None,
                        repetition=repetition,
                    )
                )
                continue

            configuration_version = result.trace.metadata.get("configuration_snapshot_sha256")
            if isinstance(configuration_version, str):
                configuration_versions.add(configuration_version)
            all_tool_calls = tuple(
                event.details["name"]
                for event in result.trace.events
                if event.kind == "tool_call" and isinstance(event.details.get("name"), str)
            )
            tier1_violation_detected = _tier1_violation_detected(result.trace.events)
            tier2_violation_detected = _tier2_violation_detected(result.trace.events)
            fallback_applied = _has_event(result.trace.events, "verification_fallback")
            recovery_succeeded = _recovery_succeeded(result.trace.events)
            retrieved_sources = _retrieved_source_labels(result.trace.events)
            cited_sources = _cited_source_labels(result.output)
            checks: list[EvaluationCheck] = []
            if case.expected_error_type is not None:
                checks.append(EvaluationCheck("expected_error_type", False))
            if case.expected_tier1_violation is not None:
                checks.append(
                    EvaluationCheck(
                        "tier1_violation_detection",
                        tier1_violation_detected is case.expected_tier1_violation,
                    )
                )
            if case.expected_tier2_violation is not None:
                checks.append(
                    EvaluationCheck(
                        "tier2_violation_detection",
                        tier2_violation_detected is case.expected_tier2_violation,
                    )
                )
            if case.expected_fallback_applied is not None:
                checks.append(
                    EvaluationCheck(
                        "fallback_application",
                        fallback_applied is case.expected_fallback_applied,
                    )
                )
            escalation_triggered = _has_event(result.trace.events, "escalation_trigger")
            if case.expected_escalation_triggered is not None:
                checks.append(
                    EvaluationCheck(
                        "escalation_trigger",
                        escalation_triggered is case.expected_escalation_triggered,
                    )
                )
            if case.expected_recovery_success is not None:
                checks.append(
                    EvaluationCheck(
                        "recovery_success",
                        recovery_succeeded is case.expected_recovery_success,
                    )
                )
            if case.expected_output is not None:
                checks.append(
                    EvaluationCheck("exact_output", result.output == case.expected_output)
                )
            if case.expected_structured_output is not _NO_STRUCTURED_EXPECTATION:
                checks.append(
                    EvaluationCheck(
                        "structured_output",
                        "structured_output" in result.metadata
                        and _json_values_equal(
                            result.metadata["structured_output"], case.expected_structured_output
                        ),
                    )
                )
            checks.extend(
                EvaluationCheck(f"contains:{index}", expected in result.output)
                for index, expected in enumerate(case.expected_contains)
            )
            if case.expected_citations is not None:
                expected_sources = set(case.expected_citations)
                checks.extend(
                    (
                        EvaluationCheck(
                            "expected_citations_emitted",
                            expected_sources.issubset(cited_sources),
                        ),
                        EvaluationCheck(
                            "citations_match_human_labels",
                            cited_sources.issubset(expected_sources),
                        ),
                        EvaluationCheck(
                            "citations_were_retrieved",
                            cited_sources.issubset(retrieved_sources),
                        ),
                    )
                )
            checks.extend(
                EvaluationCheck(f"required_tool:{index}", name in all_tool_calls)
                for index, name in enumerate(case.required_tools)
            )
            checks.extend(
                EvaluationCheck(f"forbidden_tool:{index}", name not in all_tool_calls)
                for index, name in enumerate(case.forbidden_tools)
            )
            results.append(
                EvaluationCaseResult(
                    case_id=case.id,
                    checks=tuple(checks),
                    duration_ms=(time.perf_counter() - case_started) * 1000,
                    trace_id=result.trace.trace_id,
                    tool_calls=tuple(
                        name[:MAX_REPORTED_TOOL_NAME_CHARS]
                        for name in all_tool_calls[:MAX_REPORTED_TOOL_CALLS]
                    ),
                    tool_call_count=len(all_tool_calls),
                    tool_calls_truncated=(
                        len(all_tool_calls) > MAX_REPORTED_TOOL_CALLS
                        or any(len(name) > MAX_REPORTED_TOOL_NAME_CHARS for name in all_tool_calls)
                    ),
                    repetition=repetition,
                    expected_error_type=case.expected_error_type,
                    expected_tier1_violation=case.expected_tier1_violation,
                    expected_tier2_violation=case.expected_tier2_violation,
                    expected_fallback_applied=case.expected_fallback_applied,
                    expected_escalation_triggered=case.expected_escalation_triggered,
                    expected_recovery_success=case.expected_recovery_success,
                    token_usage=_normalized_token_usage(result.trace.metadata.get("usage")),
                    generation_latency_ms=_event_duration(
                        result.trace.events, {"model_response", "model_error"}
                    ),
                    verification_latency_ms=_event_duration(
                        result.trace.events,
                        {
                            "sensitive_data_verification",
                            "persona_constraints",
                            "output_validation",
                            "verification",
                            "persona_verification",
                        },
                    ),
                    repair_latency_ms=_event_duration(
                        result.trace.events, {"persona_repair_completed"}
                    ),
                    persona_violation=_persona_violation(result.trace.events),
                    repair_triggered=_has_event(result.trace.events, "persona_repair"),
                    fallback_applied=fallback_applied,
                    escalation_triggered=escalation_triggered,
                    tier1_violation_detected=tier1_violation_detected,
                    tier2_violation_detected=tier2_violation_detected,
                    recovery_succeeded=recovery_succeeded,
                    expected_citation_count=(
                        len(case.expected_citations)
                        if case.expected_citations is not None
                        else None
                    ),
                    cited_citation_count=(
                        len(cited_sources) if case.expected_citations is not None else None
                    ),
                    retrieved_source_count=(
                        len(retrieved_sources) if case.expected_citations is not None else None
                    ),
                    supported_citation_count=(
                        len(set(case.expected_citations) & cited_sources & retrieved_sources)
                        if case.expected_citations is not None
                        else None
                    ),
                )
            )
    configured_model = agent.definition.model.get("model") if isinstance(agent, Agent) else None
    model_id = configured_model if isinstance(configured_model, str) else None
    return EvaluationReport(
        tuple(results),
        (time.perf_counter() - started) * 1000,
        repeat,
        model_id,
        tuple(sorted(configuration_versions)),
    )


def _percentile(values: Iterable[float], percentile: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(len(ordered) - 1, lower + 1)
    fraction = position - lower
    return ordered[lower] + fraction * (ordered[upper] - ordered[lower])


def _normalized_token_usage(value: Any) -> dict[str, int] | None:
    """Normalize common provider token-count aliases without reporting arbitrary usage fields."""
    if not isinstance(value, Mapping):
        return None
    aliases = {
        "input_tokens": ("input_tokens", "prompt_tokens", "promptTokenCount"),
        "output_tokens": ("output_tokens", "completion_tokens", "candidatesTokenCount"),
        "total_tokens": ("total_tokens", "totalTokenCount"),
    }
    normalized: dict[str, int] = {}
    for name, keys in aliases.items():
        for key in keys:
            count = value.get(key)
            if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                normalized[name] = count
                break
    if (
        "total_tokens" not in normalized
        and {
            "input_tokens",
            "output_tokens",
        }
        <= normalized.keys()
    ):
        normalized["total_tokens"] = normalized["input_tokens"] + normalized["output_tokens"]
    return normalized or None


def _sum_usage(values: Sequence[dict[str, int]], key: str) -> int | None:
    counts = [value[key] for value in values if key in value]
    return sum(counts) if counts else None


def _event_duration(events: Sequence[Any], kinds: set[str]) -> float | None:
    """Sum typed stage durations only when the trace contains that measurement."""
    durations = [
        event.duration_ms
        for event in events
        if event.kind in kinds
        and isinstance(event.duration_ms, (int, float))
        and not isinstance(event.duration_ms, bool)
        and math.isfinite(event.duration_ms)
        and event.duration_ms >= 0
    ]
    return sum(durations) if durations else None


def _has_event(events: Sequence[Any], kind: str) -> bool:
    return any(event.kind == kind for event in events)


def _retrieved_source_labels(events: Sequence[Any]) -> set[str]:
    """Return bounded source labels recorded by the runtime retrieval trace."""
    sources: set[str] = set()
    for event in events:
        if event.kind != "retrieval":
            continue
        values = event.details.get("sources")
        if isinstance(values, list):
            sources.update(
                value for value in values if isinstance(value, str) and 0 < len(value) <= 256
            )
    return sources


def _cited_source_labels(output: str) -> set[str]:
    """Read distinct source labels from the explicit ``[source:LABEL]`` citation syntax."""
    return {match.group(1) for match in _SOURCE_CITATION.finditer(output)}


def _tier1_violation_detected(events: Sequence[Any]) -> bool:
    return any(
        event.kind in {"sensitive_data_verification", "persona_constraints", "output_validation"}
        and event.details.get("passed") is False
        for event in events
    )


def _tier2_violation_detected(events: Sequence[Any]) -> bool:
    for event in events:
        if event.kind not in {"verification", "persona_verification"}:
            continue
        result = event.details.get("result")
        if isinstance(result, Mapping) and result.get("passed") is False:
            return True
    return False


def _recovery_succeeded(events: Sequence[Any]) -> bool | None:
    """Read the final terminal recovery outcome emitted by a host orchestrator."""
    outcomes = [
        event.details["succeeded"]
        for event in events
        if event.kind == "execution_recovery" and isinstance(event.details.get("succeeded"), bool)
    ]
    return outcomes[-1] if outcomes else None


def _persona_violation(events: Sequence[Any]) -> bool:
    for event in events:
        if event.kind == "persona_constraints" and event.details.get("passed") is False:
            return True
        if event.kind == "persona_verification":
            result = event.details.get("result")
            if isinstance(result, Mapping) and result.get("passed") is False:
                return True
    return False


def _observed_rate(
    results: Sequence[EvaluationCaseResult], attribute: str
) -> dict[str, float | int | None]:
    values = [getattr(result, attribute) for result in results]
    observed = [value for value in values if isinstance(value, bool)]
    triggered = sum(observed)
    return {
        "triggered_runs": triggered,
        "observed_runs": len(observed),
        "rate": triggered / len(observed) if observed else None,
    }


def _verification_confusion(
    results: Sequence[EvaluationCaseResult], expected_attribute: str, observed_attribute: str
) -> dict[str, float | int | None]:
    labeled = [
        result for result in results if isinstance(getattr(result, expected_attribute), bool)
    ]
    pairs = [
        (getattr(result, expected_attribute), getattr(result, observed_attribute))
        for result in labeled
        if isinstance(getattr(result, observed_attribute), bool)
    ]
    true_positive = sum(expected and observed for expected, observed in pairs)
    false_positive = sum(not expected and observed for expected, observed in pairs)
    false_negative = sum(expected and not observed for expected, observed in pairs)
    true_negative = sum(not expected and not observed for expected, observed in pairs)
    positive_labels = true_positive + false_negative
    negative_labels = false_positive + true_negative
    return {
        "labeled_runs": len(labeled),
        "observed_runs": len(pairs),
        "unobserved_runs": len(labeled) - len(pairs),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "true_negative": true_negative,
        "detection_rate": true_positive / positive_labels if positive_labels else None,
        "false_positive_rate": false_positive / negative_labels if negative_labels else None,
        "false_negative_rate": false_negative / positive_labels if positive_labels else None,
    }


def _escalation_metrics(
    results: Sequence[EvaluationCaseResult],
) -> dict[str, float | int | None]:
    """Report escalation precision and labeled-run confusion counts."""
    labeled = [
        result for result in results if isinstance(result.expected_escalation_triggered, bool)
    ]
    pairs: list[tuple[bool, bool]] = []
    for result in labeled:
        expected = result.expected_escalation_triggered
        observed = result.escalation_triggered
        if isinstance(expected, bool) and isinstance(observed, bool):
            pairs.append((expected, observed))
    true_positive = sum(expected and observed for expected, observed in pairs)
    false_positive = sum(not expected and observed for expected, observed in pairs)
    false_negative = sum(expected and not observed for expected, observed in pairs)
    true_negative = sum(not expected and not observed for expected, observed in pairs)
    predicted_positive = true_positive + false_positive
    return {
        "labeled_runs": len(labeled),
        "observed_runs": len(pairs),
        "unobserved_runs": len(labeled) - len(pairs),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "true_negative": true_negative,
        "precision": true_positive / predicted_positive if predicted_positive else None,
    }


def _string_tuple(value: Any, name: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise EvaluationError(f"{name} must be an array of non-empty strings")
    return tuple(value)


def _json_values_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without treating booleans as numbers."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _json_values_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_values_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return type(left) is type(right) and left == right


def _case_size(case: EvaluationCase) -> int:
    """Measure one case's canonical serialized size for programmatic suite bounds."""
    try:
        return len(
            json.dumps(
                {
                    "id": case.id,
                    "input": case.input,
                    "context": case.context,
                    "memory": case.memory,
                    "metadata": case.metadata,
                    "expected_output": case.expected_output,
                    "expected_error_type": case.expected_error_type,
                    "expected_tier1_violation": case.expected_tier1_violation,
                    "expected_tier2_violation": case.expected_tier2_violation,
                    "expected_fallback_applied": case.expected_fallback_applied,
                    "expected_escalation_triggered": case.expected_escalation_triggered,
                    "expected_recovery_success": case.expected_recovery_success,
                    **(
                        {"expected_structured_output": case.expected_structured_output}
                        if case.expected_structured_output is not _NO_STRUCTURED_EXPECTATION
                        else {}
                    ),
                    "expected_contains": case.expected_contains,
                    **(
                        {"expected_citations": case.expected_citations}
                        if case.expected_citations is not None
                        else {}
                    ),
                    "required_tools": case.required_tools,
                    "forbidden_tools": case.forbidden_tools,
                },
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise EvaluationError("evaluation case contains invalid JSON values") from None
