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

"""SQLite reference adapter for optional session storage."""

from __future__ import annotations

import asyncio
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import ValidationError

from .sessions import (
    SessionAlreadyExistsError,
    SessionNotFoundError,
    SessionRecord,
    SessionStoreError,
    SessionVersionConflict,
    _validate_session_id,
)


class SQLiteSessionStore:
    """Persist bounded session snapshots in an application-selected SQLite database.

    The host owns the database path, access controls, backups, and retention schedule. Records
    contain application-provided messages and state, so choose a path and retention policy that
    match the host's privacy requirements.
    """

    def __init__(self, path: str | Path, *, busy_timeout_seconds: float = 5.0) -> None:
        if not isinstance(path, (str, Path)) or not str(path):
            raise ValueError("session database path must be a non-empty path")
        if str(path) == ":memory:":
            raise ValueError("session database must use a persistent file path")
        if (
            isinstance(busy_timeout_seconds, bool)
            or not isinstance(busy_timeout_seconds, (int, float))
            or not math.isfinite(busy_timeout_seconds)
            or not 0 < busy_timeout_seconds <= 30
        ):
            raise ValueError("busy_timeout_seconds must be greater than 0 and at most 30")
        self.path = str(path)
        self._busy_timeout_seconds = float(busy_timeout_seconds)

    async def create(self, record: SessionRecord) -> SessionRecord:
        """Create a new version-one session without overwriting an existing identifier."""
        if not isinstance(record, SessionRecord):
            raise TypeError("record must be a SessionRecord")
        if record.version != 1:
            raise ValueError("new sessions must start at version 1")
        try:
            await asyncio.to_thread(self._create_sync, record)
            return _copy_record(record)
        except SessionAlreadyExistsError:
            raise
        except Exception:
            raise SessionStoreError("Could not create session") from None

    async def get(self, session_id: str) -> SessionRecord | None:
        """Read an independent, validated session snapshot."""
        _validate_session_id(session_id)
        try:
            return await asyncio.to_thread(self._get_sync, session_id)
        except SessionStoreError:
            raise
        except Exception:
            raise SessionStoreError("Could not read session") from None

    async def update(self, record: SessionRecord, *, expected_version: int) -> SessionRecord:
        """Atomically replace a session snapshot if its stored version still matches."""
        if not isinstance(record, SessionRecord):
            raise TypeError("record must be a SessionRecord")
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        if record.version != expected_version + 1:
            raise ValueError("updated record version must be expected_version + 1")
        try:
            await asyncio.to_thread(self._update_sync, record, expected_version)
            return _copy_record(record)
        except (SessionNotFoundError, SessionVersionConflict):
            raise
        except Exception:
            raise SessionStoreError("Could not update session") from None

    async def delete(self, session_id: str, *, expected_version: int) -> None:
        """Delete only the version observed by the caller."""
        _validate_session_id(session_id)
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        try:
            await asyncio.to_thread(self._delete_sync, session_id, expected_version)
        except (SessionNotFoundError, SessionVersionConflict):
            raise
        except Exception:
            raise SessionStoreError("Could not delete session") from None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self._busy_timeout_seconds)
        try:
            connection.execute(f"PRAGMA busy_timeout = {int(self._busy_timeout_seconds * 1000)}")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS gabby_sessions (
                    session_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL CHECK (version >= 1),
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
        except BaseException:
            connection.close()
            raise
        return connection

    def _create_sync(self, record: SessionRecord) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO gabby_sessions (
                        session_id, version, created_at, updated_at, payload
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        record.session_id,
                        record.version,
                        record.created_at,
                        record.updated_at,
                        _serialize_record(record),
                    ),
                )
        except sqlite3.IntegrityError:
            raise SessionAlreadyExistsError("session already exists") from None
        except sqlite3.Error:
            raise SessionStoreError("Could not write session") from None

    def _get_sync(self, session_id: str) -> SessionRecord | None:
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(
                    "SELECT payload FROM gabby_sessions WHERE session_id = ?", (session_id,)
                ).fetchone()
            if row is None:
                return None
            return SessionRecord.model_validate_json(row[0])
        except (sqlite3.Error, ValidationError, ValueError):
            raise SessionStoreError("Stored session data is unavailable or invalid") from None

    def _update_sync(self, record: SessionRecord, expected_version: int) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute(
                    "SELECT version FROM gabby_sessions WHERE session_id = ?",
                    (record.session_id,),
                ).fetchone()
                if current is None:
                    raise SessionNotFoundError("session does not exist")
                if current[0] != expected_version:
                    raise SessionVersionConflict("session version does not match expected_version")
                connection.execute(
                    """
                    UPDATE gabby_sessions
                    SET version = ?, updated_at = ?, payload = ?
                    WHERE session_id = ? AND version = ?
                    """,
                    (
                        record.version,
                        record.updated_at,
                        _serialize_record(record),
                        record.session_id,
                        expected_version,
                    ),
                )
        except (SessionNotFoundError, SessionVersionConflict):
            raise
        except sqlite3.Error:
            raise SessionStoreError("Could not write session") from None

    def _delete_sync(self, session_id: str, expected_version: int) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute(
                    "SELECT version FROM gabby_sessions WHERE session_id = ?", (session_id,)
                ).fetchone()
                if current is None:
                    raise SessionNotFoundError("session does not exist")
                if current[0] != expected_version:
                    raise SessionVersionConflict("session version does not match expected_version")
                connection.execute(
                    "DELETE FROM gabby_sessions WHERE session_id = ? AND version = ?",
                    (session_id, expected_version),
                )
        except (SessionNotFoundError, SessionVersionConflict):
            raise
        except sqlite3.Error:
            raise SessionStoreError("Could not delete session") from None


def _copy_record(record: SessionRecord) -> SessionRecord:
    """Detach returned mutable JSON mappings from the caller's snapshot."""
    return SessionRecord.model_validate_json(_serialize_record(record))


def _serialize_record(record: SessionRecord) -> str:
    validated = SessionRecord.model_validate(record.model_dump(mode="python"))
    return validated.model_dump_json(exclude_none=False)
