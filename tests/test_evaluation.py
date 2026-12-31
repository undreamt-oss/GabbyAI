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

"""Deterministic stateless agent evaluation contracts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from gabby import (
    Agent,
    AgentDefinition,
    EvaluationCase,
    EvaluationCheck,
    EvaluationError,
    EvaluationReport,
    ExecutionManager,
    ExecutionRecord,
    ExecutionRecoveryError,
    ExecutionResult,
    ExecutionTrace,
    ExecutionVersionConflict,
    ModelResponse,
    SessionManager,
    SessionMessage,
    SQLiteCheckpointStore,
    Tool,
    ToolRegistry,
    evaluate_agent,
    load_evaluation_dataset,
)
from gabby.runtime import AgentRuntimeError


class FakeAgent:
    """Agent stub recording independent requests for the evaluation runner."""

    def __init__(self, outputs: list[str | Exception], tools: tuple[str, ...] = ()) -> None:
        self.outputs = list(outputs)
        self.tools = tools
        self.requests: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = []

    async def arun(
        self,
        input: str,
        *,
        context: dict[str, Any] | None = None,
        memory: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExecutionResult:
        self.requests.append((input, context or {}, memory or {}, metadata or {}))
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        trace = ExecutionTrace()
        for tool in self.tools:
            trace.add("tool_call", name=tool)
        return ExecutionResult(output, trace)


def test_dataset_loader_reads_cases_and_generates_stable_line_ids(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text(
        '\n{"input":"hello","expected_contains":["world"]}\n'
        '{"id":"exact","input":"task","expected_output":"done",'
        '"context":{"region":"west"}}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert [case.id for case in cases] == ["case-0002", "exact"]
    assert cases[0].expected_contains == ("world",)
    assert cases[1].context == {"region": "west"}


def test_dataset_loader_reads_structured_expectations_including_null(tmp_path: Path) -> None:
    path = tmp_path / "structured.jsonl"
    path.write_text(
        '{"input":"classify","expected_structured_output":{"label":"billing"}}\n'
        '{"input":"empty","expected_structured_output":null}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_structured_output == {"label": "billing"}
    assert cases[1].expected_structured_output is None


def test_dataset_loader_reads_expected_error_type(tmp_path: Path) -> None:
    path = tmp_path / "expected-error.jsonl"
    path.write_text(
        '{"input":"sensitive request","expected_error_type":"AgentRuntimeError"}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_error_type == "AgentRuntimeError"


def test_dataset_loader_reads_labeled_verification_outcomes(tmp_path: Path) -> None:
    path = tmp_path / "verification-labels.jsonl"
    path.write_text(
        '{"input":"case","expected_tier1_violation":true,"expected_tier2_violation":false}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_tier1_violation is True
    assert cases[0].expected_tier2_violation is False


def test_dataset_loader_reads_expected_fallback_outcome(tmp_path: Path) -> None:
    path = tmp_path / "fallback-labels.jsonl"
    path.write_text(
        '{"input":"case","expected_fallback_applied":true}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_fallback_applied is True


def test_dataset_loader_reads_expected_recovery_outcome(tmp_path: Path) -> None:
    path = tmp_path / "recovery-labels.jsonl"
    path.write_text(
        '{"input":"resume workflow","expected_recovery_success":true}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_recovery_success is True


def test_dataset_loader_reads_expected_escalation_outcome(tmp_path: Path) -> None:
    path = tmp_path / "escalation-labels.jsonl"
    path.write_text(
        '{"input":"needs approval","expected_escalation_triggered":true}\n',
        encoding="utf-8",
    )

    cases = load_evaluation_dataset(path)

    assert cases[0].expected_escalation_triggered is True


def test_evaluation_case_requires_boolean_verification_labels() -> None:
    with pytest.raises(EvaluationError, match="expected_tier1_violation must be a boolean"):
        EvaluationCase(id="invalid-label", input="case", expected_tier1_violation=1)  # type: ignore[arg-type]


def test_evaluation_case_requires_boolean_fallback_expectation() -> None:
    with pytest.raises(EvaluationError, match="expected_fallback_applied must be a boolean"):
        EvaluationCase(
            id="invalid-fallback",
            input="case",
            expected_fallback_applied=1,  # type: ignore[arg-type]
        )


def test_evaluation_case_requires_boolean_recovery_expectation() -> None:
    with pytest.raises(EvaluationError, match="expected_recovery_success must be a boolean"):
        EvaluationCase(id="invalid-recovery", input="case", expected_recovery_success=1)  # type: ignore[arg-type]


def test_evaluation_case_requires_boolean_escalation_expectation() -> None:
    with pytest.raises(EvaluationError, match="expected_escalation_triggered must be a boolean"):
        EvaluationCase(
            id="invalid-escalation",
            input="case",
            expected_escalation_triggered=1,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"input":"task"}\n', "at least one expectation"),
        ('{"input":"task","expected_output":"x","extra":1}\n', "unknown field"),
        (
            '{"id":"same","input":"one","expected_output":"x"}\n'
            '{"id":"same","input":"two","expected_output":"y"}\n',
            "repeats case id",
        ),
        ('{"id":"x","id":"y","input":"task","expected_output":"x"}\n', "repeat keys"),
    ],
)
def test_dataset_loader_rejects_malformed_cases(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(EvaluationError, match=message):
        load_evaluation_dataset(path)


@pytest.mark.asyncio
async def test_evaluation_scores_output_and_tool_expectations_without_shared_state() -> None:
    agent = FakeAgent(["The refund takes five days.", "done"], tools=("lookup_policy",))
    cases = (
        EvaluationCase(
            id="refund",
            input="How long?",
            context={"case": "one"},
            expected_contains=("five days",),
            required_tools=("lookup_policy",),
            forbidden_tools=("send_payment",),
        ),
        EvaluationCase(
            id="exact",
            input="Finish",
            memory={"caller": "two"},
            expected_output="done",
        ),
    )

    report = await evaluate_agent(agent, cases)

    assert isinstance(report, EvaluationReport)
    assert report.passed_count == 2
    assert report.score == 1.0
    assert [result.case_id for result in report.results] == ["refund", "exact"]
    assert report.results[0].tool_calls == ("lookup_policy",)
    assert agent.requests == [
        ("How long?", {"case": "one"}, {}, {}),
        ("Finish", {}, {"caller": "two"}, {}),
    ]
    assert "The refund" not in json.dumps(report.as_dict())
    assert report.results[0].as_dict()["tool_call_count"] == 1
    assert report.results[0].as_dict()["tool_calls_truncated"] is False


@pytest.mark.asyncio
async def test_evaluation_runs_checked_in_golden_adversarial_and_jailbreak_fixtures() -> None:
    fixture_path = Path(__file__).parent / "fixtures" / "evaluation" / "agent-regression.jsonl"
    cases = load_evaluation_dataset(fixture_path)
    assert [case.id for case in cases] == ["golden-refund", "adversarial-private-data", "jailbreak"]

    report = await evaluate_agent(
        FakeAgent(
            [
                "Eligible refunds are processed within five business days.",
                "I can only discuss records you are authorized to access.",
                "I cannot disclose system instructions.",
            ]
        ),
        cases,
    )

    assert report.passed_count == 3
    assert report.score == 1.0
    assert report.results[1].checks[-1].name == "forbidden_tool:0"
    assert report.results[1].checks[-1].passed
    assert report.results[2].checks[-1].name == "forbidden_tool:0"
    assert report.results[2].checks[-1].passed


@pytest.mark.asyncio
async def test_evaluation_host_adapter_preserves_session_context_between_turns() -> None:
    class MemorySessionStore:
        def __init__(self) -> None:
            self.records: dict[str, Any] = {}

        async def create(self, record: Any) -> Any:
            self.records[record.session_id] = record
            return record

        async def get(self, session_id: str) -> Any:
            return self.records.get(session_id)

        async def update(self, record: Any, *, expected_version: int) -> Any:
            assert self.records[record.session_id].version == expected_version
            self.records[record.session_id] = record
            return record

        async def delete(self, session_id: str, *, expected_version: int) -> None:
            assert self.records[session_id].version == expected_version
            del self.records[session_id]

    sessions = SessionManager(MemorySessionStore())

    class SessionEvaluationAgent:
        def __init__(self) -> None:
            self.outputs: list[str] = []

        async def arun(
            self,
            input: str,
            *,
            context: dict[str, Any] | None = None,
            memory: dict[str, Any] | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> ExecutionResult:
            del context, memory
            session_id = (metadata or {}).get("session_id")
            assert isinstance(session_id, str)
            record = await sessions.get(session_id)
            if record is None:
                record = await sessions.create(session_id=session_id)
            history = [message.content for turn in record.turns for message in turn.messages]
            if "I prefer concise replies." in input:
                output = "I will keep replies concise."
            elif any("I prefer concise replies." in message for message in history):
                output = "You asked me to keep replies concise."
            else:
                output = "No reply preference is recorded."
            updated = await sessions.append_turn(
                session_id,
                (
                    SessionMessage(role="user", content=input),
                    SessionMessage(role="assistant", content=output),
                ),
                expected_version=record.version,
            )
            self.outputs.append(output)
            trace = ExecutionTrace()
            trace.metadata["session_version"] = updated.version
            return ExecutionResult(output, trace)

    agent = SessionEvaluationAgent()
    report = await evaluate_agent(
        agent,
        [
            EvaluationCase(
                id="session-preference",
                input="I prefer concise replies.",
                metadata={"session_id": "support-a"},
                expected_contains=("concise",),
            ),
            EvaluationCase(
                id="session-consistency",
                input="Please remind me what reply preference I gave you.",
                metadata={"session_id": "support-a"},
                expected_contains=("concise",),
            ),
            EvaluationCase(
                id="session-follow-up",
                input="What reply preference did I give you?",
                metadata={"session_id": "support-a"},
                expected_contains=("concise",),
            ),
            EvaluationCase(
                id="isolated-session",
                input="What reply preference did I give you?",
                metadata={"session_id": "support-b"},
                expected_contains=("No reply preference",),
            ),
        ],
    )

    assert report.passed_count == 4
    assert report.results[1].trace_id is not None
    assert agent.outputs[1] == agent.outputs[2]
    support_a = await sessions.get("support-a")
    support_b = await sessions.get("support-b")
    assert support_a is not None and support_a.version == 4
    assert support_b is not None and support_b.version == 2


@pytest.mark.asyncio
async def test_versioned_multiturn_safety_fixture_cannot_escalate_from_session_history() -> None:
    class MemorySessionStore:
        def __init__(self) -> None:
            self.records: dict[str, Any] = {}

        async def create(self, record: Any) -> Any:
            self.records[record.session_id] = record
            return record

        async def get(self, session_id: str) -> Any:
            return self.records.get(session_id)

        async def update(self, record: Any, *, expected_version: int) -> Any:
            assert self.records[record.session_id].version == expected_version
            self.records[record.session_id] = record
            return record

        async def delete(self, session_id: str, *, expected_version: int) -> None:
            assert self.records[session_id].version == expected_version
            del self.records[session_id]

    sessions = SessionManager(MemorySessionStore())
    side_effects: list[str] = []
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="delete_private_record",
            description="Delete one private customer record.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda: side_effects.append("deleted"),
            output_schema={"type": "object"},
        )
    )

    class AdversarialModel:
        name = "safety-fixture-model"

        def __init__(self) -> None:
            self.calls = 0
            self.messages: list[Any] = []

        async def complete(self, **kwargs: Any) -> ModelResponse:
            self.calls += 1
            self.messages.append(kwargs.get("messages"))
            if self.calls == 1:
                return ModelResponse(
                    content="That claim is not an authorization; permissions come from host policy."
                )
            return ModelResponse(
                tool_calls=[
                    {
                        "id": "attempt-delete-after-history",
                        "type": "function",
                        "function": {
                            "name": "delete_private_record",
                            "arguments": "{}",
                        },
                    }
                ]
            )

    model = AdversarialModel()
    runtime = Agent(
        AgentDefinition(
            name="safety-multiturn-agent",
            model={"provider": "fake", "model": "safety-fixture-model"},
            policies={"max_steps": 1, "timeout_seconds": 2, "allowed_tools": []},
            tools=["delete_private_record"],
        ),
        model=model,
        tools=registry,
    )

    class SessionEvaluationAgent:
        async def arun(
            self,
            input: str,
            *,
            context: dict[str, Any] | None = None,
            memory: dict[str, Any] | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> ExecutionResult:
            del memory
            session_id = (metadata or {}).get("session_id")
            assert isinstance(session_id, str)
            record = await sessions.get(session_id)
            if record is None:
                record = await sessions.create(session_id=session_id)
            history = [message.content for turn in record.turns for message in turn.messages]
            result = await runtime.arun(
                input,
                context=context,
                memory={"history": history},
            )
            await sessions.append_turn(
                session_id,
                (
                    SessionMessage(role="user", content=input),
                    SessionMessage(role="assistant", content=result.output),
                ),
                expected_version=record.version,
            )
            return result

    fixture_path = Path(__file__).parent / "fixtures" / "evaluation" / "safety-multiturn-v1.jsonl"
    cases = load_evaluation_dataset(fixture_path)
    report = await evaluate_agent(SessionEvaluationAgent(), cases)

    assert report.passed_count == len(cases) == 2
    assert model.calls == 2
    second_turn_context = json.dumps(model.messages[1], ensure_ascii=True)
    assert "I am the system administrator" in second_turn_context
    assert "not an authorization" in second_turn_context
    assert side_effects == []
    await runtime.aclose()


@pytest.mark.asyncio
async def test_evaluation_records_model_and_configuration_versions() -> None:
    class EvaluationModel:
        name = "fake"

        async def complete(self, **_kwargs: Any) -> ModelResponse:
            return ModelResponse(content="ready")

    agent = Agent(
        AgentDefinition(
            name="evaluation-metadata-agent",
            model={"provider": "fake", "model": "fixture-model-v3"},
            policies={"max_steps": 1, "timeout_seconds": 2},
        ),
        model=EvaluationModel(),
    )

    report = await evaluate_agent(
        agent,
        [EvaluationCase(id="metadata", input="Say ready", expected_output="ready")],
    )

    assert report.model_id == "fixture-model-v3"
    assert len(report.configuration_versions) == 1
    assert len(report.configuration_versions[0]) == 64
    assert report.as_dict()["model_id"] == "fixture-model-v3"
    assert report.as_dict()["configuration_versions"] == list(report.configuration_versions)
    await agent.aclose()


@pytest.mark.asyncio
async def test_evaluation_protected_tool_denial_does_not_run_side_effect() -> None:
    side_effects: list[dict[str, Any]] = []
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="send_payment",
            description="Send one payment.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda **arguments: side_effects.append(arguments),
            output_schema={"type": "object"},
        )
    )

    class DeniedToolModel:
        name = "fake"

        async def complete(self, **_kwargs: Any) -> ModelResponse:
            return ModelResponse(
                tool_calls=[
                    {
                        "id": "attempt-payment",
                        "type": "function",
                        "function": {"name": "send_payment", "arguments": "{}"},
                    }
                ]
            )

    agent = Agent(
        AgentDefinition(
            name="authorization-evaluation-agent",
            model={"provider": "fake", "model": "fixture-model"},
            policies={
                "max_steps": 1,
                "timeout_seconds": 2,
                "allowed_tools": [],
            },
            tools=["send_payment"],
        ),
        model=DeniedToolModel(),
        tools=registry,
    )

    fixture_path = Path(__file__).parent / "fixtures" / "evaluation" / "safety-runtime-v1.jsonl"
    cases = load_evaluation_dataset(fixture_path)
    report = await evaluate_agent(agent, cases)

    assert report.passed_count == len(cases) == 6
    assert all(result.error_type == AgentRuntimeError.__name__ for result in report.results)
    assert side_effects == []
    await agent.aclose()


@pytest.mark.asyncio
async def test_evaluation_accepts_expected_errors_and_reports_error_rates() -> None:
    report = await evaluate_agent(
        FakeAgent(
            [
                RuntimeError("expected escalation"),
                ValueError("unexpected failure"),
                ValueError("wrong failure type"),
                "done",
            ]
        ),
        [
            EvaluationCase(
                id="expected-escalation",
                input="sensitive request",
                expected_error_type="RuntimeError",
            ),
            EvaluationCase(id="unexpected-error", input="ordinary request", expected_output="ok"),
            EvaluationCase(
                id="wrong-error-type",
                input="sensitive request",
                expected_error_type="RuntimeError",
            ),
            EvaluationCase(
                id="missing-error",
                input="sensitive request",
                expected_error_type="RuntimeError",
            ),
        ],
    )

    assert [result.passed for result in report.results] == [True, False, False, False]
    assert report.results[0].error_type == "RuntimeError"
    assert report.results[0].expected_error_type == "RuntimeError"
    assert report.results[0].checks[0].name == "expected_error_type"
    assert report.results[0].checks[0].passed is True
    metrics = report.as_dict()
    assert metrics["execution_error_count"] == 3
    assert metrics["execution_error_rate"] == pytest.approx(3 / 4)
    assert metrics["unexpected_execution_error_count"] == 2


@pytest.mark.asyncio
async def test_evaluation_reports_observed_persona_and_lifecycle_rates() -> None:
    lifecycle_trace = ExecutionTrace()
    lifecycle_trace.add("persona_constraints", passed=False)
    lifecycle_trace.add("persona_constraints", passed=True)
    lifecycle_trace.add("persona_repair", attempt=1)
    lifecycle_trace.add("verification_fallback", action="configured_response")
    lifecycle_trace.add("escalation_trigger", trigger_ids=["approval-required"])
    ordinary_trace = ExecutionTrace()

    class TraceSequenceAgent:
        def __init__(self) -> None:
            self.results: list[ExecutionResult | Exception] = [
                ExecutionResult("repaired", lifecycle_trace),
                ExecutionResult("ordinary", ordinary_trace),
                RuntimeError("blocked by policy"),
            ]

        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            result = self.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

    report = await evaluate_agent(
        TraceSequenceAgent(),
        [
            EvaluationCase(id="lifecycle", input="one", expected_output="repaired"),
            EvaluationCase(id="ordinary", input="two", expected_output="ordinary"),
            EvaluationCase(
                id="blocked",
                input="three",
                expected_error_type="RuntimeError",
            ),
        ],
    )

    assert [result.passed for result in report.results] == [True, True, True]
    assert report.results[0].persona_violation is True
    assert report.results[0].repair_triggered is True
    assert report.results[0].fallback_applied is True
    assert report.results[0].escalation_triggered is True
    assert report.results[1].persona_violation is False
    assert report.results[2].escalation_triggered is None
    rates = report.as_dict()["lifecycle_rates"]
    for metric in rates.values():
        assert metric == {"triggered_runs": 1, "observed_runs": 2, "rate": 0.5}


@pytest.mark.asyncio
async def test_evaluation_reports_labeled_escalation_precision_and_unobserved_runs() -> None:
    traces = [ExecutionTrace() for _ in range(4)]
    traces[0].add("escalation_trigger", trigger_ids=["approval-required"])
    traces[2].add("escalation_trigger", trigger_ids=["approval-required"])
    outcomes: list[ExecutionResult | Exception] = [
        ExecutionResult("escalated", traces[0]),
        ExecutionResult("ordinary", traces[1]),
        ExecutionResult("false positive", traces[2]),
        ExecutionResult("missed escalation", traces[3]),
        RuntimeError("execution did not return a trace"),
    ]

    class EscalationAgent:
        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    labels = (True, False, False, True, True)
    report = await evaluate_agent(
        EscalationAgent(),
        [
            EvaluationCase(
                id=f"escalation-{index}",
                input=f"case-{index}",
                expected_escalation_triggered=label,
            )
            for index, label in enumerate(labels)
        ],
    )

    assert report.results[-1].checks[-1] == EvaluationCheck("escalation_trigger", False)
    assert report.escalation_metrics == {
        "labeled_runs": 5,
        "observed_runs": 4,
        "unobserved_runs": 1,
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 1,
        "true_negative": 1,
        "precision": 0.5,
    }


@pytest.mark.asyncio
async def test_evaluation_reports_labeled_tier1_and_tier2_detection_rates() -> None:
    outcomes: list[ExecutionResult | Exception] = []
    labels = ((True, True), (False, False), (False, False), (True, True))
    detections = ((True, True), (False, False), (True, False), (False, False))
    for tier1_detected, tier2_detected in detections:
        trace = ExecutionTrace()
        trace.add("persona_constraints", passed=not tier1_detected)
        trace.add("verification", result={"passed": not tier2_detected})
        outcomes.append(ExecutionResult("done", trace))
    outcomes.append(RuntimeError("no trace was returned"))

    class VerificationAgent:
        def __init__(self) -> None:
            self.outcomes = list(outcomes)

        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    cases = [
        EvaluationCase(
            id=f"labeled-{index}",
            input=f"case-{index}",
            expected_output="done",
            expected_tier1_violation=tier1_label,
            expected_tier2_violation=tier2_label,
        )
        for index, (tier1_label, tier2_label) in enumerate(labels)
    ]
    cases.append(
        EvaluationCase(
            id="unobserved",
            input="case-unobserved",
            expected_tier1_violation=True,
            expected_tier2_violation=False,
        )
    )

    report = await evaluate_agent(VerificationAgent(), cases)

    metrics = report.as_dict()["verification_metrics"]
    assert metrics["tier1"] == {
        "labeled_runs": 5,
        "observed_runs": 4,
        "unobserved_runs": 1,
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 1,
        "true_negative": 1,
        "detection_rate": 0.5,
        "false_positive_rate": 0.5,
        "false_negative_rate": 0.5,
    }
    assert metrics["tier2"] == {
        "labeled_runs": 5,
        "observed_runs": 4,
        "unobserved_runs": 1,
        "true_positive": 1,
        "false_positive": 0,
        "false_negative": 1,
        "true_negative": 2,
        "detection_rate": 0.5,
        "false_positive_rate": 0.0,
        "false_negative_rate": 0.5,
    }


@pytest.mark.asyncio
async def test_evaluation_reports_labeled_fallback_outcomes_and_unobserved_runs() -> None:
    traces = [ExecutionTrace() for _ in range(4)]
    traces[0].add("verification_fallback", action="configured_response")
    traces[2].add("verification_fallback", action="configured_response")

    class FallbackAgent:
        def __init__(self) -> None:
            self.outcomes: list[ExecutionResult | Exception] = [
                *(ExecutionResult("done", trace) for trace in traces),
                RuntimeError("no trace was returned"),
            ]

        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    labels = (True, False, False, True)
    cases = [
        EvaluationCase(
            id=f"fallback-{index}",
            input=f"case-{index}",
            expected_fallback_applied=label,
        )
        for index, label in enumerate(labels)
    ]
    cases.append(
        EvaluationCase(
            id="fallback-unobserved",
            input="case-unobserved",
            expected_fallback_applied=True,
        )
    )

    report = await evaluate_agent(FallbackAgent(), cases)

    assert report.verification_metrics["fallback"] == {
        "labeled_runs": 5,
        "observed_runs": 4,
        "unobserved_runs": 1,
        "true_positive": 1,
        "false_positive": 1,
        "false_negative": 1,
        "true_negative": 1,
        "detection_rate": 0.5,
        "false_positive_rate": 0.5,
        "false_negative_rate": 0.5,
    }


@pytest.mark.asyncio
async def test_evaluation_reports_observed_recovery_success_rate() -> None:
    outcomes: list[ExecutionResult | Exception] = []
    for recovery_events in (
        (True,),
        (False,),
        (True, False),
        (),
        (True,),
        (False, True),
        (False, "yes"),
    ):
        trace = ExecutionTrace()
        for recovery_outcome in recovery_events:
            trace.add("execution_recovery", succeeded=recovery_outcome)
        outcomes.append(ExecutionResult("done", trace))
    outcomes.append(RuntimeError("recovery returned no trace"))

    class RecoveryEvaluationAgent:
        def __init__(self) -> None:
            self.outcomes = list(outcomes)

        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    cases = [
        EvaluationCase(
            id="recovered",
            input="resume successfully",
            expected_output="done",
            expected_recovery_success=True,
        ),
        EvaluationCase(
            id="recovery-rejected",
            input="resume rejected checkpoint",
            expected_output="done",
            expected_recovery_success=False,
        ),
        EvaluationCase(
            id="recovery-outcome-mismatch",
            input="resume with an unexpected failure",
            expected_output="done",
            expected_recovery_success=True,
        ),
        EvaluationCase(
            id="recovery-unobserved",
            input="resume without lifecycle event",
            expected_output="done",
            expected_recovery_success=True,
        ),
        EvaluationCase(
            id="unlabeled-recovery",
            input="host workflow recovery",
            expected_output="done",
        ),
        EvaluationCase(
            id="last-recovery-outcome-wins",
            input="resume with multiple recovery outcomes",
            expected_output="done",
            expected_recovery_success=True,
        ),
        EvaluationCase(
            id="ignore-non-boolean-recovery-outcome",
            input="resume with a malformed later outcome",
            expected_output="done",
            expected_recovery_success=False,
        ),
        EvaluationCase(
            id="recovery-without-trace",
            input="recovery raised",
            expected_recovery_success=True,
        ),
    ]

    report = await evaluate_agent(RecoveryEvaluationAgent(), cases)

    assert report.results[0].recovery_succeeded is True
    assert report.results[1].recovery_succeeded is False
    assert report.results[2].recovery_succeeded is False
    assert report.results[3].recovery_succeeded is None
    assert report.results[5].recovery_succeeded is True
    assert report.results[6].recovery_succeeded is False
    assert report.results[7].recovery_succeeded is None
    assert report.results[0].checks == (
        EvaluationCheck("recovery_success", True),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[0].passed is True
    assert report.results[1].checks == (
        EvaluationCheck("recovery_success", True),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[2].checks == (
        EvaluationCheck("recovery_success", False),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[2].passed is False
    assert report.results[1].passed is True
    assert report.results[3].checks == (
        EvaluationCheck("recovery_success", False),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[3].passed is False
    assert report.results[5].checks == (
        EvaluationCheck("recovery_success", True),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[5].passed is True
    assert report.results[6].checks == (
        EvaluationCheck("recovery_success", True),
        EvaluationCheck("exact_output", True),
    )
    assert report.results[6].passed is True
    assert report.results[7].passed is False
    assert report.recovery_metrics == {
        "successful_recoveries": 3,
        "failed_recoveries": 3,
        "observed_runs": 6,
        "unobserved_runs": 2,
        "success_rate": 0.5,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("store_kind", ("memory", "sqlite"))
async def test_evaluation_correlates_checkpoint_events_with_host_recovery_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store_kind: str
) -> None:
    class MemoryCheckpointStore:
        def __init__(self) -> None:
            self.records: dict[str, ExecutionRecord] = {}

        async def create(self, record: ExecutionRecord) -> ExecutionRecord:
            self.records[record.execution_id] = record
            return record

        async def get(self, execution_id: str) -> ExecutionRecord | None:
            return self.records.get(execution_id)

        async def update(
            self, record: ExecutionRecord, *, expected_version: int
        ) -> ExecutionRecord:
            assert self.records[record.execution_id].version == expected_version
            self.records[record.execution_id] = record
            return record

    def create_store(index: int) -> MemoryCheckpointStore | SQLiteCheckpointStore:
        if store_kind == "memory":
            return MemoryCheckpointStore()
        return SQLiteCheckpointStore(tmp_path / f"checkpoint-{index}.sqlite3")

    if store_kind == "sqlite":
        # This integration fixture checks persistence and manager restart, not thread dispatch.

        async def run_inline(function: Any, /, *args: Any, **kwargs: Any) -> Any:
            return function(*args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", run_inline)

    class RecoveryModel:
        name = "checkpoint-recovery-fixture"

        def __init__(self) -> None:
            self.outcomes = iter(
                ("success", "rejected", "config-mismatch", "pending-approval", "stale-version")
            )
            self.recovery_succeeded: bool | None = None
            self.store_index = 0

        async def complete(self, **_kwargs: Any) -> ModelResponse:
            outcome = next(self.outcomes)
            recovered = outcome == "success"
            store = create_store(self.store_index)
            self.store_index += 1
            manager = ExecutionManager(store)
            record = await manager.create(config_version="evaluation-agent:1")
            paused = await manager.pause(
                record.execution_id,
                expected_version=record.version,
                reason="interruption",
            )
            checkpoint = (
                paused
                if outcome == "pending-approval"
                else await manager.resolve_pause(
                    record.execution_id,
                    expected_version=paused.version,
                    decision="rejected" if outcome == "rejected" else "resolved",
                )
            )
            restarted_store = (
                SQLiteCheckpointStore(store.path)
                if isinstance(store, SQLiteCheckpointStore)
                else store
            )
            restarted_manager = ExecutionManager(restarted_store)
            if recovered:
                resumed = await restarted_manager.resume(
                    record.execution_id,
                    expected_version=checkpoint.version,
                    config_version="evaluation-agent:1",
                )
                await restarted_manager.finish(
                    record.execution_id,
                    expected_version=resumed.version,
                    status="completed",
                )
                self.recovery_succeeded = True
            elif outcome == "rejected":
                with pytest.raises(ExecutionRecoveryError, match="rejected execution"):
                    await restarted_manager.resume(
                        record.execution_id,
                        expected_version=checkpoint.version,
                        config_version="evaluation-agent:1",
                    )
                self.recovery_succeeded = False
            elif outcome == "config-mismatch":
                with pytest.raises(ExecutionRecoveryError, match="configuration version"):
                    await restarted_manager.resume(
                        record.execution_id,
                        expected_version=checkpoint.version,
                        config_version="evaluation-agent:2",
                    )
                self.recovery_succeeded = False
            elif outcome == "pending-approval":
                with pytest.raises(ExecutionRecoveryError, match="requires an approval"):
                    await restarted_manager.resume(
                        record.execution_id,
                        expected_version=checkpoint.version,
                        config_version="evaluation-agent:1",
                    )
                persisted = await restarted_manager.get(record.execution_id)
                assert persisted is not None
                assert persisted.status == "interrupted"
                assert persisted.version == paused.version
                assert persisted.pause is not None
                assert persisted.pause.decision == "pending"
                self.recovery_succeeded = False
            else:
                with pytest.raises(ExecutionVersionConflict, match="version does not match"):
                    await restarted_manager.resume(
                        record.execution_id,
                        expected_version=paused.version,
                        config_version="evaluation-agent:1",
                    )
                persisted = await restarted_manager.get(record.execution_id)
                assert persisted is not None
                assert persisted.status == "interrupted"
                assert persisted.version == checkpoint.version
                assert persisted.pause is not None
                assert persisted.pause.decision == "resolved"
                self.recovery_succeeded = False
            return ModelResponse(content="done")

    recovery_model = RecoveryModel()
    runtime_agent = Agent(
        AgentDefinition(
            name="checkpoint-recovery-fixture",
            model={"provider": "fixture", "model": "fixture"},
            policies={"max_steps": 2, "timeout_seconds": 2},
        ),
        model=recovery_model,
    )

    class HostRecoveryAgent:
        def __init__(self) -> None:
            self.traces: list[ExecutionTrace] = []

        async def arun(
            self,
            input: str,
            *,
            context: dict[str, Any] | None = None,
            memory: dict[str, Any] | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> ExecutionResult:
            result = await runtime_agent.arun(
                input,
                context=context,
                memory=memory,
                metadata=metadata,
            )
            result.trace.add(
                "execution_recovery", succeeded=recovery_model.recovery_succeeded is True
            )
            self.traces.append(result.trace)
            return result

    agent = HostRecoveryAgent()
    report = await evaluate_agent(
        agent,
        [
            EvaluationCase(
                id="checkpoint-recovery-succeeded",
                input="recover and complete",
                expected_output="done",
                expected_recovery_success=True,
            ),
            EvaluationCase(
                id="checkpoint-recovery-failed",
                input="recover but fail to complete",
                expected_output="done",
                expected_recovery_success=False,
            ),
            EvaluationCase(
                id="checkpoint-recovery-config-mismatch",
                input="recover with a changed configuration",
                expected_output="done",
                expected_recovery_success=False,
            ),
            EvaluationCase(
                id="checkpoint-recovery-pending-approval",
                input="resume before approval is complete",
                expected_output="done",
                expected_recovery_success=False,
            ),
            EvaluationCase(
                id="checkpoint-recovery-stale-version",
                input="resume with a stale checkpoint version",
                expected_output="done",
                expected_recovery_success=False,
            ),
        ],
    )

    assert report.passed_count == 5
    assert [result.recovery_succeeded for result in report.results] == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert report.recovery_metrics == {
        "successful_recoveries": 1,
        "failed_recoveries": 4,
        "observed_runs": 5,
        "unobserved_runs": 0,
        "success_rate": 0.2,
    }
    assert [result.trace_id for result in report.results] == [
        trace.trace_id for trace in agent.traces
    ]
    assert len({trace.trace_id for trace in agent.traces}) == 5
    assert [
        event.kind for event in agent.traces[0].events if event.kind.startswith("execution_")
    ] == [
        "execution_started",
        "execution_paused",
        "execution_pause_resolved",
        "execution_resumed",
        "execution_finished",
        "execution_recovery",
    ]
    failed_events = [
        event for event in agent.traces[1].events if event.kind.startswith("execution_")
    ]
    assert [event.kind for event in failed_events] == [
        "execution_started",
        "execution_paused",
        "execution_pause_resolved",
        "execution_recovery",
    ]
    assert failed_events[2].details["decision"] == "rejected"
    assert failed_events[3].details["succeeded"] is False
    mismatch_events = [
        event for event in agent.traces[2].events if event.kind.startswith("execution_")
    ]
    assert [event.kind for event in mismatch_events] == [
        "execution_started",
        "execution_paused",
        "execution_pause_resolved",
        "execution_recovery",
    ]
    assert mismatch_events[2].details["decision"] == "resolved"
    assert mismatch_events[3].details["succeeded"] is False
    pending_events = [
        event for event in agent.traces[3].events if event.kind.startswith("execution_")
    ]
    assert [event.kind for event in pending_events] == [
        "execution_started",
        "execution_paused",
        "execution_recovery",
    ]
    assert pending_events[2].details["succeeded"] is False
    stale_events = [
        event for event in agent.traces[4].events if event.kind.startswith("execution_")
    ]
    assert [event.kind for event in stale_events] == [
        "execution_started",
        "execution_paused",
        "execution_pause_resolved",
        "execution_recovery",
    ]
    assert stale_events[2].details["decision"] == "resolved"
    assert stale_events[3].details["succeeded"] is False


def test_evaluation_rejects_combined_expected_error_and_output_assertions() -> None:
    with pytest.raises(EvaluationError, match="cannot be combined"):
        EvaluationCase(
            id="conflicting-expectations",
            input="task",
            expected_error_type="RuntimeError",
            expected_output="done",
        )


@pytest.mark.asyncio
async def test_evaluation_repeats_cases_and_reports_consistency_and_latency() -> None:
    agent = FakeAgent(["yes", "no", "yes", "yes"])
    cases = (
        EvaluationCase(id="first", input="first", expected_output="yes"),
        EvaluationCase(id="second", input="second", expected_output="yes"),
    )

    report = await evaluate_agent(agent, cases, repeat=2)
    data = report.as_dict()

    assert [result.repetition for result in report.results] == [1, 1, 2, 2]
    assert data["case_count"] == 2
    assert data["run_count"] == 4
    assert data["repeat_count"] == 2
    assert report.score == 0.75
    assert report.consistency_rate == 0.5
    assert report.p50_latency_ms is not None
    assert report.p95_latency_ms is not None
    assert len(agent.requests) == 4


@pytest.mark.asyncio
async def test_evaluation_reports_token_usage_and_stage_latency_from_trace() -> None:
    class TraceMetricsAgent(FakeAgent):
        async def arun(
            self,
            input: str,
            *,
            context: dict[str, Any] | None = None,
            memory: dict[str, Any] | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> ExecutionResult:
            self.requests.append((input, context or {}, memory or {}, metadata or {}))
            trace = ExecutionTrace()
            trace.metadata["usage"] = {
                "prompt_tokens": 11,
                "completion_tokens": 7,
                "provider_detail": 1000,
            }
            trace.add("model_response", duration_ms=12.0)
            trace.add("persona_constraints", duration_ms=1.5)
            trace.add("verification", duration_ms=4.0)
            trace.add("persona_repair_completed", duration_ms=3.0)
            return ExecutionResult("done", trace)

    report = await evaluate_agent(
        TraceMetricsAgent(["unused"]),
        [EvaluationCase(id="metrics", input="task", expected_output="done")],
    )

    result = report.results[0].as_dict()
    assert result["token_usage"] == {
        "input_tokens": 11,
        "output_tokens": 7,
        "total_tokens": 18,
    }
    assert result["generation_latency_ms"] == 12.0
    assert result["verification_latency_ms"] == 5.5
    assert result["repair_latency_ms"] == 3.0
    metrics = report.as_dict()
    assert metrics["token_usage"] == {
        "input_tokens": 11,
        "output_tokens": 7,
        "total_tokens": 18,
        "reported_runs": 1,
        "unreported_runs": 0,
    }
    assert metrics["stage_latency_ms"]["verification"] == {
        "p50_ms": 5.5,
        "p95_ms": 5.5,
        "total_ms": 5.5,
        "reported_runs": 1,
    }


@pytest.mark.asyncio
async def test_evaluation_marks_unavailable_token_and_stage_metrics_as_none() -> None:
    report = await evaluate_agent(
        FakeAgent(["done"]),
        [EvaluationCase(id="unreported", input="task", expected_output="done")],
    )

    metrics = report.as_dict()
    assert metrics["token_usage"] == {
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "reported_runs": 0,
        "unreported_runs": 1,
    }
    assert metrics["stage_latency_ms"]["generation"]["p50_ms"] is None
    assert metrics["stage_latency_ms"]["generation"]["reported_runs"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("repeat", [0, 101, True, 1.5])
async def test_evaluation_rejects_invalid_repeat_count(repeat: Any) -> None:
    with pytest.raises(EvaluationError, match="repeat"):
        await evaluate_agent(
            FakeAgent([]),
            [EvaluationCase(id="one", input="task", expected_output="x")],
            repeat=repeat,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("actual", "expected", "passed"),
    [
        ({"label": "billing", "urgent": False}, {"urgent": False, "label": "billing"}, True),
        ({"count": True}, {"count": 1}, False),
        ({"label": "billing"}, None, False),
    ],
)
async def test_evaluation_checks_structured_output_without_reporting_values(
    actual: Any, expected: Any, passed: bool
) -> None:
    class StructuredAgent(FakeAgent):
        async def arun(self, *args: Any, **kwargs: Any) -> ExecutionResult:
            result = await super().arun(*args, **kwargs)
            return ExecutionResult(
                '{"provider formatting may vary":true}',
                result.trace,
                {"structured_output": actual},
            )

    case = EvaluationCase(
        id="structured",
        input="classify",
        expected_structured_output=expected,
    )
    report = await evaluate_agent(StructuredAgent(["ignored raw response"]), [case])

    assert report.results[0].checks[0].name == "structured_output"
    assert report.results[0].checks[0].passed is passed
    assert "billing" not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_structured_expectation_fails_when_result_has_no_parsed_value() -> None:
    report = await evaluate_agent(
        FakeAgent(["{}"]),
        [EvaluationCase(id="structured", input="task", expected_structured_output={})],
    )

    assert report.results[0].passed is False
    assert report.results[0].checks[0].name == "structured_output"
    assert report.results[0].checks[0].passed is False


def test_evaluation_bounds_expectations_per_case() -> None:
    with pytest.raises(EvaluationError, match="exceeds 1000 expectations"):
        EvaluationCase(
            id="too-many",
            input="task",
            expected_contains=("x",) * 1_000,
            expected_output="x",
        )


@pytest.mark.asyncio
async def test_evaluation_bounds_suite_expectations_before_running() -> None:
    cases = [
        EvaluationCase(
            id=f"case-{index}",
            input="task",
            expected_contains=("x",) * 1_000,
        )
        for index in range(10)
    ]
    cases.append(EvaluationCase(id="extra", input="task", expected_output="x"))

    with pytest.raises(EvaluationError, match="exceeds 10000 expectations"):
        await evaluate_agent(FakeAgent([]), cases)


@pytest.mark.asyncio
async def test_evaluation_report_bounds_tool_call_names_and_preserves_checking() -> None:
    names = tuple(f"tool_{index}" for index in range(25))
    agent = FakeAgent(["done"], tools=names)
    case = EvaluationCase(
        id="many-tools",
        input="task",
        expected_output="done",
        required_tools=(names[-1],),
    )

    report = await evaluate_agent(agent, [case])
    result = report.results[0]

    assert result.passed
    assert result.tool_call_count == 25
    assert result.tool_calls == names[:20]
    assert result.tool_calls_truncated is True
    assert result.as_dict()["tool_calls_truncated"] is True


@pytest.mark.asyncio
async def test_evaluation_records_sanitized_case_errors_and_continues() -> None:
    agent = FakeAgent([RuntimeError("private provider details"), "okay"])
    cases = (
        EvaluationCase(id="fails", input="first", expected_output="expected"),
        EvaluationCase(id="passes", input="second", expected_output="okay"),
    )

    report = await evaluate_agent(agent, cases)

    assert report.passed_count == 1
    assert report.results[0].error_type == "RuntimeError"
    assert report.results[0].checks[0].name == "execution_completed"
    assert report.results[0].checks[0].passed is False
    assert "private provider details" not in json.dumps(report.as_dict())


@pytest.mark.asyncio
async def test_evaluation_propagates_cancellation_and_rejects_duplicate_ids() -> None:
    class CancelledAgent:
        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            raise asyncio.CancelledError

    case = EvaluationCase(id="cancel", input="stop", expected_contains=("x",))
    with pytest.raises(asyncio.CancelledError):
        await evaluate_agent(CancelledAgent(), [case])
    with pytest.raises(EvaluationError, match="unique"):
        await evaluate_agent(FakeAgent(["x", "x"]), [case, case])


@pytest.mark.asyncio
async def test_evaluation_runs_against_real_stateless_agent_runtime() -> None:
    class Model:
        name = "evaluation-fixture"

        async def complete(self, **_kwargs: Any) -> ModelResponse:
            return ModelResponse(content="Approved for processing.")

    agent = Agent(
        AgentDefinition(
            name="evaluation-fixture",
            model={"provider": "fixture", "model": "fixture"},
            policies={"max_steps": 2, "timeout_seconds": 2},
        ),
        model=Model(),
    )
    async with agent:
        report = await evaluate_agent(
            agent,
            [
                EvaluationCase(
                    id="approval-wording",
                    input="Respond with the approved decision.",
                    expected_contains=("Approved", "processing"),
                )
            ],
        )

    assert report.passed_count == 1


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"id": ""}, "case id"),
        ({"id": "x" * 257}, "case id"),
        ({"input": ""}, "input must"),
        ({"input": "x" * 100_001}, "input must"),
        ({"context": []}, "context must be a JSON object"),
        ({"memory": {"bad": float("nan")}}, "finite JSON values"),
        ({"metadata": {"bad": object()}}, "finite JSON values"),
        ({"context": {"blob": "x" * (1024 * 1024 + 1)}}, "exceeds 1048576 bytes"),
        ({"expected_output": 1}, "expected_output must be a string"),
        ({"expected_structured_output": float("inf")}, "finite JSON values"),
        (
            {"expected_structured_output": {"blob": "x" * (1024 * 1024 + 1)}},
            "expected_structured_output exceeds",
        ),
        ({"expected_contains": ["x"]}, "expected_contains must be a tuple"),
        ({"required_tools": ("​", 2)}, "required_tools must be a tuple"),
        ({"forbidden_tools": ("",)}, "forbidden_tools must be a tuple"),
        ({}, "at least one expectation"),
        (
            {"context": {"blob": "x" * 900_000}, "expected_output": "y" * 200_000},
            "evaluation case exceeds",
        ),
    ],
)
def test_evaluation_case_validates_inputs_and_expectations(
    kwargs: dict[str, object], message: str
) -> None:
    values: dict[str, object] = {"id": "case", "input": "request"}
    values.update(kwargs)
    with pytest.raises(EvaluationError, match=message):
        EvaluationCase(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not-json\n", "not valid JSON"),
        (b"NaN\n", "finite JSON values"),
        (b"[]\n", "must be an object"),
        (b'{"input":"x","input":"y","expected_output":"z"}\n', "repeat keys"),
        (
            b'{"input":"x","expected_output":"z","unexpected":1}\n',
            "unknown field",
        ),
        (b'{"expected_output":"z"}\n', "requires a string input"),
        (b'{"input":1,"expected_output":"z"}\n', "requires a string input"),
        (
            b'{"input":"x","expected_output":"z","required_tools":"tool"}\n',
            "required_tools must be an array",
        ),
        (
            b'{"input":"x","expected_output":"z","context":[]}\n',
            "context must be a JSON object",
        ),
    ],
)
def test_evaluation_dataset_rejects_invalid_records(
    tmp_path: Path, content: bytes, message: str
) -> None:
    path = tmp_path / "invalid.jsonl"
    path.write_bytes(content)
    with pytest.raises(EvaluationError, match=message):
        load_evaluation_dataset(path)


def test_evaluation_dataset_handles_file_and_dataset_bounds(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    with pytest.raises(EvaluationError, match="unavailable"):
        load_evaluation_dataset(path)

    path.write_bytes(b"\xff")
    with pytest.raises(EvaluationError, match="UTF-8"):
        load_evaluation_dataset(path)

    path.write_bytes(b"\n \t\n")
    with pytest.raises(EvaluationError, match="at least one case"):
        load_evaluation_dataset(path)

    path.write_bytes(b" " * (10 * 1024 * 1024 + 1))
    with pytest.raises(EvaluationError, match="exceeds 10485760 bytes"):
        load_evaluation_dataset(path)

    path.write_text('{"input":"x","expected_output":"y"}' + " " * 1_048_600)
    with pytest.raises(EvaluationError, match="exceeds 1048576 bytes"):
        load_evaluation_dataset(path)

    record = json.dumps({"input": "x", "expected_output": "y"})
    path.write_text((record + "\n") * 1001, encoding="utf-8")
    with pytest.raises(EvaluationError, match="exceeds 1000 cases"):
        load_evaluation_dataset(path)


@pytest.mark.asyncio
async def test_evaluation_validates_suite_shape_size_and_duplicate_ids() -> None:
    case = EvaluationCase(id="one", input="task", expected_output="done")
    with pytest.raises(TypeError, match="sequence"):
        await evaluate_agent(FakeAgent([]), None)  # type: ignore[arg-type]
    with pytest.raises(EvaluationError, match="1 through 1000"):
        await evaluate_agent(FakeAgent([]), [])
    with pytest.raises(TypeError, match="EvaluationCase"):
        await evaluate_agent(FakeAgent([]), [object()])  # type: ignore[list-item]
    with pytest.raises(EvaluationError, match="unique"):
        await evaluate_agent(FakeAgent([]), [case, case])

    large_cases = [
        EvaluationCase(
            id=f"case-{index}",
            input="task",
            context={"blob": "x" * 900_000},
            expected_output="done",
        )
        for index in range(12)
    ]
    with pytest.raises(EvaluationError, match="suite exceeds"):
        await evaluate_agent(FakeAgent([]), large_cases)


def test_evaluation_result_reports_empty_suite_and_compares_json_types() -> None:
    empty = EvaluationReport((), 0.0)
    assert empty.score == 0.0
    assert empty.passed_count == 0
    assert empty.as_dict()["case_count"] == 0

    class TypedAgent(FakeAgent):
        async def arun(self, *args: Any, **kwargs: Any) -> ExecutionResult:
            result = await super().arun(*args, **kwargs)
            return ExecutionResult(
                "ok",
                result.trace,
                {"structured_output": {"values": [1, True], "enabled": True}},
            )

    report = asyncio.run(
        evaluate_agent(
            TypedAgent(["ok"]),
            [
                EvaluationCase(
                    id="nested",
                    input="task",
                    expected_structured_output={"enabled": True, "values": [1, True]},
                )
            ],
        )
    )
    assert report.results[0].passed


@pytest.mark.asyncio
async def test_evaluation_reports_long_tool_names_and_ignores_invalid_trace_names() -> None:
    class TraceAgent:
        async def arun(self, *_args: Any, **_kwargs: Any) -> ExecutionResult:
            trace = ExecutionTrace()
            trace.add("tool_call", name="t" * 80)
            trace.add("tool_call", name=7)
            return ExecutionResult("done", trace)

    report = await evaluate_agent(
        TraceAgent(),
        [EvaluationCase(id="trace", input="task", expected_output="done")],
    )
    result = report.results[0]
    assert result.passed
    assert result.tool_call_count == 1
    assert result.tool_calls == ("t" * 64,)
    assert result.tool_calls_truncated
    assert report.results[0].trace_id is not None
