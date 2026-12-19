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

"""Explicit multi-agent context distribution and versioned shared task state."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, Protocol
from uuid import uuid4

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.exceptions import ValidationError as JSONValidationError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
)
from referencing import Registry
from referencing.exceptions import Unresolvable

from .context import ContextAssembler, ContextItem, ContextManager, ContextSnapshot

MAX_COORDINATION_AGENTS = 100
MAX_COORDINATION_STATE_BYTES = 262_144
MAX_COORDINATION_RECORD_BYTES = 1_048_576
MAX_AGENT_CONTEXT_RECIPIENTS = 100
MAX_DISTRIBUTED_CONTEXT_ITEMS = 1_000

_Id = Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]
_Reference = Annotated[StrictStr, StringConstraints(min_length=1, max_length=1_024)]
_JsonObject = dict[str, Any]

AgentStatus = Literal["pending", "running", "completed", "failed", "blocked"]
TaskStatus = Literal["running", "completed", "failed"]
ContextScope = Literal["session", "task", "agent_local"]


class CoordinationError(ValueError):
    """Base error for invalid or unavailable multi-agent coordination operations."""


class CoordinationNotFoundError(CoordinationError):
    """The requested coordinated task does not exist."""


class CoordinationAlreadyExistsError(CoordinationError):
    """A coordinated task with the requested identifier already exists."""


class CoordinationVersionConflict(CoordinationError):
    """The shared task state changed after the caller read its version."""


class CoordinationStoreError(CoordinationError):
    """A coordination persistence operation failed."""


class CoordinationDependencyError(CoordinationError):
    """An agent cannot start because one or more dependencies are incomplete."""


class CoordinationAuthorizationError(CoordinationError):
    """An agent is not authorized to read or update the requested shared state."""


class CoordinationStateError(CoordinationError):
    """A proposed shared-state update is invalid under the task's schema."""


class CoordinatedAgent(BaseModel):
    """One explicitly assigned participant and its scoped update permissions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: _Id
    execution_id: _Id | None = None
    config_version: _Id
    status: AgentStatus = "pending"
    depends_on: tuple[_Id, ...] = Field(default=(), max_length=MAX_COORDINATION_AGENTS)
    writable_state_keys: tuple[_Id, ...] = Field(default=(), max_length=128)
    result_ref: _Reference | None = None
    trace_id: _Id | None = None
    started_at: FiniteFloat | None = Field(default=None, ge=0)
    completed_at: FiniteFloat | None = Field(default=None, ge=0)


class MultiAgentTask(BaseModel):
    """Versioned, schema-validated shared state for a bounded set of agent executions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: _Id = Field(default_factory=lambda: str(uuid4()))
    version: StrictInt = Field(ge=1)
    status: TaskStatus = "running"
    objective_ref: _Reference
    objective_label: Annotated[StrictStr, StringConstraints(max_length=2_048)] | None = None
    state_schema: _JsonObject
    shared_state: _JsonObject = Field(default_factory=dict)
    agents: tuple[CoordinatedAgent, ...] = Field(default=(), max_length=MAX_COORDINATION_AGENTS)
    created_at: FiniteFloat = Field(ge=0)
    updated_at: FiniteFloat = Field(ge=0)

    def model_post_init(self, __context: Any) -> None:
        """Validate the JSON Schema, shared state, participant graph, and serialized bounds."""
        _validate_task(self)


class ScopedContextItem(BaseModel):
    """One context item with an explicit audience and a non-overlapping ownership scope."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item: ContextItem
    scope: ContextScope
    share_with: tuple[_Id, ...] = Field(default=(), max_length=MAX_AGENT_CONTEXT_RECIPIENTS)
    owner_agent_id: _Id | None = None

    def model_post_init(self, __context: Any) -> None:
        """Reject ambiguous audience or ownership declarations."""
        if self.scope == "agent_local":
            if self.owner_agent_id is None or self.share_with:
                raise ValueError("agent-local context requires one owner and no shared audience")
        elif self.owner_agent_id is not None or not self.share_with:
            raise ValueError("session and task context require an explicit audience and no owner")
        if len(self.share_with) != len(set(self.share_with)):
            raise ValueError("context audience must not contain duplicate agent IDs")


class AgentContextSnapshot(BaseModel):
    """An execution-ready context snapshot addressed to one task participant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: _Id
    agent_id: _Id
    task_version: StrictInt = Field(ge=1)
    objective_ref: _Reference
    objective_label: Annotated[StrictStr, StringConstraints(max_length=2_048)] | None = None
    context: ContextSnapshot


