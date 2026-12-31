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

"""Optional session lifecycle, bounds, persistence, and concurrency contracts."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import ValidationError

from gabby import (
    SessionAlreadyExistsError,
    SessionManager,
    SessionMessage,
    SessionNotFoundError,
    SessionRecord,
    SessionTurn,
    SessionVersionConflict,
    SQLiteSessionStore,
    trace_scope,
)


@pytest.mark.parametrize(
    "path,timeout",
    [
        ("", 5.0),
        (":memory:", 5.0),
        ("sessions.sqlite3", 0),
        ("sessions.sqlite3", 31),
        ("sessions.sqlite3", True),
        ("sessions.sqlite3", float("nan")),
    ],
)
def test_sqlite_session_store_rejects_invalid_configuration(path: str, timeout: Any) -> None:
    with pytest.raises(ValueError):
        SQLiteSessionStore(path, busy_timeout_seconds=timeout)


@pytest.mark.asyncio
async def test_sqlite_session_store_reports_corrupt_payload_and_missing_versioned_rows(
    tmp_path: Any,
) -> None:
    import sqlite3
    from contextlib import closing

    from gabby.sessions import SessionNotFoundError, SessionStoreError

    database = tmp_path / "invalid-session.sqlite3"
    store = SQLiteSessionStore(database)
    record = await SessionManager(store).create(session_id="corrupt")

    def corrupt_payload() -> None:
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "UPDATE gabby_sessions SET payload = ? WHERE session_id = ?", ("{bad", "corrupt")
            )

    await asyncio.to_thread(corrupt_payload)
    with pytest.raises(SessionStoreError, match="invalid"):
        await store.get("corrupt")
    with pytest.raises(SessionNotFoundError):
        await store.delete("missing", expected_version=1)
    with pytest.raises(SessionNotFoundError):
        await store.update(
            record.model_copy(update={"session_id": "missing", "version": 2}),
            expected_version=1,
        )


@pytest.mark.asyncio
async def test_session_lifecycle_persists_bounded_history_and_state(tmp_path: Any) -> None:
    database = tmp_path / "sessions.sqlite3"
    store = SQLiteSessionStore(database)
    manager = SessionManager(store, max_turns=3)
    created = await manager.create(
        session_id="support-42",
        metadata={"channel": "web"},
        state={"step": "collect-details"},
        pinned_persona_ref="persona:v3",
        pinned_context_refs=("policy:refunds",),
    )
    updated = await manager.append_turn(
        created.session_id,
        (
            SessionMessage(role="user", content="I need a refund."),
            SessionMessage(role="assistant", content="When was the purchase?"),
        ),
        expected_version=created.version,
    )
    updated = await manager.append_turn(
        created.session_id,
        (
            SessionMessage(role="user", content="Last week."),
            SessionMessage(role="assistant", content="I will check the policy."),
        ),
        expected_version=updated.version,
    )
    updated = await manager.append_turn(
        created.session_id,
        (
            SessionMessage(role="user", content="Any update?"),
            SessionMessage(role="assistant", content="I am checking."),
        ),
        expected_version=updated.version,
    )
    updated = await manager.append_turn(
        created.session_id,
        (
            SessionMessage(role="user", content="Thanks."),
            SessionMessage(role="assistant", content="You are welcome."),
        ),
        expected_version=updated.version,
    )

    reopened = SessionManager(SQLiteSessionStore(database), max_turns=3)
    loaded = await reopened.get(created.session_id)

    assert updated.version == 5
    assert loaded is not None
    assert loaded.version == 5
    assert [[message.content for message in turn.messages] for turn in loaded.turns] == [
        ["Last week.", "I will check the policy."],
        ["Any update?", "I am checking."],
        ["Thanks.", "You are welcome."],
    ]
    assert loaded.metadata == {"channel": "web"}
    assert loaded.state == {"step": "collect-details"}
    assert loaded.pinned_persona_ref == "persona:v3"
    assert loaded.pinned_context_refs == ("policy:refunds",)


@pytest.mark.asyncio
async def test_session_updates_use_optimistic_versions_and_allow_field_replacement(
    tmp_path: Any,
) -> None:
    manager = SessionManager(SQLiteSessionStore(tmp_path / "versions.sqlite3"))
    created = await manager.create(session_id="versioned")
    first = await manager.update(
        created.session_id,
        expected_version=created.version,
        metadata={"source": "web"},
        state={"count": 1},
        pinned_persona_ref=None,
        pinned_context_refs=(),
    )

    with pytest.raises(SessionVersionConflict):
        await manager.append_turn(
            created.session_id,
            (SessionMessage(role="user", content="stale"),),
            expected_version=created.version,
        )
    assert first.version == 2
    assert first.metadata == {"source": "web"}
    assert first.state == {"count": 1}


@pytest.mark.asyncio
async def test_concurrent_session_updates_allow_only_one_writer(tmp_path: Any) -> None:
    database = tmp_path / "concurrent.sqlite3"
    first_manager = SessionManager(SQLiteSessionStore(database))
    second_manager = SessionManager(SQLiteSessionStore(database))
    created = await first_manager.create(session_id="shared")

    async def append(manager: SessionManager, content: str) -> str:
        try:
            await manager.append_turn(
                created.session_id,
                (SessionMessage(role="user", content=content),),
                expected_version=created.version,
            )
        except SessionVersionConflict:
            return "conflict"
        return "updated"

    outcomes = await asyncio.gather(
        append(first_manager, "first"),
        append(second_manager, "second"),
    )

    assert sorted(outcomes) == ["conflict", "updated"]
    stored = await first_manager.get(created.session_id)
    assert stored is not None
    assert stored.version == 2
    assert len(stored.turns) == 1


@pytest.mark.asyncio
async def test_session_create_and_delete_enforce_lifecycle_versions(tmp_path: Any) -> None:
    manager = SessionManager(SQLiteSessionStore(tmp_path / "lifecycle.sqlite3"))
    created = await manager.create(session_id="delete-me")
    with pytest.raises(SessionAlreadyExistsError):
        await manager.create(session_id="delete-me")
    with pytest.raises(SessionVersionConflict):
        await manager.delete(created.session_id, expected_version=2)

    await manager.delete(created.session_id, expected_version=created.version)
    assert await manager.get(created.session_id) is None
    with pytest.raises(SessionNotFoundError):
        await manager.delete(created.session_id, expected_version=created.version)


@pytest.mark.asyncio
async def test_session_lifecycle_events_use_trace_scope_without_session_content() -> None:
    class RecordingTracer:
        def __init__(self) -> None:
            self.events: list[tuple[str, str, Any]] = []

        async def on_event(self, *, trace_id: str, agent_name: str, event: Any) -> None:
            self.events.append((trace_id, agent_name, event))

    class MemoryStore:
        def __init__(self) -> None:
            self.records: dict[str, SessionRecord] = {}

        async def create(self, record: SessionRecord) -> SessionRecord:
            self.records[record.session_id] = record
            return record

        async def get(self, session_id: str) -> SessionRecord | None:
            return self.records.get(session_id)

        async def update(self, record: SessionRecord, *, expected_version: int) -> SessionRecord:
            assert self.records[record.session_id].version == expected_version
            self.records[record.session_id] = record
            return record

        async def delete(self, session_id: str, *, expected_version: int) -> None:
            assert self.records[session_id].version == expected_version
            del self.records[session_id]

    tracer = RecordingTracer()
    manager = SessionManager(MemoryStore(), tracer=tracer)

    with trace_scope("host-workflow-42", agent_name="support-host"):
        created = await manager.create(
            session_id="private-session-id",
            metadata={"contact": "private@example.test"},
        )
        updated = await manager.append_turn(
            created.session_id,
            (SessionMessage(role="user", content="private message body"),),
            expected_version=created.version,
        )
        await manager.delete(created.session_id, expected_version=updated.version)

    assert [event.kind for _, _, event in tracer.events] == [
        "session_created",
        "session_updated",
        "session_deleted",
    ]
    assert {trace_id for trace_id, _, _ in tracer.events} == {"host-workflow-42"}
    assert {agent_name for _, agent_name, _ in tracer.events} == {"support-host"}
    exported = str([event.details for _, _, event in tracer.events])
    assert "private-session-id" not in exported
    assert "private@example.test" not in exported
    assert "private message body" not in exported


@pytest.mark.parametrize(
    "value",
    [
        {"role": "system", "content": "do not persist prompts"},
        {"role": "tool", "content": "result"},
        {"role": "assistant", "content": "called tool", "tool_name": "lookup"},
    ],
)
def test_session_messages_reject_invalid_roles_or_tool_associations(value: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        SessionMessage.model_validate(value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"version": 0},
        {"updated_at": 1.0, "created_at": 2.0},
        {"state": {"not_json": object()}},
        {
            "turns": tuple(
                SessionTurn(messages=(SessionMessage(role="user", content="x"),))
                for _ in range(1_001)
            )
        },
        {
            "turns": tuple(
                SessionTurn(
                    messages=tuple(SessionMessage(role="user", content="x") for _ in range(100))
                )
                for _ in range(11)
            )
        },
        {
            "turns": (
                SessionTurn(
                    messages=tuple(
                        SessionMessage(role="user", content="x" * 65_536) for _ in range(17)
                    )
                ),
            )
        },
    ],
)
def test_session_records_reject_invalid_or_unbounded_values(kwargs: dict[str, Any]) -> None:
    values: dict[str, Any] = {
        "session_id": "bounded",
        "version": 1,
        "created_at": 1.0,
        "updated_at": 1.0,
    }
    values.update(kwargs)
    with pytest.raises(ValidationError):
        SessionRecord.model_validate(values)


def test_session_manager_validates_history_window() -> None:
    class Store:
        async def create(self, record: SessionRecord) -> SessionRecord:
            return record

        async def get(self, session_id: str) -> SessionRecord | None:
            return None

        async def update(self, record: SessionRecord, *, expected_version: int) -> SessionRecord:
            return record

        async def delete(self, session_id: str, *, expected_version: int) -> None:
            return None

    with pytest.raises(ValueError, match="max_turns"):
        SessionManager(Store(), max_turns=0)
