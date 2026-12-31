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

"""Optional durable execution records and checkpoint lifecycle coordination."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Annotated, Any, Literal, Protocol
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
)

from .tracing import Tracer, _emit_lifecycle_event

MAX_EXECUTION_STEPS = 500
MAX_EXECUTION_RECORD_BYTES = 1_048_576
MAX_EXECUTION_JSON_BYTES = 262_144

_Identifier = Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]
_Reference = Annotated[StrictStr, StringConstraints(min_length=1, max_length=1_024)]
_JsonObject = dict[str, Any]

ExecutionStatus = Literal["running", "paused", "interrupted", "completed", "failed", "cancelled"]
PauseReason = Literal["approval", "escalation", "interruption"]
PauseDecision = Literal["pending", "approved", "rejected", "resolved"]
StepStatus = Literal["running", "completed", "failed", "uncertain"]


class ExecutionError(ValueError):
    """Base error for invalid or unavailable execution operations."""


class ExecutionAlreadyExistsError(ExecutionError):
    """An execution with the requested identifier already exists."""


class ExecutionNotFoundError(ExecutionError):
    """The requested execution does not exist."""


class ExecutionVersionConflict(ExecutionError):
    """The execution changed after the caller read its version."""


class CheckpointStoreError(ExecutionError):
    """A checkpoint persistence operation failed."""


class ExecutionRecoveryError(ExecutionError):
    """The stored execution cannot safely resume in its current state."""


class ExecutionStepConflict(ExecutionRecoveryError):
    """A step has already started, completed, or otherwise needs reconciliation."""


class ExecutionPause(BaseModel):
    """A persisted approval, escalation, or interruption that gates resumption."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: PauseReason
    reference: _Reference | None = None
    decision: PauseDecision = "pending"
    created_at: FiniteFloat = Field(default_factory=time.time, ge=0)
    resolved_at: FiniteFloat | None = Field(default=None, ge=0)


class ExecutionStep(BaseModel):
    """Progress record for one idempotently identified operation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: _Identifier
    idempotency_key: _Identifier
    status: StepStatus
    result: _JsonObject | None = None
    result_ref: _Reference | None = None
    error_code: Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)] | None = None
    started_at: FiniteFloat = Field(default_factory=time.time, ge=0)
    completed_at: FiniteFloat | None = Field(default=None, ge=0)


class ExecutionRecord(BaseModel):
    """Bounded, versioned execution state that can be loaded by another worker."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_id: _Identifier = Field(default_factory=lambda: str(uuid4()))
    version: StrictInt = Field(ge=1)
    status: ExecutionStatus
    created_at: FiniteFloat = Field(ge=0)
    updated_at: FiniteFloat = Field(ge=0)
    config_version: _Identifier
    task_ref: _Reference | None = None
    task_label: Annotated[StrictStr, StringConstraints(max_length=2_048)] | None = None
    progress: Annotated[StrictStr, StringConstraints(max_length=2_048)] | None = None
    pause: ExecutionPause | None = None
    steps: tuple[ExecutionStep, ...] = Field(default=(), max_length=MAX_EXECUTION_STEPS)
    recovery_metadata: _JsonObject = Field(default_factory=dict, max_length=128)

    @property
    def completed_steps(self) -> tuple[ExecutionStep, ...]:
        """Return completed steps without exposing mutable execution state."""
        return tuple(step for step in self.steps if step.status == "completed")

    def model_post_init(self, __context: Any) -> None:
        """Enforce unique step IDs and serialized record bounds after Pydantic validation."""
        ids = [step.step_id for step in self.steps]
        if len(ids) != len(set(ids)):
            raise ValueError("execution step IDs must be unique")
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        _bounded_json(self.recovery_metadata, "recovery_metadata")
        _bounded_json(self.model_dump(mode="json"), "execution record", MAX_EXECUTION_RECORD_BYTES)


class CheckpointStore(Protocol):
    """Persistence contract for independently versioned, resumable execution state."""

    async def create(self, record: ExecutionRecord) -> ExecutionRecord:
        """Create a new version-one execution record."""
        ...

    async def get(self, execution_id: str) -> ExecutionRecord | None:
        """Load a validated execution snapshot."""
        ...

    async def update(self, record: ExecutionRecord, *, expected_version: int) -> ExecutionRecord:
        """Atomically replace a record when its current version matches."""
        ...