class CoordinationStore(Protocol):
    """Persistence contract for task-scoped shared state and participant execution records."""

    async def create(self, task: MultiAgentTask) -> MultiAgentTask:
        """Create a new version-one coordinated task."""
        ...

    async def get(self, task_id: str) -> MultiAgentTask | None:
        """Load a validated shared task snapshot."""
        ...

    async def update(self, task: MultiAgentTask, *, expected_version: int) -> MultiAgentTask:
        """Atomically replace a task only when the shared version still matches."""
        ...


class MultiAgentCoordinator:
    """Coordinate explicit context sharing, task state, and dependent agent runs."""

    def __init__(
        self,
        store: CoordinationStore,
        *,
        context_assembler: ContextAssembler | None = None,
    ) -> None:
        if context_assembler is not None and not callable(
            getattr(context_assembler, "assemble", None)
        ):
            raise TypeError("context_assembler must implement assemble()")
        self.store = store
        self.context_assembler = (
            context_assembler if context_assembler is not None else ContextManager()
        )

    async def create_task(
        self,
        *,
        objective_ref: str,
        state_schema: Mapping[str, Any],
        initial_state: Mapping[str, Any] | None = None,
        task_id: str | None = None,
        objective_label: str | None = None,
    ) -> MultiAgentTask:
        """Create an isolated task state record with a host-supplied JSON Schema."""
        if not isinstance(state_schema, Mapping):
            raise TypeError("state_schema must be a JSON Schema mapping")
        if initial_state is not None and not isinstance(initial_state, Mapping):
            raise TypeError("initial_state must be a mapping")
        now = time.time()
        task = MultiAgentTask(
            task_id=task_id if task_id is not None else str(uuid4()),
            version=1,
            status="running",
            objective_ref=objective_ref,
            objective_label=objective_label,
            state_schema=dict(state_schema),
            shared_state=dict(initial_state or {}),
            created_at=now,
            updated_at=now,
        )
        return await self.store.create(task)

    async def get_task(self, task_id: str) -> MultiAgentTask | None:
        """Read a snapshot of task state and assigned agent executions."""
        _validate_id(task_id, "task_id")
        return await self.store.get(task_id)

    async def assign_agent(
        self,
        task_id: str,
        *,
        expected_version: int,
        agent_id: str,
        config_version: str,
        depends_on: Sequence[str] = (),
        writable_state_keys: Sequence[str] = (),
    ) -> MultiAgentTask:
        """Add one participant with explicit dependencies and a field-level write allowlist."""
        current = await self._current(task_id, expected_version)
        _require_open_task(current)
        _validate_id(agent_id, "agent_id")
        _validate_id(config_version, "config_version")
        dependencies = _validated_ids(depends_on, "depends_on", maximum=MAX_COORDINATION_AGENTS)
        write_keys = _validated_ids(writable_state_keys, "writable_state_keys", maximum=128)
        if any(agent.agent_id == agent_id for agent in current.agents):
            raise CoordinationError(f"agent {agent_id!r} is already assigned")
        properties = current.state_schema.get("properties", {})
        if any(key not in properties for key in write_keys):
            raise CoordinationError("writable_state_keys must name declared state properties")
        known_agents = {agent.agent_id for agent in current.agents}
        if any(dependency not in known_agents for dependency in dependencies):
            raise CoordinationDependencyError("agent dependencies must name assigned participants")
        failed_dependencies = {
            agent.agent_id
            for agent in current.agents
            if agent.status in ("failed", "blocked")
        } & set(dependencies)
        if failed_dependencies:
            failed_ids = ", ".join(sorted(failed_dependencies))
            raise CoordinationDependencyError(
                f"agent dependencies have failed or been blocked: {failed_ids}"
            )
        participant = CoordinatedAgent(
            agent_id=agent_id,
            config_version=config_version,
            depends_on=dependencies,
            writable_state_keys=write_keys,
        )
        return await self._save(current, agents=(*current.agents, participant))

    async def context_for_agent(
        self,
        task_id: str,
        agent_id: str,
        *,
        session_context: Sequence[ScopedContextItem] = (),
        task_context: Sequence[ScopedContextItem] = (),
        agent_local_context: Sequence[ScopedContextItem] = (),
        token_budget: int | None = None,
    ) -> AgentContextSnapshot:
        """Assemble only context explicitly addressed to this assigned agent.

        The caller must authenticate session access before supplying session items. Task items name
        recipients explicitly, and local items are accepted only for their declared owner.
        """
        task = await self.get_task(task_id)
        if task is None:
            raise CoordinationNotFoundError("coordinated task does not exist")
        _require_participant(task, agent_id)
        assigned_agent_ids = {agent.agent_id for agent in task.agents}
        selected: list[ContextItem] = []
        for scope, entries in (
            ("session", session_context),
            ("task", task_context),
            ("agent_local", agent_local_context),
        ):
            if isinstance(entries, (str, bytes)) or not isinstance(entries, Sequence):
                raise TypeError(f"{scope}_context must be a sequence of ScopedContextItem values")
            for entry in entries:
                if not isinstance(entry, ScopedContextItem) or entry.scope != scope:
                    raise TypeError(f"{scope}_context contains an item with a different scope")
                if not set(entry.share_with) <= assigned_agent_ids:
                    raise CoordinationAuthorizationError(
                        "context audience contains an agent outside this task"
                    )
                if scope == "agent_local":
                    if entry.owner_agent_id != agent_id:
                        raise CoordinationAuthorizationError(
                            "agent-local context is visible only to its owner"
                        )
                elif agent_id not in entry.share_with:
                    raise CoordinationAuthorizationError(
                        f"{scope} context was not explicitly shared with this agent"
                    )
                selected.append(entry.item)
                if len(selected) > MAX_DISTRIBUTED_CONTEXT_ITEMS:
                    raise CoordinationError(
                        f"context distribution exceeds {MAX_DISTRIBUTED_CONTEXT_ITEMS} items"
                    )
        item_ids = [item.item_id for item in selected]
        if len(item_ids) != len(set(item_ids)):
            raise CoordinationError("context item IDs must be unique across scopes")
        snapshot = self.context_assembler.assemble(selected, token_budget=token_budget)
        return AgentContextSnapshot(
            task_id=task.task_id,
            agent_id=agent_id,
            task_version=task.version,
            objective_ref=task.objective_ref,
            objective_label=task.objective_label,
            context=snapshot,
        )

    async def update_shared_state(
        self,
        task_id: str,
        agent_id: str,
        *,
        expected_version: int,
        updates: Mapping[str, Any],
    ) -> MultiAgentTask:
        """Apply a schema-validated patch restricted to the agent's assigned writable fields."""
        current = await self._current(task_id, expected_version)
        _require_open_task(current)
        participant = _require_participant(current, agent_id)
        if participant.status != "running":
            raise CoordinationAuthorizationError("only a running participant can update task state")
        if not isinstance(updates, Mapping) or not updates:
            raise TypeError("updates must be a non-empty mapping")
        keys = set(updates)
        allowed = set(participant.writable_state_keys)
        if not keys <= allowed:
            raise CoordinationAuthorizationError(
                "agent update includes fields outside its allowlist"
            )
        merged = {**current.shared_state, **dict(updates)}
        _validate_shared_state(current.state_schema, merged)
        return await self._save(current, shared_state=merged)

    async def start_agent(
        self,
        task_id: str,
        agent_id: str,
        *,
        expected_version: int,
        execution_id: str,
    ) -> MultiAgentTask:
        """Record the start of an assigned agent after all dependencies have completed."""
        current = await self._current(task_id, expected_version)
        _require_open_task(current)
        _validate_id(execution_id, "execution_id")
        participant = _require_participant(current, agent_id)
        if participant.status != "pending":
            raise CoordinationError("only pending agents can start")
        by_id = {agent.agent_id: agent for agent in current.agents}
        incomplete = [
            dependency
            for dependency in participant.depends_on
            if by_id[dependency].status != "completed"
        ]
        if incomplete:
            raise CoordinationDependencyError(
                "agent dependencies are incomplete: " + ", ".join(incomplete)
            )
        if any(agent.execution_id == execution_id for agent in current.agents):
            raise CoordinationError("execution_id is already assigned to another agent")
        updated = participant.model_copy(
            update={"execution_id": execution_id, "status": "running", "started_at": time.time()}
        )
        agents = tuple(updated if agent.agent_id == agent_id else agent for agent in current.agents)
        return await self._save(current, agents=agents)

    async def record_agent_result(
        self,
        task_id: str,
        agent_id: str,
        *,
        expected_version: int,
        status: Literal["completed", "failed"],
        result_ref: str | None = None,
        trace_id: str | None = None,
    ) -> MultiAgentTask:
        """Record a bounded result reference and trace ID without sharing private agent output."""
        current = await self._current(task_id, expected_version)
        _require_open_task(current)
        participant = _require_participant(current, agent_id)
        if participant.status != "running":
            raise CoordinationError("only a running participant can record a result")
        now = max(time.time(), participant.started_at or 0)
        updated = participant.model_copy(
            update={
                "status": status,
                "result_ref": result_ref,
                "trace_id": trace_id,
                "completed_at": now,
            }
        )
        if status == "failed":
            agents = _block_dependents(current.agents, updated, agent_id, now)
        else:
            agents = tuple(
                updated if agent.agent_id == agent_id else agent for agent in current.agents
            )
        return await self._save(current, agents=agents)

    async def finish_task(
        self,
        task_id: str,
        *,
        expected_version: int,
    ) -> MultiAgentTask:
        """Close a task after every assigned participant has reached a terminal state."""
        current = await self._current(task_id, expected_version)
        _require_open_task(current)
        if not current.agents:
            raise CoordinationError("a task needs at least one assigned agent before completion")
        if any(agent.status in ("pending", "running") for agent in current.agents):
            raise CoordinationDependencyError("all agents must finish before the task can close")
        status: TaskStatus = (
            "completed"
            if all(agent.status == "completed" for agent in current.agents)
            else "failed"
        )
        return await self._save(current, status=status)

    async def _current(self, task_id: str, expected_version: int) -> MultiAgentTask:
        _validate_id(task_id, "task_id")
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        task = await self.store.get(task_id)
        if task is None:
            raise CoordinationNotFoundError("coordinated task does not exist")
        if task.version != expected_version:
            raise CoordinationVersionConflict("task version does not match expected_version")
        return task

    async def _save(self, current: MultiAgentTask, **changes: Any) -> MultiAgentTask:
        updated = current.model_copy(
            update={
                **changes,
                "version": current.version + 1,
                "updated_at": max(time.time(), current.updated_at),
            }
        )
        updated = MultiAgentTask.model_validate(updated.model_dump(mode="python"))
        return await self.store.update(updated, expected_version=current.version)


