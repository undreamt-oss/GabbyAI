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

"""Durable execution lifecycle, recovery, and side-effect replay contracts."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from gabby import (
    CheckpointStoreError,
    ExecutionAlreadyExistsError,
    ExecutionManager,
    ExecutionRecord,
    ExecutionRecoveryError,
    ExecutionStep,
    ExecutionStepConflict,
    ExecutionVersionConflict,
    SQLiteCheckpointStore,
    trace_scope,
)


@pytest.mark.parametrize(
    "path,timeout",
    [
        ("", 5.0),
        (":memory:", 5.0),
        ("executions.sqlite3", 0),
        ("executions.sqlite3", 31),
        ("executions.sqlite3", True),
        ("executions.sqlite3", float("inf")),
    ],
)
def test_sqlite_checkpoint_store_rejects_invalid_configuration(path: str, timeout: Any) -> None:
    with pytest.raises(ValueError):
        SQLiteCheckpointStore(path, busy_timeout_seconds=timeout)


@pytest.mark.asyncio
async def test_checkpoint_lifecycle_resumes_after_store_and_manager_restart(tmp_path: Path) -> None:
    database = tmp_path / "executions.sqlite3"
    manager = ExecutionManager(SQLiteCheckpointStore(database))
    created = await manager.create(
        execution_id="run-42",
        config_version="agent:7",
        task_ref="ticket:42",
        task_label="Resolve ticket",
        recovery_metadata={"cursor": "stage-1"},
    )
    progressed = await manager.update_progress(
        created.execution_id,
        expected_version=created.version,
        progress="Collecting account facts",
    )
    paused = await manager.pause(
        created.execution_id,
        expected_version=progressed.version,
        reason="approval",
        reference="approval:req-42",
    )

    restarted = ExecutionManager(SQLiteCheckpointStore(database))
    loaded = await restarted.get(created.execution_id)
    assert loaded == paused
    assert loaded is not None
    with pytest.raises(ExecutionRecoveryError, match="requires an approval"):
        await restarted.resume(
            created.execution_id,
            expected_version=loaded.version,
            config_version="agent:7",
        )

    approved = await restarted.resolve_pause(
        created.execution_id,
        expected_version=loaded.version,
        decision="approved",
    )
    with pytest.raises(ExecutionRecoveryError, match="configuration version"):
        await restarted.resume(
            created.execution_id,
            expected_version=approved.version,
            config_version="agent:8",
        )
    resumed = await restarted.resume(
        created.execution_id,
        expected_version=approved.version,
        config_version="agent:7",
    )

    assert resumed.status == "running"
    assert resumed.pause is None
    assert resumed.progress == "Collecting account facts"
    assert resumed.config_version == "agent:7"
    assert resumed.recovery_metadata == {"cursor": "stage-1"}


@pytest.mark.asyncio
async def test_uncertain_side_effect_requires_reconciliation_before_replay(
    tmp_path: Path,
) -> None:
    database = tmp_path / "side-effects.sqlite3"
    manager = ExecutionManager(SQLiteCheckpointStore(database))
    execution = await manager.create(config_version="agent:1", execution_id="side-effect")
    claimed = await manager.claim_step(
        execution.execution_id,
        expected_version=execution.version,
        step_id="send-payment",
        idempotency_key="payment:order-42",
    )

    # Simulate a worker failure after it claimed the operation but before saving a result.
    restarted = ExecutionManager(SQLiteCheckpointStore(database))
    loaded = await restarted.get(execution.execution_id)
    assert loaded is not None
    with pytest.raises(ExecutionStepConflict, match="running"):
        await restarted.claim_step(
            execution.execution_id,
            expected_version=loaded.version,
            step_id="send-payment",
            idempotency_key="payment:order-42",
        )

    authorized = await restarted.reconcile_step(
        execution.execution_id,
        expected_version=loaded.version,
        step_id="send-payment",
        completed=False,
        replay_authorized=True,
    )
    replay_claim = await restarted.claim_step(
        execution.execution_id,
        expected_version=authorized.version,
        step_id="send-payment",
        idempotency_key="payment:order-42",
    )
    completed = await restarted.complete_step(
        execution.execution_id,
        expected_version=replay_claim.version,
        step_id="send-payment",
        result_ref="payments:receipt-42",
    )

    assert claimed.steps[0].status == "running"
    assert completed.completed_steps[0].result_ref == "payments:receipt-42"
    assert completed.completed_steps[0].idempotency_key == "payment:order-42"


@pytest.mark.asyncio
async def test_reconciliation_can_record_an_external_operation_already_completed(
    tmp_path: Path,
) -> None:
    database = tmp_path / "reconcile.sqlite3"
    manager = ExecutionManager(SQLiteCheckpointStore(database))
    execution = await manager.create(config_version="agent:1")
    claimed = await manager.claim_step(
        execution.execution_id,
        expected_version=execution.version,
        step_id="send-email",
        idempotency_key="email:case-3",
    )
    uncertain = await manager.fail_step(
        execution.execution_id,
        expected_version=claimed.version,
        step_id="send-email",
        error_code="connection_lost",
    )
    with pytest.raises(ExecutionRecoveryError, match="reconciliation"):
        await manager.finish(
            execution.execution_id,
            expected_version=uncertain.version,
            status="completed",
        )

    reconciled = await manager.reconcile_step(
        execution.execution_id,
        expected_version=uncertain.version,
        step_id="send-email",
        completed=True,
        result={"delivered": True},
    )
    finished = await manager.finish(
        execution.execution_id,
        expected_version=reconciled.version,
        status="completed",
    )
    assert finished.status == "completed"
    assert finished.completed_steps[0].result == {"delivered": True}


@pytest.mark.asyncio
async def test_independent_worker_continues_from_durable_checkpoint_after_crash(
    tmp_path: Path,
) -> None:
    database = tmp_path / "worker-recovery.sqlite3"
    worker_a = ExecutionManager(SQLiteCheckpointStore(database))
    execution = await worker_a.create(
        execution_id="workflow-84",
        config_version="support-agent:12",
        task_ref="ticket:84",
        recovery_metadata={"next_step": "charge"},
    )

    charge_claim = await worker_a.claim_step(
        execution.execution_id,
        expected_version=execution.version,
        step_id="charge",
        idempotency_key="charge:ticket-84",
    )
    # The downstream charge succeeded, then worker A stopped before saving its result.
    external_results = {"charge:ticket-84": "payments:receipt-84"}

    # Worker B has a new manager instance and reads all continuation data from the store.
    worker_b = ExecutionManager(SQLiteCheckpointStore(database))
    recovered = await worker_b.get(execution.execution_id)
    assert recovered is not None
    assert recovered == charge_claim
    assert recovered.task_ref == "ticket:84"
    assert recovered.config_version == "support-agent:12"
    assert recovered.recovery_metadata == {"next_step": "charge"}
    with pytest.raises(ExecutionStepConflict, match="running"):
        await worker_b.claim_step(
            recovered.execution_id,
            expected_version=recovered.version,
            step_id="charge",
            idempotency_key="charge:ticket-84",
        )

    reconciled_charge = await worker_b.reconcile_step(
        recovered.execution_id,
        expected_version=recovered.version,
        step_id="charge",
        completed=True,
        result_ref=external_results["charge:ticket-84"],
    )
    progressed = await worker_b.update_progress(
        recovered.execution_id,
        expected_version=reconciled_charge.version,
        progress="Charge reconciled; shipping remains",
        recovery_metadata={"next_step": "ship"},
    )
    shipping_claim = await worker_b.claim_step(
        recovered.execution_id,
        expected_version=progressed.version,
        step_id="ship",
        idempotency_key="ship:ticket-84",
    )
    completed_shipping = await worker_b.complete_step(
        recovered.execution_id,
        expected_version=shipping_claim.version,
        step_id="ship",
        result_ref="shipping:label-84",
    )
    finished = await worker_b.finish(
        recovered.execution_id,
        expected_version=completed_shipping.version,
        status="completed",
    )

    assert finished.status == "completed"
    assert [step.step_id for step in finished.completed_steps] == ["charge", "ship"]
    assert finished.completed_steps[0].result_ref == "payments:receipt-84"
    assert finished.completed_steps[0].idempotency_key == "charge:ticket-84"
    assert finished.completed_steps[1].result_ref == "shipping:label-84"


@pytest.mark.asyncio
async def test_checkpoint_store_compare_and_swap_allows_one_concurrent_writer(
    tmp_path: Path,
) -> None:
    database = tmp_path / "concurrent.sqlite3"
    first = ExecutionManager(SQLiteCheckpointStore(database))
    second = ExecutionManager(SQLiteCheckpointStore(database))
    created = await first.create(config_version="agent:1", execution_id="shared")

    async def update(manager: ExecutionManager, value: str) -> str:
        try:
            await manager.update_progress(
                created.execution_id,
                expected_version=created.version,
                progress=value,
            )
        except ExecutionVersionConflict:
            return "conflict"
        return "updated"

    outcomes = await asyncio.gather(update(first, "worker-a"), update(second, "worker-b"))
    assert sorted(outcomes) == ["conflict", "updated"]
    stored = await first.get(created.execution_id)
    assert stored is not None
    assert stored.version == 2
    assert stored.progress in {"worker-a", "worker-b"}


@pytest.mark.asyncio
async def test_execution_create_rejects_duplicates_and_invalid_store_versions(
    tmp_path: Path,
) -> None:
    database = tmp_path / "validation.sqlite3"
    manager = ExecutionManager(SQLiteCheckpointStore(database))
    await manager.create(config_version="agent:1", execution_id="duplicate")
    with pytest.raises(ExecutionAlreadyExistsError):
        await manager.create(config_version="agent:1", execution_id="duplicate")

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("PRAGMA user_version = 3")
    assert await SQLiteCheckpointStore(database).get("duplicate") is not None

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "UPDATE gabby_execution_store_metadata SET schema_version = 2 WHERE id = 1"
        )
    with pytest.raises(CheckpointStoreError, match="newer"):
        await SQLiteCheckpointStore(database).get("duplicate")


@pytest.mark.asyncio
async def test_pause_rejection_is_terminal_and_stale_versions_fail(tmp_path: Path) -> None:
    manager = ExecutionManager(SQLiteCheckpointStore(tmp_path / "pause.sqlite3"))
    created = await manager.create(config_version="agent:1")
    paused = await manager.pause(
        created.execution_id,
        expected_version=created.version,
        reason="escalation",
        reference="escalation:security-review",
    )
    with pytest.raises(ExecutionVersionConflict):
        await manager.resolve_pause(
            created.execution_id,
            expected_version=created.version,
            decision="approved",
        )
    rejected = await manager.resolve_pause(
        created.execution_id,
        expected_version=paused.version,
        decision="rejected",
    )
    with pytest.raises(ExecutionRecoveryError, match="cannot resume"):
        await manager.resume(
            created.execution_id,
            expected_version=rejected.version,
            config_version="agent:1",
        )


@pytest.mark.asyncio
async def test_checkpoint_lifecycle_events_share_host_trace_scope_without_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RecordingTracer:
        def __init__(self) -> None:
            self.events: list[tuple[str, str, Any]] = []

        async def on_event(self, *, trace_id: str, agent_name: str, event: Any) -> None:
            self.events.append((trace_id, agent_name, event))

    class MemoryStore:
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

    tracer = RecordingTracer()
    manager = ExecutionManager(MemoryStore(), tracer=tracer)

    with trace_scope("host-workflow-43", agent_name="support-host"):
        created = await manager.create(
            execution_id="private-execution-id",
            config_version="support-agent:12",
            task_ref="private-task-ref",
            task_label="private task label",
        )
        updated = await manager.update_progress(
            created.execution_id,
            expected_version=created.version,
            progress="private progress text",
        )
        paused = await manager.pause(
            created.execution_id,
            expected_version=updated.version,
            reason="approval",
            reference="private-approval-ref",
        )
        resolved = await manager.resolve_pause(
            created.execution_id,
            expected_version=paused.version,
            decision="approved",
        )
        resumed = await manager.resume(
            created.execution_id,
            expected_version=resolved.version,
            config_version="support-agent:12",
        )
        claimed = await manager.claim_step(
            created.execution_id,
            expected_version=resumed.version,
            step_id="private-step-id",
            idempotency_key="private-idempotency-key",
        )
        completed = await manager.complete_step(
            created.execution_id,
            expected_version=claimed.version,
            step_id="private-step-id",
            result={"secret": "private result payload"},
            result_ref="private-result-reference",
        )
        finished = await manager.finish(
            created.execution_id,
            expected_version=completed.version,
            status="completed",
        )

        second = await manager.create(config_version="support-agent:12")
        second_claimed = await manager.claim_step(
            second.execution_id,
            expected_version=second.version,
            step_id="uncertain-step",
            idempotency_key="uncertain-key",
        )
        failed = await manager.fail_step(
            second.execution_id,
            expected_version=second_claimed.version,
            step_id="uncertain-step",
            error_code="private-error-code",
        )
        reconciled = await manager.reconcile_step(
            second.execution_id,
            expected_version=failed.version,
            step_id="uncertain-step",
            completed=True,
            result={"private": "reconciled payload"},
        )
        await manager.finish(
            second.execution_id,
            expected_version=reconciled.version,
            status="completed",
        )

    assert [event.kind for _, _, event in tracer.events] == [
        "execution_started",
        "execution_progress_updated",
        "execution_paused",
        "execution_pause_resolved",
        "execution_resumed",
        "execution_step_claimed",
        "execution_step_completed",
        "execution_finished",
        "execution_started",
        "execution_step_claimed",
        "execution_step_failed",
        "execution_step_reconciled",
        "execution_finished",
    ]
    assert {trace_id for trace_id, _, _ in tracer.events} == {"host-workflow-43"}
    assert {agent_name for _, agent_name, _ in tracer.events} == {"support-host"}
    exported = str([event.details for _, _, event in tracer.events])
    for private_value in (
        "private-execution-id",
        "private-task-ref",
        "private task label",
        "private progress text",
        "private-approval-ref",
        "private-step-id",
        "private-idempotency-key",
        "private result payload",
        "private-result-reference",
        "private-error-code",
        "reconciled payload",
    ):
        assert private_value not in exported
    assert finished.status == "completed"

    class BrokenTracer:
        async def on_event(self, **_: Any) -> None:
            raise OSError("private telemetry endpoint detail")

    fail_open_manager = ExecutionManager(MemoryStore(), tracer=BrokenTracer())
    with trace_scope("host-workflow-45"):
        persisted = await fail_open_manager.create(config_version="support-agent:12")
    assert await fail_open_manager.get(persisted.execution_id) == persisted

    class CancelledTracer:
        async def on_event(self, **_: Any) -> None:
            raise asyncio.CancelledError

    cancelled_export_manager = ExecutionManager(MemoryStore(), tracer=CancelledTracer())
    with trace_scope("host-workflow-46"):
        persisted = await cancelled_export_manager.create(config_version="support-agent:12")
    assert await cancelled_export_manager.get(persisted.execution_id) == persisted

    monkeypatch.setattr("gabby.tracing._TRACE_EXPORT_TIMEOUT_SECONDS", 0.001)

    class SlowTracer:
        async def on_event(self, **_: Any) -> None:
            await asyncio.sleep(1)

    timed_out_manager = ExecutionManager(MemoryStore(), tracer=SlowTracer())
    with trace_scope("host-workflow-47"):
        persisted = await timed_out_manager.create(config_version="support-agent:12")
    assert await timed_out_manager.get(persisted.execution_id) == persisted


def test_execution_record_bounds_state_and_rejects_duplicate_step_ids() -> None:
    record: dict[str, Any] = {
        "execution_id": "bounded",
        "version": 1,
        "status": "running",
        "created_at": 1.0,
        "updated_at": 1.0,
        "config_version": "agent:1",
    }
    with pytest.raises(ValidationError, match="unique"):
        step = ExecutionStep(step_id="one", idempotency_key="key", status="running")
        ExecutionRecord.model_validate({**record, "steps": (step, step)})

    with pytest.raises(ValidationError):
        ExecutionRecord.model_validate({**record, "recovery_metadata": {"state": "x" * 262_145}})
