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

"""Optional bounded session records and host-adaptable persistence contracts."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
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
    model_validator,
)

from .tracing import Tracer, _emit_lifecycle_event

MAX_SESSION_TURNS = 1_000
MAX_SESSION_TURN_MESSAGES = 100
MAX_SESSION_UPDATE_TURNS = 100
MAX_SESSION_RECORD_MESSAGES = 1_000
MAX_SESSION_CONTEXT_REFS = 100
MAX_SESSION_RECORD_BYTES = 1_048_576

_SessionId = Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]
_SessionReference = Annotated[StrictStr, StringConstraints(min_length=1, max_length=1_024)]
_JsonObject = dict[str, Any]
_UNSET = object()


class SessionError(ValueError):
    """Base error for invalid or unavailable session operations."""


class SessionNotFoundError(SessionError):
    """The requested session does not exist."""


class SessionAlreadyExistsError(SessionError):
    """A session with the requested identifier already exists."""


class SessionVersionConflict(SessionError):
    """A session changed after the caller read its version."""


class SessionStoreError(SessionError):
    """A session persistence operation failed."""


class SessionMessage(BaseModel):
    """One bounded, explicitly associated message in a session history."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: Literal["user", "assistant", "tool"]
    content: Annotated[StrictStr, StringConstraints(min_length=1, max_length=65_536)]
    created_at: FiniteFloat = Field(default_factory=time.time, ge=0)
    tool_name: Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)] | None = None

    @model_validator(mode="after")
    def validate_tool_name(self) -> SessionMessage:
        """Require tool names only on messages emitted by tools."""
        if (self.role == "tool") != (self.tool_name is not None):
            raise ValueError("tool messages require a tool_name; other roles must omit it")
        return self