def _require_participant(task: MultiAgentTask, agent_id: str) -> CoordinatedAgent:
    _validate_id(agent_id, "agent_id")
    for participant in task.agents:
        if participant.agent_id == agent_id:
            return participant
    raise CoordinationAuthorizationError("agent is not assigned to this task")


def _require_open_task(task: MultiAgentTask) -> None:
    if task.status != "running":
        raise CoordinationError("task is already terminal")


def _validate_task(task: MultiAgentTask) -> None:
    if task.updated_at < task.created_at:
        raise ValueError("updated_at must not precede created_at")
    try:
        Draft202012Validator.check_schema(task.state_schema)
        Draft202012Validator(task.state_schema, registry=Registry()).validate(task.shared_state)
    except SchemaError as exc:
        raise ValueError(f"state_schema is invalid: {exc.message}") from None
    except JSONValidationError as exc:
        raise ValueError(f"shared_state does not match state_schema: {exc.message}") from None
    except Unresolvable:
        raise ValueError("state_schema cannot resolve external references") from None
    _bounded_json(task.state_schema, "state_schema", MAX_COORDINATION_STATE_BYTES)
    _bounded_json(task.shared_state, "shared_state", MAX_COORDINATION_STATE_BYTES)
    agents_by_id = {agent.agent_id: agent for agent in task.agents}
    if len(agents_by_id) != len(task.agents):
        raise ValueError("agent IDs in a task must be unique")
    execution_ids = [agent.execution_id for agent in task.agents if agent.execution_id is not None]
    if len(execution_ids) != len(set(execution_ids)):
        raise ValueError("execution IDs in a task must be unique")
    for agent in task.agents:
        if agent.agent_id in agent.depends_on:
            raise ValueError("an agent cannot depend on itself")
        if any(dependency not in agents_by_id for dependency in agent.depends_on):
            raise ValueError("agent dependencies must name assigned participants")
        if len(agent.depends_on) != len(set(agent.depends_on)):
            raise ValueError("agent dependencies must be unique")
        if len(agent.writable_state_keys) != len(set(agent.writable_state_keys)):
            raise ValueError("writable state keys must be unique")
        schema_properties = task.state_schema.get("properties", {})
        if any(key not in schema_properties for key in agent.writable_state_keys):
            raise ValueError("writable state keys must name declared state properties")
        if agent.status == "pending" and any(
            value is not None
            for value in (agent.execution_id, agent.started_at, agent.completed_at)
        ):
            raise ValueError("pending agents must not have execution timestamps or IDs")
        if agent.status == "running" and (agent.execution_id is None or agent.started_at is None):
            raise ValueError("running agents require an execution ID and start time")
        if agent.status in ("completed", "failed") and (
            agent.execution_id is None or agent.started_at is None or agent.completed_at is None
        ):
            raise ValueError("finished agents require an execution ID and both timestamps")
        if agent.status == "blocked" and (
            agent.execution_id is not None
            or agent.started_at is not None
            or agent.completed_at is None
        ):
            raise ValueError("blocked agents require a completion time and no execution ID")
    if task.status == "completed" and (
        not task.agents or any(agent.status != "completed" for agent in task.agents)
    ):
        raise ValueError("completed tasks require every assigned agent to have completed")
    if task.status == "failed" and (
        not task.agents
        or any(agent.status in ("pending", "running") for agent in task.agents)
        or all(agent.status == "completed" for agent in task.agents)
    ):
        raise ValueError("failed tasks require terminal failed or blocked agent outcomes")
    _validate_dependency_graph(task.agents)
    _bounded_json(
        task.model_dump(mode="json"),
        "coordination record",
        MAX_COORDINATION_RECORD_BYTES,
    )


