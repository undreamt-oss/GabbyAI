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
from typing import Any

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

_STATE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "maxLength": 256},
        "risk_score": {"type": "integer", "minimum": 0, "maximum": 10},
    },
    "required": ["summary"],
    "additionalProperties": False,
}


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
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("PRAGMA user_version = 4")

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
