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

"""SQLite reference adapter for optional execution checkpoints."""

from __future__ import annotations

import asyncio
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import ValidationError

from .execution import (
    CheckpointStoreError,
    ExecutionAlreadyExistsError,
    ExecutionNotFoundError,
    ExecutionRecord,
    ExecutionVersionConflict,
)

_SCHEMA_VERSION = 1


class SQLiteCheckpointStore:
    """Persist bounded execution checkpoints in an application-selected SQLite database.

    The host selects the file, protection, backup, and retention policy. The store uses short-lived
    connections and compare-and-swap updates so different workers coordinate through durable state.
    """

    def __init__(self, path: str | Path, *, busy_timeout_seconds: float = 5.0) -> None:
        if not isinstance(path, (str, Path)) or not str(path):
            raise ValueError("checkpoint database path must be a non-empty path")
        if str(path) == ":memory:":
            raise ValueError("checkpoint database must use a persistent file path")
        if (
            isinstance(busy_timeout_seconds, bool)
            or not isinstance(busy_timeout_seconds, (int, float))
            or not math.isfinite(busy_timeout_seconds)
            or not 0 < busy_timeout_seconds <= 30
        ):
            raise ValueError("busy_timeout_seconds must be greater than 0 and at most 30")
        self.path = str(path)
        self._busy_timeout_seconds = float(busy_timeout_seconds)

    async def create(self, record: ExecutionRecord) -> ExecutionRecord:
        """Create a new version-one execution checkpoint without replacing an existing record."""
        if not isinstance(record, ExecutionRecord):
            raise TypeError("record must be an ExecutionRecord")
        if record.version != 1:
            raise ValueError("new executions must start at version 1")
        try:
            await asyncio.to_thread(self._create_sync, record)
            return _copy_record(record)
        except ExecutionAlreadyExistsError:
            raise
        except Exception:
            raise CheckpointStoreError("Could not create execution checkpoint") from None

    async def get(self, execution_id: str) -> ExecutionRecord | None:
        """Read an independent, validated execution snapshot."""
        _validate_execution_id(execution_id)
        try:
            return await asyncio.to_thread(self._get_sync, execution_id)
        except CheckpointStoreError:
            raise
        except Exception:
            raise CheckpointStoreError("Could not read execution checkpoint") from None

    async def update(
        self,
        record: ExecutionRecord,
        *,
        expected_version: int,
    ) -> ExecutionRecord:
        """Atomically replace a checkpoint only when its stored version matches."""
        if not isinstance(record, ExecutionRecord):
            raise TypeError("record must be an ExecutionRecord")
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
        except (ExecutionNotFoundError, ExecutionVersionConflict):
            raise
        except Exception:
            raise CheckpointStoreError("Could not update execution checkpoint") from None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self._busy_timeout_seconds)
        try:
            connection.execute(f"PRAGMA busy_timeout = {int(self._busy_timeout_seconds * 1000)}")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS gabby_execution_store_metadata (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    schema_version INTEGER NOT NULL CHECK (schema_version >= 1)
                )
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO gabby_execution_store_metadata (id, schema_version)
                VALUES (1, ?)
                """,
                (_SCHEMA_VERSION,),
            )
            connection.commit()
            version = int(
                connection.execute(
                    "SELECT schema_version FROM gabby_execution_store_metadata WHERE id = 1"
                ).fetchone()[0]
            )
            if version > _SCHEMA_VERSION:
                raise CheckpointStoreError("checkpoint database schema is newer than this runtime")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS gabby_executions (
                    execution_id TEXT PRIMARY KEY,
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

    def _create_sync(self, record: ExecutionRecord) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO gabby_executions (
                        execution_id, version, created_at, updated_at, payload
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        record.execution_id,
                        record.version,
                        record.created_at,
                        record.updated_at,
                        _serialize_record(record),
                    ),
                )
        except sqlite3.IntegrityError:
            raise ExecutionAlreadyExistsError("execution already exists") from None
        except sqlite3.Error:
            raise CheckpointStoreError("Could not write execution checkpoint") from None

    def _get_sync(self, execution_id: str) -> ExecutionRecord | None:
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(
                    "SELECT payload FROM gabby_executions WHERE execution_id = ?",
                    (execution_id,),
                ).fetchone()
            if row is None:
                return None
            return ExecutionRecord.model_validate_json(row[0])
        except CheckpointStoreError:
            raise
        except (sqlite3.Error, ValidationError, ValueError):
            raise CheckpointStoreError(
                "Stored execution checkpoint is unavailable or invalid"
            ) from None

    def _update_sync(self, record: ExecutionRecord, expected_version: int) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute(
                    "SELECT version FROM gabby_executions WHERE execution_id = ?",
                    (record.execution_id,),
                ).fetchone()
                if current is None:
                    raise ExecutionNotFoundError("execution does not exist")
                if current[0] != expected_version:
                    raise ExecutionVersionConflict(
                        "execution version does not match expected_version"
                    )
                connection.execute(
                    """
                    UPDATE gabby_executions
                    SET version = ?, updated_at = ?, payload = ?
                    WHERE execution_id = ? AND version = ?
                    """,
                    (
                        record.version,
                        record.updated_at,
                        _serialize_record(record),
                        record.execution_id,
                        expected_version,
                    ),
                )
        except (ExecutionNotFoundError, ExecutionVersionConflict):
            raise
        except sqlite3.Error:
            raise CheckpointStoreError("Could not write execution checkpoint") from None


def _validate_execution_id(execution_id: str) -> None:
    if not isinstance(execution_id, str) or not execution_id or len(execution_id) > 128:
        raise ValueError("execution_id must contain 1 through 128 characters")
    try:
        if len(execution_id.encode("utf-8")) > 512:
            raise ValueError("execution_id exceeds 512 UTF-8 bytes")
    except UnicodeEncodeError:
        raise ValueError("execution_id must be valid UTF-8") from None


def _copy_record(record: ExecutionRecord) -> ExecutionRecord:
    """Detach returned mutable JSON mappings from the caller's snapshot."""
    return ExecutionRecord.model_validate_json(_serialize_record(record))


def _serialize_record(record: ExecutionRecord) -> str:
    validated = ExecutionRecord.model_validate(record.model_dump(mode="python"))
    return validated.model_dump_json(exclude_none=False)