def _validate_dependency_graph(agents: Sequence[CoordinatedAgent]) -> None:
    by_id = {agent.agent_id: agent for agent in agents}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(agent_id: str) -> None:
        if agent_id in visiting:
            raise ValueError("agent dependency graph must be acyclic")
        if agent_id in visited:
            return
        visiting.add(agent_id)
        for dependency in by_id[agent_id].depends_on:
            visit(dependency)
        visiting.remove(agent_id)
        visited.add(agent_id)

    for agent_id in by_id:
        visit(agent_id)


def _block_dependents(
    agents: Sequence[CoordinatedAgent],
    failed_agent: CoordinatedAgent,
    failed_agent_id: str,
    completed_at: float,
) -> tuple[CoordinatedAgent, ...]:
    """Mark transitive dependents blocked when a required agent fails."""
    by_id = {agent.agent_id: agent for agent in agents}
    by_id[failed_agent_id] = failed_agent
    failed = {failed_agent_id}
    changed = True
    while changed:
        changed = False
        for agent in agents:
            candidate = by_id[agent.agent_id]
            if candidate.status == "pending" and any(
                dependency in failed for dependency in candidate.depends_on
            ):
                by_id[agent.agent_id] = agent.model_copy(
                    update={"status": "blocked", "completed_at": completed_at}
                )
                failed.add(candidate.agent_id)
                changed = True
    return tuple(by_id[agent.agent_id] for agent in agents)