class ExecutionManager:
    """Coordinate execution state without retaining worker-local lifecycle data."""

    def __init__(self, store: CheckpointStore, *, tracer: Tracer | None = None) -> None:
        self.store = store
        self.tracer = tracer

    async def create(
        self,
        *,
        config_version: str,
        execution_id: str | None = None,
        task_ref: str | None = None,
        task_label: str | None = None,
        recovery_metadata: Mapping[str, Any] | None = None,
    ) -> ExecutionRecord:
        """Create an execution with the stable configuration identity required for recovery."""
        if recovery_metadata is not None and not isinstance(recovery_metadata, Mapping):
            raise TypeError("recovery_metadata must be a mapping")
        now = time.time()
        record = ExecutionRecord(
            execution_id=execution_id if execution_id is not None else str(uuid4()),
            version=1,
            status="running",
            created_at=now,
            updated_at=now,
            config_version=config_version,
            task_ref=task_ref,
            task_label=task_label,
            recovery_metadata=dict(recovery_metadata or {}),
        )
        created = await self.store.create(record)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_started",
            details={"version": created.version, "status": created.status},
        )
        return created

    async def get(self, execution_id: str) -> ExecutionRecord | None:
        """Read an execution snapshot from the configured store."""
        _validate_identifier(execution_id, "execution_id")
        return await self.store.get(execution_id)

    async def update_progress(
        self,
        execution_id: str,
        *,
        expected_version: int,
        progress: str,
        recovery_metadata: Mapping[str, Any] | None = None,
    ) -> ExecutionRecord:
        """Record bounded progress using optimistic concurrency."""
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        changes: dict[str, Any] = {"progress": progress}
        if recovery_metadata is not None:
            if not isinstance(recovery_metadata, Mapping):
                raise TypeError("recovery_metadata must be a mapping")
            changes["recovery_metadata"] = dict(recovery_metadata)
        updated = await self._save(current, **changes)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_progress_updated",
            details={"version": updated.version, "status": updated.status},
        )
        return updated

    async def pause(
        self,
        execution_id: str,
        *,
        expected_version: int,
        reason: PauseReason,
        reference: str | None = None,
        recovery_metadata: Mapping[str, Any] | None = None,
    ) -> ExecutionRecord:
        """Persist a pending approval/escalation or interruption before releasing a worker."""
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        if recovery_metadata is not None and not isinstance(recovery_metadata, Mapping):
            raise TypeError("recovery_metadata must be a mapping")
        state: ExecutionStatus = "interrupted" if reason == "interruption" else "paused"
        changes: dict[str, Any] = {
            "status": state,
            "pause": ExecutionPause(reason=reason, reference=reference),
        }
        if recovery_metadata is not None:
            changes["recovery_metadata"] = dict(recovery_metadata)
        paused = await self._save(current, **changes)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_paused",
            details={"version": paused.version, "status": paused.status, "reason": reason},
        )
        return paused

    async def resolve_pause(
        self,
        execution_id: str,
        *,
        expected_version: int,
        decision: Literal["approved", "rejected", "resolved"],
    ) -> ExecutionRecord:
        """Record an external approval or escalation decision before a worker resumes."""
        current = await self._current(execution_id, expected_version)
        if current.status not in ("paused", "interrupted") or current.pause is None:
            raise ExecutionRecoveryError("execution has no pending pause")
        if current.pause.decision != "pending":
            raise ExecutionRecoveryError("execution pause has already been resolved")
        pause = current.pause.model_copy(
            update={"decision": decision, "resolved_at": max(time.time(), current.pause.created_at)}
        )
        status: ExecutionStatus = "failed" if decision == "rejected" else current.status
        resolved = await self._save(current, pause=pause, status=status)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_pause_resolved",
            details={"version": resolved.version, "status": resolved.status, "decision": decision},
        )
        return resolved

    async def resume(
        self,
        execution_id: str,
        *,
        expected_version: int,
        config_version: str,
    ) -> ExecutionRecord:
        """Validate pause and config state, then return a durable running snapshot."""
        current = await self._current(execution_id, expected_version)
        if current.config_version != config_version:
            raise ExecutionRecoveryError("configuration version does not match checkpoint")
        if current.pause is not None and current.pause.decision == "rejected":
            raise ExecutionRecoveryError("a rejected execution cannot resume")
        if current.status not in ("paused", "interrupted"):
            raise ExecutionRecoveryError("only paused or interrupted executions can resume")
        if current.pause is None:
            raise ExecutionRecoveryError("execution checkpoint has no pause record")
        if current.pause.decision == "pending":
            raise ExecutionRecoveryError("execution pause requires an approval or resolution")
        resumed = await self._save(current, status="running", pause=None)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_resumed",
            details={"version": resumed.version, "status": resumed.status},
        )
        return resumed

    async def claim_step(
        self,
        execution_id: str,
        *,
        expected_version: int,
        step_id: str,
        idempotency_key: str,
    ) -> ExecutionRecord:
        """Durably claim a step before performing its side effect.

        A step left running by a worker failure is deliberately not invoked again by this method.
        The host must reconcile the external effect or explicitly authorize replay using the same
        idempotency key in its downstream operation.
        """
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        _validate_identifier(step_id, "step_id")
        _validate_identifier(idempotency_key, "idempotency_key")
        existing = next((step for step in current.steps if step.step_id == step_id), None)
        if existing is not None and not (
            existing.status == "failed"
            and existing.error_code == "replay_authorized"
            and existing.idempotency_key == idempotency_key
        ):
            raise ExecutionStepConflict(
                f"step {step_id!r} is {existing.status}; reconcile it before invoking again"
            )
        if existing is None and len(current.steps) >= MAX_EXECUTION_STEPS:
            raise ExecutionError(f"execution cannot contain more than {MAX_EXECUTION_STEPS} steps")
        step = ExecutionStep(step_id=step_id, idempotency_key=idempotency_key, status="running")
        if existing is None:
            steps = (*current.steps, step)
        else:
            steps = tuple(step if item.step_id == step_id else item for item in current.steps)
        claimed = await self._save(current, steps=steps)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_step_claimed",
            details={"version": claimed.version, "step_count": len(claimed.steps)},
        )
        return claimed

    async def complete_step(
        self,
        execution_id: str,
        *,
        expected_version: int,
        step_id: str,
        result: Mapping[str, Any] | None = None,
        result_ref: str | None = None,
    ) -> ExecutionRecord:
        """Persist a bounded validated result or host reference for a claimed step."""
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        if result is not None and not isinstance(result, Mapping):
            raise TypeError("result must be a mapping")
        step = _find_step(current, step_id)
        if step.status != "running":
            raise ExecutionStepConflict("only a running step can be completed")
        updated = step.model_copy(
            update={
                "status": "completed",
                "result": None if result is None else dict(result),
                "result_ref": result_ref,
                "completed_at": max(time.time(), step.started_at),
            }
        )
        steps = tuple(updated if item.step_id == step_id else item for item in current.steps)
        completed = await self._save(current, steps=steps)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_step_completed",
            details={"version": completed.version, "step_count": len(completed.steps)},
        )
        return completed

    async def fail_step(
        self,
        execution_id: str,
        *,
        expected_version: int,
        step_id: str,
        error_code: str,
        outcome_uncertain: bool = True,
    ) -> ExecutionRecord:
        """Record a failed step, defaulting to an uncertain outcome that cannot be replayed."""
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        step = _find_step(current, step_id)
        if step.status != "running":
            raise ExecutionStepConflict("only a running step can be failed")
        updated = step.model_copy(
            update={
                "status": "uncertain" if outcome_uncertain else "failed",
                "error_code": error_code,
                "completed_at": max(time.time(), step.started_at),
            }
        )
        steps = tuple(updated if item.step_id == step_id else item for item in current.steps)
        failed = await self._save(current, steps=steps)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_step_failed",
            details={"version": failed.version, "step_count": len(failed.steps)},
        )
        return failed

    async def reconcile_step(
        self,
        execution_id: str,
        *,
        expected_version: int,
        step_id: str,
        completed: bool,
        result: Mapping[str, Any] | None = None,
        result_ref: str | None = None,
        replay_authorized: bool = False,
    ) -> ExecutionRecord:
        """Resolve an uncertain side effect from host evidence before recovery continues.

        Set ``completed`` when reconciliation found the effect already happened. Set
        ``replay_authorized`` only after the host verified that replaying this step with its stored
        idempotency key is safe. An uncertain side effect is never retried by default.
        """
        current = await self._current(execution_id, expected_version)
        if current.status not in ("paused", "interrupted", "running"):
            raise ExecutionRecoveryError("execution is not recoverable")
        step = _find_step(current, step_id)
        if step.status not in ("running", "uncertain"):
            raise ExecutionStepConflict("only an uncertain step can be reconciled")
        if completed:
            if result is not None and not isinstance(result, Mapping):
                raise TypeError("result must be a mapping")
            updated = step.model_copy(
                update={
                    "status": "completed",
                    "result": None if result is None else dict(result),
                    "result_ref": result_ref,
                    "error_code": None,
                    "completed_at": max(time.time(), step.started_at),
                }
            )
        else:
            if not replay_authorized:
                raise ExecutionRecoveryError(
                    "step replay requires explicit host authorization after reconciliation"
                )
            updated = step.model_copy(
                update={
                    "status": "failed",
                    "error_code": "replay_authorized",
                    "completed_at": max(time.time(), step.started_at),
                }
            )
        steps = tuple(updated if item.step_id == step_id else item for item in current.steps)
        reconciled = await self._save(current, steps=steps)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_step_reconciled",
            details={"version": reconciled.version, "step_count": len(reconciled.steps)},
        )
        return reconciled

    async def finish(
        self,
        execution_id: str,
        *,
        expected_version: int,
        status: Literal["completed", "failed", "cancelled"],
        progress: str | None = None,
    ) -> ExecutionRecord:
        """Record a terminal execution state."""
        current = await self._current(execution_id, expected_version)
        _require_active(current)
        if any(step.status in ("running", "uncertain") for step in current.steps):
            raise ExecutionRecoveryError(
                "execution has a side-effect step requiring reconciliation"
            )
        finished = await self._save(current, status=status, progress=progress, pause=None)
        await _emit_lifecycle_event(
            self.tracer,
            kind="execution_finished",
            details={"version": finished.version, "status": finished.status},
        )
        return finished

    async def _current(self, execution_id: str, expected_version: int) -> ExecutionRecord:
        _validate_identifier(execution_id, "execution_id")
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        current = await self.store.get(execution_id)
        if current is None:
            raise ExecutionNotFoundError("execution does not exist")
        if current.version != expected_version:
            raise ExecutionVersionConflict("execution version does not match expected_version")
        return current

    async def _save(self, current: ExecutionRecord, **changes: Any) -> ExecutionRecord:
        updated = current.model_copy(
            update={
                **changes,
                "version": current.version + 1,
                "updated_at": max(time.time(), current.updated_at),
            }
        )
        updated = ExecutionRecord.model_validate(updated.model_dump(mode="python"))
        return await self.store.update(updated, expected_version=current.version)


def _find_step(record: ExecutionRecord, step_id: str) -> ExecutionStep:
    _validate_identifier(step_id, "step_id")
    for step in record.steps:
        if step.step_id == step_id:
            return step
    raise ExecutionRecoveryError(f"execution step {step_id!r} does not exist")


def _require_active(record: ExecutionRecord) -> None:
    if record.status != "running":
        raise ExecutionRecoveryError("execution is not running")


def _validate_identifier(value: str, name: str) -> None:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ValueError(f"{name} must contain 1 through 128 characters")
    try:
        if len(value.encode("utf-8")) > 512:
            raise ValueError(f"{name} exceeds 512 UTF-8 bytes")
    except UnicodeEncodeError:
        raise ValueError(f"{name} must be valid UTF-8") from None


def _bounded_json(value: Any, name: str, maximum: int = MAX_EXECUTION_JSON_BYTES) -> None:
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
