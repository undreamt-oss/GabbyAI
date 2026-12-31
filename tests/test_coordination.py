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

"""Scoped agent context, validated state sharing, and dependency coordination tests."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import ValidationError

from gabby import (
    ContextItem,
    CoordinatedAgent,
    CoordinationAlreadyExistsError,
    CoordinationAuthorizationError,
    CoordinationDependencyError,
    CoordinationStateError,
    CoordinationVersionConflict,
    MultiAgentCoordinator,
    MultiAgentTask,
    ScopedContextItem,
    SQLiteCoordinationStore,
)
from gabby.coordination import (
    CoordinationError,
    CoordinationNotFoundError,
    CoordinationStoreError,
    _validate_id,
    _validate_shared_state,
    _validated_ids,
)

_STATE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "maxLength": 256},
        "risk_score": {"type": "integer", "minimum": 0, "maximum": 10},
    },
    "required": ["summary"],
    "additionalProperties": False,
}


def _set_sqlite_user_version(database: Path) -> None:
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("PRAGMA user_version = 4")


@pytest.mark.asyncio
async def test_task_state_updates_are_schema_validated_authorized_and_persistent(
    tmp_path: Path,
) -> None:
    database = tmp_path / "coordination.sqlite3"
    coordinator = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    task = await coordinator.create_task(
        task_id="support-42",
        objective_ref="case:42",
        objective_label="Resolve case 42",
        state_schema=_STATE_SCHEMA,
        initial_state={"summary": ""},
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="analyst",
        config_version="analyst:3",
        writable_state_keys=("summary", "risk_score"),
    )
    task = await coordinator.start_agent(
        task.task_id,
        "analyst",
        expected_version=task.version,
        execution_id="exec-analyst-42",
    )

    task = await coordinator.update_shared_state(
        task.task_id,
        "analyst",
        expected_version=task.version,
        updates={"summary": "Refund request needs review", "risk_score": 4},
    )
    with pytest.raises(CoordinationAuthorizationError, match="allowlist"):
        await coordinator.update_shared_state(
            task.task_id,
            "analyst",
            expected_version=task.version,
            updates={"private_notes": "do not share"},
        )
    with pytest.raises(CoordinationStateError, match="schema"):
        await coordinator.update_shared_state(
            task.task_id,
            "analyst",
            expected_version=task.version,
            updates={"risk_score": 100},
        )

    restarted = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    persisted = await restarted.get_task(task.task_id)
    assert persisted is not None
    assert persisted.version == task.version
    assert persisted.shared_state == {
        "summary": "Refund request needs review",
        "risk_score": 4,
    }
    assert persisted.agents[0].execution_id == "exec-analyst-42"


@pytest.mark.asyncio
async def test_context_distribution_requires_scope_and_recipient_match(tmp_path: Path) -> None:
    coordinator = MultiAgentCoordinator(SQLiteCoordinationStore(tmp_path / "context.sqlite3"))
    task = await coordinator.create_task(
        task_id="context-task",
        objective_ref="work:9",
        objective_label="Review the refund request",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="reviewer",
        config_version="reviewer:1",
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="writer",
        config_version="writer:1",
    )
    session_item = ScopedContextItem(
        item=ContextItem(
            item_id="session-pref",
            layer="pinned_fact",
            content="Use a concise response.",
            source="session:preference",
            source_version="5",
        ),
        scope="session",
        share_with=("reviewer", "writer"),
    )
    reviewer_task_item = ScopedContextItem(
        item=ContextItem(
            item_id="task-objective",
            layer="task_progress",
            content="Review the refund decision.",
            source="task:objective",
        ),
        scope="task",
        share_with=("reviewer",),
    )
    reviewer_private = ScopedContextItem(
        item=ContextItem(
            item_id="reviewer-draft",
            layer="structured_state",
            content={"concern": "check eligibility"},
            source="agent:reviewer",
        ),
        scope="agent_local",
        owner_agent_id="reviewer",
    )
    writer_private = ScopedContextItem(
        item=ContextItem(
            item_id="writer-draft",
            layer="structured_state",
            content={"draft": "private working state"},
            source="agent:writer",
        ),
        scope="agent_local",
        owner_agent_id="writer",
    )
    outside_audience = ScopedContextItem(
        item=ContextItem(
            item_id="outside-item",
            layer="pinned_fact",
            content="This audience is not part of this task.",
            source="host",
        ),
        scope="session",
        share_with=("reviewer", "unassigned-agent"),
    )

    reviewer = await coordinator.context_for_agent(
        task.task_id,
        "reviewer",
        session_context=(session_item,),
        task_context=(reviewer_task_item,),
        agent_local_context=(reviewer_private,),
    )
    writer = await coordinator.context_for_agent(
        task.task_id,
        "writer",
        session_context=(session_item,),
        agent_local_context=(writer_private,),
    )

    assert reviewer.task_id == writer.task_id == task.task_id
    assert reviewer.objective_ref == "work:9"
    assert reviewer.objective_label == "Review the refund request"
    assert {entry.item_id for entry in reviewer.context.provenance} == {
        "session-pref",
        "task-objective",
        "reviewer-draft",
    }
    assert {entry.item_id for entry in writer.context.provenance} == {
        "session-pref",
        "writer-draft",
    }
    with pytest.raises(CoordinationAuthorizationError, match="owner"):
        await coordinator.context_for_agent(
            task.task_id,
            "reviewer",
            agent_local_context=(writer_private,),
        )
    with pytest.raises(CoordinationAuthorizationError, match="explicitly shared"):
        await coordinator.context_for_agent(
            task.task_id,
            "writer",
            task_context=(reviewer_task_item,),
        )
    with pytest.raises(CoordinationAuthorizationError, match="outside this task"):
        await coordinator.context_for_agent(
            task.task_id,
            "reviewer",
            session_context=(outside_audience,),
        )


@pytest.mark.asyncio
async def test_agent_dependencies_gate_execution_and_block_transitive_dependents(
    tmp_path: Path,
) -> None:
    coordinator = MultiAgentCoordinator(SQLiteCoordinationStore(tmp_path / "dependencies.sqlite3"))
    task = await coordinator.create_task(
        task_id="dependent-task",
        objective_ref="work:10",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="triage",
        config_version="triage:1",
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="specialist",
        config_version="specialist:1",
        depends_on=("triage",),
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="synthesis",
        config_version="synthesis:1",
        depends_on=("specialist",),
    )
    with pytest.raises(CoordinationDependencyError, match="triage"):
        await coordinator.start_agent(
            task.task_id,
            "specialist",
            expected_version=task.version,
            execution_id="exec-specialist",
        )

    task = await coordinator.start_agent(
        task.task_id,
        "triage",
        expected_version=task.version,
        execution_id="exec-triage",
    )
    task = await coordinator.record_agent_result(
        task.task_id,
        "triage",
        expected_version=task.version,
        status="failed",
        trace_id="trace-triage",
    )
    assert [agent.status for agent in task.agents] == ["failed", "blocked", "blocked"]
    with pytest.raises(CoordinationDependencyError, match="failed or been blocked"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=task.version,
            agent_id="late-dependent",
            config_version="late:1",
            depends_on=("triage",),
        )
    task = await coordinator.finish_task(task.task_id, expected_version=task.version)
    assert task.status == "failed"


@pytest.mark.asyncio
async def test_concurrent_shared_state_updates_use_optimistic_versioning(
    tmp_path: Path,
) -> None:
    database = tmp_path / "concurrent.sqlite3"
    left = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    right = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    task = await left.create_task(
        task_id="concurrent-task",
        objective_ref="work:11",
        state_schema={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
            "additionalProperties": False,
        },
        initial_state={"summary": ""},
    )
    task = await left.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="left-agent",
        config_version="left:1",
        writable_state_keys=("summary",),
    )
    task = await left.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="right-agent",
        config_version="right:1",
        writable_state_keys=("summary",),
    )
    task = await left.start_agent(
        task.task_id,
        "left-agent",
        expected_version=task.version,
        execution_id="exec-left",
    )
    task = await left.start_agent(
        task.task_id,
        "right-agent",
        expected_version=task.version,
        execution_id="exec-right",
    )

    async def update(manager: MultiAgentCoordinator, agent_id: str, value: str) -> str:
        try:
            await manager.update_shared_state(
                task.task_id,
                agent_id,
                expected_version=task.version,
                updates={"summary": value},
            )
        except CoordinationVersionConflict:
            return "conflict"
        return "updated"

    outcomes = await asyncio.gather(
        update(left, "left-agent", "left result"),
        update(right, "right-agent", "right result"),
    )
    assert sorted(outcomes) == ["conflict", "updated"]


@pytest.mark.asyncio
async def test_tasks_are_isolated_and_store_schema_version_does_not_use_user_version(
    tmp_path: Path,
) -> None:
    database = tmp_path / "isolated.sqlite3"
    coordinator = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    first = await coordinator.create_task(
        task_id="task-one",
        objective_ref="work:one",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    second = await coordinator.create_task(
        task_id="task-two",
        objective_ref="work:two",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    await asyncio.to_thread(_set_sqlite_user_version, database)

    reopened = MultiAgentCoordinator(SQLiteCoordinationStore(database))
    assert (await reopened.get_task(first.task_id)) == first
    assert (await reopened.get_task(second.task_id)) == second
    with pytest.raises(CoordinationAlreadyExistsError):
        await reopened.create_task(
            task_id=first.task_id,
            objective_ref="work:duplicate",
            state_schema={"type": "object"},
        )


def test_coordination_models_reject_invalid_state_schema_and_dependency_cycles() -> None:
    with pytest.raises(ValidationError, match="state_schema"):
        MultiAgentTask.model_validate(
            {
                "task_id": "invalid-schema",
                "version": 1,
                "status": "running",
                "objective_ref": "work:1",
                "state_schema": {"type": "not-a-json-schema-type"},
                "created_at": 1.0,
                "updated_at": 1.0,
            }
        )


def test_coordination_schema_validation_rejects_external_refs_and_keeps_local_refs() -> None:
    with pytest.raises(ValidationError, match="external references"):
        MultiAgentTask(
            task_id="external-ref",
            version=1,
            objective_ref="work:external-ref",
            state_schema={"$ref": "https://example.invalid/state.json"},
            created_at=1,
            updated_at=1,
        )
    with pytest.raises(CoordinationStateError, match="external references"):
        _validate_shared_state(
            {"$ref": "https://example.invalid/state.json"},
            {},
        )

    local_schema = {
        "type": "object",
        "$defs": {"summary": {"type": "string"}},
        "properties": {"summary": {"$ref": "#/$defs/summary"}},
        "required": ["summary"],
        "additionalProperties": False,
    }
    _validate_shared_state(local_schema, {"summary": "local reference"})


@pytest.mark.asyncio
async def test_sqlite_store_returns_the_snapshot_it_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SQLiteCoordinationStore(tmp_path / "snapshots.sqlite3")
    task = MultiAgentTask(
        task_id="snapshot-task",
        version=1,
        objective_ref="work:snapshot",
        state_schema={
            "type": "object",
            "properties": {"items": {"type": "array", "items": {"type": "string"}}},
            "required": ["items"],
            "additionalProperties": False,
        },
        shared_state={"items": ["A"]},
        created_at=1,
        updated_at=1,
    )
    persisted_payloads: list[str] = []

    def create_then_mutate(snapshot: MultiAgentTask) -> None:
        from gabby.coordination_sqlite import _serialize_task

        persisted_payloads.append(_serialize_task(snapshot))
        task.shared_state["items"].append("B")

    monkeypatch.setattr(store, "_create_sync", create_then_mutate)
    created = await store.create(task)
    assert created.shared_state == {"items": ["A"]}
    assert MultiAgentTask.model_validate_json(persisted_payloads[-1]) == created

    updated_input = created.model_copy(deep=True, update={"version": 2})
    updated_input.shared_state["items"].append("B")

    def update_then_mutate(snapshot: MultiAgentTask, expected_version: int) -> None:
        from gabby.coordination_sqlite import _serialize_task

        assert expected_version == 1
        persisted_payloads.append(_serialize_task(snapshot))
        updated_input.shared_state["items"].append("C")

    monkeypatch.setattr(store, "_update_sync", update_then_mutate)
    updated = await store.update(updated_input, expected_version=1)
    assert updated.shared_state == {"items": ["A", "B"]}
    assert MultiAgentTask.model_validate_json(persisted_payloads[-1]) == updated


@pytest.mark.parametrize(
    ("scope", "share_with", "owner_agent_id"),
    [
        ("agent_local", (), None),
        ("agent_local", ("agent",), "agent"),
        ("task", (), None),
        ("session", ("agent",), "agent"),
        ("session", ("agent", "agent"), None),
    ],
)
def test_scoped_context_rejects_ambiguous_audiences(
    scope: Literal["session", "task", "agent_local"],
    share_with: tuple[str, ...],
    owner_agent_id: str | None,
) -> None:
    with pytest.raises(ValidationError):
        ScopedContextItem(
            item=ContextItem(
                item_id="invalid-scope",
                layer="pinned_fact",
                content="context",
                source="test",
            ),
            scope=scope,
            share_with=share_with,
            owner_agent_id=owner_agent_id,
        )


@pytest.mark.asyncio
async def test_coordinator_rejects_invalid_inputs_and_context_duplicates(tmp_path: Path) -> None:
    store = SQLiteCoordinationStore(tmp_path / "validation.sqlite3")
    coordinator = MultiAgentCoordinator(store)
    with pytest.raises(TypeError, match="assemble"):
        MultiAgentCoordinator(store, context_assembler=object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="state_schema"):
        await coordinator.create_task(objective_ref="x", state_schema=[])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="initial_state"):
        await coordinator.create_task(
            objective_ref="x",
            state_schema={},
            initial_state=[],  # type: ignore[arg-type]
        )

    with pytest.raises(CoordinationNotFoundError):
        await coordinator.context_for_agent("missing", "agent")
    with pytest.raises(ValueError, match="task_id"):
        await coordinator.get_task("")
    task = await coordinator.create_task(
        task_id="validation-task",
        objective_ref="work:validation",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="agent",
        config_version="agent:1",
    )
    with pytest.raises(CoordinationError, match="already assigned"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=task.version,
            agent_id="agent",
            config_version="agent:1",
        )
    with pytest.raises(CoordinationError, match="declared"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=task.version,
            agent_id="other",
            config_version="other:1",
            writable_state_keys=("unknown",),
        )
    with pytest.raises(CoordinationDependencyError, match="assigned"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=task.version,
            agent_id="other",
            config_version="other:1",
            depends_on=("missing",),
        )
    item = ScopedContextItem(
        item=ContextItem(
            item_id="duplicate",
            layer="pinned_fact",
            content="shared",
            source="test",
        ),
        scope="session",
        share_with=("agent",),
    )
    with pytest.raises(CoordinationError, match="unique"):
        await coordinator.context_for_agent(
            task.task_id,
            "agent",
            session_context=(item,),
            task_context=(
                ScopedContextItem(
                    item=item.item,
                    scope="task",
                    share_with=("agent",),
                ),
            ),
        )
    with pytest.raises(TypeError, match="sequence"):
        await coordinator.context_for_agent(task.task_id, "agent", session_context="bad")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="different scope"):
        await coordinator.context_for_agent(
            task.task_id,
            "agent",
            session_context=(
                ScopedContextItem(
                    item=ContextItem(
                        item_id="wrong-scope",
                        layer="pinned_fact",
                        content="wrong",
                        source="test",
                    ),
                    scope="task",
                    share_with=("agent",),
                ),
            ),
        )
    with pytest.raises(CoordinationAuthorizationError, match="not assigned"):
        await coordinator.context_for_agent(task.task_id, "unassigned")
    many_items = tuple(
        ScopedContextItem(
            item=ContextItem(
                item_id=f"item-{index}",
                layer="pinned_fact",
                content="context",
                source="test",
            ),
            scope="session",
            share_with=("agent",),
        )
        for index in range(1_001)
    )
    with pytest.raises(CoordinationError, match="exceeds"):
        await coordinator.context_for_agent(task.task_id, "agent", session_context=many_items)


@pytest.mark.asyncio
async def test_coordinator_lifecycle_validation_and_successful_completion(tmp_path: Path) -> None:
    coordinator = MultiAgentCoordinator(SQLiteCoordinationStore(tmp_path / "lifecycle.sqlite3"))
    task = await coordinator.create_task(
        task_id="lifecycle-task",
        objective_ref="work:lifecycle",
        state_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    with pytest.raises(CoordinationError, match="at least one"):
        await coordinator.finish_task(task.task_id, expected_version=task.version)
    with pytest.raises(ValueError, match="task_id"):
        await coordinator.get_task("")
    with pytest.raises(ValueError, match="expected_version"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=True,
            agent_id="agent",
            config_version="agent:1",
        )
    with pytest.raises(CoordinationNotFoundError):
        await coordinator.finish_task("missing", expected_version=1)
    with pytest.raises(CoordinationVersionConflict):
        await coordinator.finish_task(task.task_id, expected_version=task.version + 1)
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="agent",
        config_version="agent:1",
    )
    with pytest.raises(CoordinationAuthorizationError, match="not assigned"):
        await coordinator.update_shared_state(
            task.task_id, "unknown", expected_version=task.version, updates={"x": 1}
        )
    with pytest.raises(CoordinationAuthorizationError, match="running participant"):
        await coordinator.update_shared_state(
            task.task_id, "agent", expected_version=task.version, updates={"x": 1}
        )
    with pytest.raises(CoordinationError, match="running participant"):
        await coordinator.record_agent_result(
            task.task_id, "agent", expected_version=task.version, status="completed"
        )
    task = await coordinator.start_agent(
        task.task_id,
        "agent",
        expected_version=task.version,
        execution_id="exec-agent",
    )
    with pytest.raises(CoordinationError, match="pending agents"):
        await coordinator.start_agent(
            task.task_id,
            "agent",
            expected_version=task.version,
            execution_id="another-execution",
        )
    with pytest.raises(TypeError, match="non-empty mapping"):
        await coordinator.update_shared_state(
            task.task_id, "agent", expected_version=task.version, updates={}
        )
    with pytest.raises(CoordinationDependencyError, match="all agents"):
        await coordinator.finish_task(task.task_id, expected_version=task.version)
    task = await coordinator.assign_agent(
        task.task_id,
        expected_version=task.version,
        agent_id="second-agent",
        config_version="second:1",
    )
    with pytest.raises(CoordinationError, match="already assigned"):
        await coordinator.start_agent(
            task.task_id,
            "second-agent",
            expected_version=task.version,
            execution_id="exec-agent",
        )
    task = await coordinator.start_agent(
        task.task_id,
        "second-agent",
        expected_version=task.version,
        execution_id="exec-second-agent",
    )
    task = await coordinator.record_agent_result(
        task.task_id,
        "agent",
        expected_version=task.version,
        status="completed",
        result_ref="result:agent",
        trace_id="trace-agent",
    )
    task = await coordinator.record_agent_result(
        task.task_id,
        "second-agent",
        expected_version=task.version,
        status="completed",
    )
    task = await coordinator.finish_task(task.task_id, expected_version=task.version)
    assert task.status == "completed"
    with pytest.raises(CoordinationError, match="terminal"):
        await coordinator.assign_agent(
            task.task_id,
            expected_version=task.version,
            agent_id="late-agent",
            config_version="late:1",
        )


@pytest.mark.parametrize(
    "schema,state",
    [
        ({"type": "object"}, {"bad": object()}),
        ({"type": "object"}, {"large": "x" * 300_000}),
        ({"type": "object"}, {"bad": float("nan")}),
    ],
)
def test_coordination_state_json_must_be_finite_and_bounded(
    schema: dict[str, Any], state: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        MultiAgentTask(
            task_id="bounded",
            version=1,
            objective_ref="work:bounded",
            state_schema=schema,
            shared_state=state,
            created_at=1,
            updated_at=1,
        )


@pytest.mark.asyncio
async def test_sqlite_coordination_store_validates_arguments_and_corrupt_records(
    tmp_path: Path,
) -> None:
    for path in ("", ":memory:"):
        with pytest.raises(ValueError, match="path"):
            SQLiteCoordinationStore(path)
    for timeout in (True, 0, 31, float("nan")):
        with pytest.raises(ValueError, match="busy_timeout"):
            SQLiteCoordinationStore(tmp_path / "invalid.sqlite3", busy_timeout_seconds=timeout)
    store = SQLiteCoordinationStore(tmp_path / "adapter.sqlite3")
    with pytest.raises(ValueError, match="task_id"):
        await store.get("")
    with pytest.raises(TypeError, match="MultiAgentTask"):
        await store.create(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="MultiAgentTask"):
        await store.update(object(), expected_version=1)  # type: ignore[arg-type]

    coordinator = MultiAgentCoordinator(store)
    task = await coordinator.create_task(
        task_id="adapter-task",
        objective_ref="work:adapter",
        state_schema={"type": "object"},
    )
    with pytest.raises(CoordinationAlreadyExistsError):
        await store.create(task)
    with pytest.raises(ValueError, match="expected_version"):
        await store.update(task, expected_version=True)
    with pytest.raises(ValueError, match="version"):
        await store.update(task, expected_version=1)
    with pytest.raises(CoordinationNotFoundError):
        missing = task.model_copy(update={"task_id": "missing", "version": 2})
        await store.update(missing, expected_version=1)

    with closing(sqlite3.connect(store.path)) as connection, connection:
        connection.execute(
            "UPDATE gabby_coordinated_tasks SET payload = ? WHERE task_id = ?",
            ("not-json", task.task_id),
        )
    with pytest.raises(CoordinationStoreError, match="Stored coordinated task"):
        await store.get(task.task_id)


@pytest.mark.parametrize(
    "agent_overrides",
    [
        {"agent_id": "agent", "depends_on": ("agent",)},
        {"agent_id": "agent", "depends_on": ("unknown",)},
        {"agent_id": "agent", "depends_on": ("other", "other")},
        {"agent_id": "agent", "writable_state_keys": ("key", "key")},
        {"agent_id": "agent", "writable_state_keys": ("unknown",)},
        {"agent_id": "agent", "execution_id": "exec", "status": "pending"},
        {"agent_id": "agent", "status": "running"},
        {"agent_id": "agent", "status": "completed"},
        {"agent_id": "agent", "status": "blocked"},
    ],
)
def test_task_model_rejects_invalid_participant_invariants(
    agent_overrides: dict[str, Any],
) -> None:
    agent_defaults: dict[str, Any] = {
        "config_version": "agent:1",
        "status": "pending",
    }
    agent_defaults.update(agent_overrides)
    agent = CoordinatedAgent.model_construct(**agent_defaults)
    task_data: dict[str, Any] = {
        "task_id": "invalid-agent",
        "version": 1,
        "objective_ref": "work:invalid-agent",
        "state_schema": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "additionalProperties": False,
        },
        "shared_state": {},
        "agents": (agent,),
        "created_at": 1,
        "updated_at": 1,
    }
    with pytest.raises(ValidationError):
        MultiAgentTask.model_validate(task_data)


@pytest.mark.parametrize(
    "agents",
    [
        (
            {"agent_id": "same", "config_version": "a:1"},
            {"agent_id": "same", "config_version": "b:1"},
        ),
        (
            {"agent_id": "one", "config_version": "a:1", "execution_id": "exec"},
            {"agent_id": "two", "config_version": "b:1", "execution_id": "exec"},
        ),
    ],
)
def test_task_model_rejects_duplicate_agent_and_execution_ids(
    agents: tuple[dict[str, Any], ...],
) -> None:
    with pytest.raises(ValidationError):
        MultiAgentTask.model_validate(
            {
                "task_id": "duplicate-agent",
                "version": 1,
                "objective_ref": "work:duplicate-agent",
                "state_schema": {"type": "object"},
                "agents": agents,
                "created_at": 1,
                "updated_at": 1,
            }
        )


def test_task_model_rejects_duplicate_known_dependencies() -> None:
    with pytest.raises(ValidationError, match="dependencies must be unique"):
        MultiAgentTask.model_validate(
            {
                "task_id": "duplicate-dependencies",
                "version": 1,
                "objective_ref": "work:duplicate-dependencies",
                "state_schema": {"type": "object"},
                "agents": (
                    {"agent_id": "base", "config_version": "base:1"},
                    {
                        "agent_id": "dependent",
                        "config_version": "dependent:1",
                        "depends_on": ("base", "base"),
                    },
                ),
                "created_at": 1,
                "updated_at": 1,
            }
        )


def test_task_model_rejects_invalid_timestamp_state_and_terminal_status() -> None:
    base: dict[str, Any] = {
        "task_id": "invalid-invariants",
        "version": 1,
        "objective_ref": "work:invalid-invariants",
        "state_schema": {"type": "object", "required": ["required"]},
        "created_at": 2,
        "updated_at": 1,
    }
    with pytest.raises(ValidationError, match="updated_at"):
        MultiAgentTask.model_validate(base)
    with pytest.raises(ValidationError, match="shared_state"):
        MultiAgentTask.model_validate({**base, "created_at": 1, "updated_at": 1})
    agent = {"agent_id": "agent", "config_version": "agent:1"}
    with pytest.raises(ValidationError, match="completed tasks"):
        MultiAgentTask.model_validate(
            {
                **base,
                "created_at": 1,
                "updated_at": 1,
                "state_schema": {"type": "object"},
                "status": "completed",
                "agents": (agent,),
            }
        )
    with pytest.raises(ValidationError, match="failed tasks"):
        MultiAgentTask.model_validate(
            {
                **base,
                "created_at": 1,
                "updated_at": 1,
                "state_schema": {"type": "object"},
                "status": "failed",
                "agents": (agent,),
            }
        )


def test_identifier_validation_rejects_invalid_unicode_and_sequences() -> None:
    with pytest.raises(ValueError, match="characters"):
        _validate_id("", "id")
    with pytest.raises(ValueError, match="characters"):
        _validate_id("x" * 129, "id")
    with pytest.raises(ValueError, match="valid UTF-8"):
        _validate_id("\ud800", "id")
    with pytest.raises(TypeError, match="sequence"):
        _validated_ids("single", "ids", maximum=2)
    with pytest.raises(ValueError, match="more than"):
        _validated_ids(("one", "two", "three"), "ids", maximum=2)
    with pytest.raises(ValueError, match="unique"):
        _validated_ids(("same", "same"), "ids", maximum=2)


def test_sqlite_coordination_store_rejects_newer_schema(tmp_path: Path) -> None:
    database = tmp_path / "future-schema.sqlite3"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "CREATE TABLE gabby_coordination_metadata "
            "(id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL)"
        )
        connection.execute(
            "INSERT INTO gabby_coordination_metadata (id, schema_version) VALUES (1, 999)"
        )
    with pytest.raises(CoordinationStoreError, match="newer"):
        SQLiteCoordinationStore(database)._connect()
    with pytest.raises(CoordinationStoreError, match="newer"):
        SQLiteCoordinationStore(database)._get_sync("task")


@pytest.mark.asyncio
async def test_sqlite_coordination_store_wraps_unexpected_and_sqlite_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SQLiteCoordinationStore(tmp_path / "error-mapping.sqlite3")
    coordinator = MultiAgentCoordinator(store)
    task = await coordinator.create_task(
        task_id="error-mapping",
        objective_ref="work:error-mapping",
        state_schema={"type": "object"},
    )
    with pytest.raises(ValueError, match="version 1"):
        await store.create(task.model_copy(update={"version": 2}))

    broken_create = SQLiteCoordinationStore(tmp_path)
    with pytest.raises(CoordinationStoreError, match="Could not write"):
        broken_create._create_sync(task)
    with pytest.raises(CoordinationStoreError, match="Could not create"):
        await broken_create.create(task)

    monkeypatch_store = SQLiteCoordinationStore(tmp_path / "monkeypatch.sqlite3")

    def fail_get(task_id: str) -> MultiAgentTask | None:
        raise RuntimeError(task_id)

    def fail_create(created: MultiAgentTask) -> None:
        raise RuntimeError(created.task_id)

    def fail_update(updated: MultiAgentTask, expected_version: int) -> None:
        raise RuntimeError(f"{updated.task_id}:{expected_version}")

    monkeypatch.setattr(monkeypatch_store, "_get_sync", fail_get)
    with pytest.raises(CoordinationStoreError, match="Could not read"):
        await monkeypatch_store.get("valid-id")
    monkeypatch.setattr(monkeypatch_store, "_create_sync", fail_create)
    with pytest.raises(CoordinationStoreError, match="Could not create"):
        await monkeypatch_store.create(task)
    monkeypatch.setattr(monkeypatch_store, "_update_sync", fail_update)
    with pytest.raises(CoordinationStoreError, match="Could not update"):
        await monkeypatch_store.update(task.model_copy(update={"version": 2}), expected_version=1)

    stale = task.model_copy(update={"version": 3})
    with pytest.raises(CoordinationVersionConflict):
        await store.update(stale, expected_version=2)

    base: dict[str, Any] = {
        "task_id": "cycle",
        "version": 1,
        "status": "running",
        "objective_ref": "work:2",
        "state_schema": {"type": "object"},
        "created_at": 1.0,
        "updated_at": 1.0,
    }
    with pytest.raises(ValidationError, match="acyclic"):
        MultiAgentTask.model_validate(
            {
                **base,
                "agents": (
                    CoordinatedAgent(
                        agent_id="one",
                        config_version="agent:1",
                        depends_on=("two",),
                    ),
                    CoordinatedAgent(
                        agent_id="two",
                        config_version="agent:1",
                        depends_on=("one",),
                    ),
                ),
            }
        )