class SessionTurn(BaseModel):
    """One atomically associated bounded group of messages in a conversation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)] = Field(
        default_factory=lambda: str(uuid4())
    )
    created_at: FiniteFloat = Field(default_factory=time.time, ge=0)
    messages: tuple[SessionMessage, ...] = Field(min_length=1, max_length=MAX_SESSION_TURN_MESSAGES)


class SessionRecord(BaseModel):
    """Versioned session data; caller identity and retention remain host concerns."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: _SessionId
    version: StrictInt = Field(ge=1)
    created_at: FiniteFloat = Field(ge=0)
    updated_at: FiniteFloat = Field(ge=0)
    turns: tuple[SessionTurn, ...] = Field(default=(), max_length=MAX_SESSION_TURNS)
    metadata: _JsonObject = Field(default_factory=dict, max_length=128)
    state: _JsonObject = Field(default_factory=dict, max_length=128)
    pinned_persona_ref: _SessionReference | None = None
    pinned_context_refs: tuple[_SessionReference, ...] = Field(
        default=(), max_length=MAX_SESSION_CONTEXT_REFS
    )

    @model_validator(mode="after")
    def validate_record(self) -> SessionRecord:
        """Enforce timestamp ordering and the serialized record byte limit."""
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        turn_ids = [turn.turn_id for turn in self.turns]
        if len(turn_ids) != len(set(turn_ids)):
            raise ValueError("session turn IDs must be unique")
        if sum(len(turn.messages) for turn in self.turns) > MAX_SESSION_RECORD_MESSAGES:
            raise ValueError("session history exceeds its total message limit")
        try:
            encoded = json.dumps(
                self.model_dump(mode="json"),
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
            raise ValueError("session fields must contain finite JSON values") from None
        if len(encoded) > MAX_SESSION_RECORD_BYTES:
            raise ValueError(f"session record exceeds {MAX_SESSION_RECORD_BYTES} bytes")
        return self


class SessionStore(Protocol):
    """Persistence contract for optional session records.

    Adapters must provide atomic version checks for updates and must not use this interface as a
    user identity, authorization, or long-term memory service.
    """

    async def create(self, record: SessionRecord) -> SessionRecord:
        """Create a version-one session, failing if its identifier is already used."""
        ...

    async def get(self, session_id: str) -> SessionRecord | None:
        """Return an independent session snapshot or None when it does not exist."""
        ...

    async def update(self, record: SessionRecord, *, expected_version: int) -> SessionRecord:
        """Atomically store the next version if the current version matches."""
        ...

    async def delete(self, session_id: str, *, expected_version: int) -> None:
        """Delete a session only when its current version matches."""
        ...


class SessionManager:
    """Optional session lifecycle and deterministic bounded history windowing."""

    def __init__(
        self, store: SessionStore, *, max_turns: int = 100, tracer: Tracer | None = None
    ) -> None:
        if not isinstance(max_turns, int) or isinstance(max_turns, bool):
            raise ValueError("max_turns must be an integer")
        if not 1 <= max_turns <= MAX_SESSION_TURNS:
            raise ValueError(f"max_turns must be from 1 through {MAX_SESSION_TURNS}")
        self.store = store
        self.max_turns = max_turns
        self.tracer = tracer

    async def create(
        self,
        *,
        session_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        state: Mapping[str, Any] | None = None,
        pinned_persona_ref: str | None = None,
        pinned_context_refs: Sequence[str] = (),
    ) -> SessionRecord:
        """Create an empty session and return its initial versioned snapshot."""
        if metadata is not None and not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if state is not None and not isinstance(state, Mapping):
            raise TypeError("state must be a mapping")
        if isinstance(pinned_context_refs, (str, bytes)) or not isinstance(
            pinned_context_refs, Sequence
        ):
            raise TypeError("pinned_context_refs must be a sequence of references")
        now = time.time()
        record = SessionRecord(
            session_id=session_id if session_id is not None else str(uuid4()),
            version=1,
            created_at=now,
            updated_at=now,
            metadata=dict(metadata or {}),
            state=dict(state or {}),
            pinned_persona_ref=pinned_persona_ref,
            pinned_context_refs=tuple(pinned_context_refs),
        )
        created = await self.store.create(record)
        await _emit_lifecycle_event(
            self.tracer,
            kind="session_created",
            details={"version": created.version, "turn_count": len(created.turns)},
        )
        return created

    async def get(self, session_id: str) -> SessionRecord | None:
        """Get a session snapshot without implying any user identity or authorization."""
        _validate_session_id(session_id)
        return await self.store.get(session_id)

    async def update(
        self,
        session_id: str,
        *,
        expected_version: int,
        turns: Sequence[SessionTurn] | None = None,
        metadata: Mapping[str, Any] | None = None,
        state: Mapping[str, Any] | None = None,
        pinned_persona_ref: str | None | object = _UNSET,
        pinned_context_refs: Sequence[str] | None = None,
    ) -> SessionRecord:
        """Append turns and/or replace session fields using optimistic concurrency."""
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        if turns is not None and (
            isinstance(turns, (str, bytes)) or not isinstance(turns, Sequence)
        ):
            raise TypeError("turns must be a sequence of SessionTurn values")
        if metadata is not None and not isinstance(metadata, Mapping):
            raise TypeError("metadata must be a mapping")
        if state is not None and not isinstance(state, Mapping):
            raise TypeError("state must be a mapping")
        if pinned_context_refs is not None and (
            isinstance(pinned_context_refs, (str, bytes))
            or not isinstance(pinned_context_refs, Sequence)
        ):
            raise TypeError("pinned_context_refs must be a sequence of references")
        _validate_session_id(session_id)
        current = await self.store.get(session_id)
        if current is None:
            raise SessionNotFoundError("session does not exist")
        if current.version != expected_version:
            raise SessionVersionConflict("session version does not match expected_version")
        additions = tuple(turns or ())
        if len(additions) > MAX_SESSION_UPDATE_TURNS:
            raise SessionError(
                f"one session update may add at most {MAX_SESSION_UPDATE_TURNS} turns"
            )
        if any(not isinstance(turn, SessionTurn) for turn in additions):
            raise TypeError("turns must contain SessionTurn values")
        merged_turns = (current.turns + additions)[-self.max_turns :]
        changes: dict[str, Any] = {
            "session_id": current.session_id,
            "version": current.version + 1,
            "created_at": current.created_at,
            "updated_at": max(time.time(), current.updated_at),
            "turns": merged_turns,
            "metadata": dict(current.metadata if metadata is None else metadata),
            "state": dict(current.state if state is None else state),
            "pinned_persona_ref": (
                current.pinned_persona_ref if pinned_persona_ref is _UNSET else pinned_persona_ref
            ),
            "pinned_context_refs": tuple(
                current.pinned_context_refs if pinned_context_refs is None else pinned_context_refs
            ),
        }
        updated = SessionRecord.model_validate(changes)
        saved = await self.store.update(updated, expected_version=expected_version)
        await _emit_lifecycle_event(
            self.tracer,
            kind="session_updated",
            details={"version": saved.version, "turn_count": len(saved.turns)},
        )
        return saved

    async def append_turns(
        self,
        session_id: str,
        turns: Sequence[SessionTurn],
        *,
        expected_version: int,
    ) -> SessionRecord:
        """Append turns atomically and retain the newest configured turn window."""
        return await self.update(
            session_id,
            expected_version=expected_version,
            turns=turns,
        )

    async def append_turn(
        self,
        session_id: str,
        messages: Sequence[SessionMessage],
        *,
        expected_version: int,
    ) -> SessionRecord:
        """Associate a bounded message batch with one turn and append it atomically."""
        turn = SessionTurn(messages=tuple(messages))
        return await self.append_turns(
            session_id,
            (turn,),
            expected_version=expected_version,
        )

    async def delete(self, session_id: str, *, expected_version: int) -> None:
        """Delete a session with an optimistic version check."""
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        _validate_session_id(session_id)
        await self.store.delete(session_id, expected_version=expected_version)
        await _emit_lifecycle_event(
            self.tracer,
            kind="session_deleted",
            details={"version": expected_version},
        )


def _validate_session_id(session_id: str) -> None:
    if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
        raise ValueError("session_id must contain 1 through 128 characters")
    try:
        size = len(session_id.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError("session_id must be valid UTF-8") from None
    if size > 512:
        raise ValueError("session_id exceeds 512 UTF-8 bytes")