def _validate_shared_state(schema: Mapping[str, Any], state: Mapping[str, Any]) -> None:
    _bounded_json(state, "shared_state", MAX_COORDINATION_STATE_BYTES)
    try:
        Draft202012Validator(schema, registry=Registry()).validate(dict(state))
    except JSONValidationError as exc:
        raise CoordinationStateError(
            f"shared state update does not match schema: {exc.message}"
        ) from None
    except Unresolvable:
        raise CoordinationStateError(
            "shared state schema cannot resolve external references"
        ) from None


def _bounded_json(value: Any, name: str, maximum: int) -> None:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise ValueError(f"{name} must contain finite JSON values") from None
    if len(encoded) > maximum:
        raise ValueError(f"{name} exceeds {maximum} bytes")


def _validated_ids(values: Sequence[str], name: str, *, maximum: int) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{name} must be a sequence of identifiers")
    if len(values) > maximum:
        raise ValueError(f"{name} cannot contain more than {maximum} identifiers")
    items = tuple(values)
    for item in items:
        _validate_id(item, name)
    if len(items) != len(set(items)):
        raise ValueError(f"{name} must contain unique identifiers")
    return items


def _validate_id(value: str, name: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ValueError(f"{name} must contain 1 through 128 characters")
    try:
        if len(value.encode("utf-8")) > 512:
            raise ValueError(f"{name} exceeds 512 UTF-8 bytes")
    except UnicodeEncodeError:
        raise ValueError(f"{name} must be valid UTF-8") from None
