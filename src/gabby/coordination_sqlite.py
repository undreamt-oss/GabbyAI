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

"""SQLite reference adapter for coordinated agent task state."""

from __future__ import annotations

import asyncio
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from pydantic import ValidationError

from .coordination import (
    CoordinationAlreadyExistsError,
    CoordinationNotFoundError,
    CoordinationStoreError,
    CoordinationVersionConflict,
    MultiAgentTask,
)

_SCHEMA_VERSION = 1


class SQLiteCoordinationStore:
    """Persist bounded shared task state with per-task atomic version checks.

    The host owns the file, authorization, tenant partitioning, backup, and retention. The metadata
    table is private to this adapter and does not consume SQLite's database-wide ``user_version``.
    """

    def __init__(self, path: str | Path, *, busy_timeout_seconds: float = 5.0) -> None:
        if not isinstance(path, (str, Path)) or not str(path):
            raise ValueError("coordination database path must be a non-empty path")
        if str(path) == ":memory:":
            raise ValueError("coordination database must use a persistent file path")
        if (
            isinstance(busy_timeout_seconds, bool)
            or not isinstance(busy_timeout_seconds, (int, float))
            or not math.isfinite(busy_timeout_seconds)
            or not 0 < busy_timeout_seconds <= 30
        ):
            raise ValueError("busy_timeout_seconds must be greater than 0 and at most 30")
        self.path = str(path)
        self._busy_timeout_seconds = float(busy_timeout_seconds)

    async def create(self, task: MultiAgentTask) -> MultiAgentTask:
        """Create a version-one task without replacing an existing identifier."""
        if not isinstance(task, MultiAgentTask):
            raise TypeError("task must be a MultiAgentTask")
        if task.version != 1:
            raise ValueError("new tasks must start at version 1")
        snapshot = _copy_task(task)
        try:
            await asyncio.to_thread(self._create_sync, snapshot)
            return snapshot
        except CoordinationAlreadyExistsError:
            raise
        except Exception:
            raise CoordinationStoreError("Could not create coordinated task") from None

    async def get(self, task_id: str) -> MultiAgentTask | None:
        """Read an independent, validated task snapshot."""
        _validate_task_id(task_id)
        try:
            return await asyncio.to_thread(self._get_sync, task_id)
        except CoordinationStoreError:
            raise
        except Exception:
            raise CoordinationStoreError("Could not read coordinated task") from None

    async def update(
        self,
        task: MultiAgentTask,
        *,
        expected_version: int,
    ) -> MultiAgentTask:
        """Atomically replace a task only when its stored version matches."""
        if not isinstance(task, MultiAgentTask):
            raise TypeError("task must be a MultiAgentTask")
        if (
            isinstance(expected_version, bool)
            or not isinstance(expected_version, int)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        if task.version != expected_version + 1:
            raise ValueError("updated task version must be expected_version + 1")
        snapshot = _copy_task(task)
        try:
            await asyncio.to_thread(self._update_sync, snapshot, expected_version)
            return snapshot
        except (CoordinationNotFoundError, CoordinationVersionConflict):
            raise
        except Exception:
            raise CoordinationStoreError("Could not update coordinated task") from None

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self._busy_timeout_seconds)
        try:
            connection.execute(f"PRAGMA busy_timeout = {int(self._busy_timeout_seconds * 1000)}")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS gabby_coordination_metadata (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    schema_version INTEGER NOT NULL CHECK (schema_version >= 1)
                )
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO gabby_coordination_metadata (id, schema_version)
                VALUES (1, ?)
                """,
                (_SCHEMA_VERSION,),
            )
            connection.commit()
            version = int(
                connection.execute(
                    "SELECT schema_version FROM gabby_coordination_metadata WHERE id = 1"
                ).fetchone()[0]
            )
            if version > _SCHEMA_VERSION:
                raise CoordinationStoreError(
                    "coordination database schema is newer than this runtime"
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS gabby_coordinated_tasks (
                    task_id TEXT PRIMARY KEY,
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

    def _create_sync(self, task: MultiAgentTask) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute(
                    """
                    INSERT INTO gabby_coordinated_tasks (
                        task_id, version, created_at, updated_at, payload
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        task.task_id,
                        task.version,
                        task.created_at,
                        task.updated_at,
                        _serialize_task(task),
                    ),
                )
        except sqlite3.IntegrityError:
            raise CoordinationAlreadyExistsError("coordinated task already exists") from None
        except sqlite3.Error:
            raise CoordinationStoreError("Could not write coordinated task") from None

    def _get_sync(self, task_id: str) -> MultiAgentTask | None:
        try:
            with closing(self._connect()) as connection:
                row = connection.execute(
                    "SELECT payload FROM gabby_coordinated_tasks WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
            if row is None:
                return None
            return MultiAgentTask.model_validate_json(row[0])
        except CoordinationStoreError:
            raise
        except (sqlite3.Error, ValidationError, ValueError):
            raise CoordinationStoreError(
                "Stored coordinated task is unavailable or invalid"
            ) from None

    def _update_sync(self, task: MultiAgentTask, expected_version: int) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                current = connection.execute(
                    "SELECT version FROM gabby_coordinated_tasks WHERE task_id = ?",
                    (task.task_id,),
                ).fetchone()
                if current is None:
                    raise CoordinationNotFoundError("coordinated task does not exist")
                if current[0] != expected_version:
                    raise CoordinationVersionConflict(
                        "task version does not match expected_version"
                    )
                connection.execute(
                    """
                    UPDATE gabby_coordinated_tasks
                    SET version = ?, updated_at = ?, payload = ?
                    WHERE task_id = ? AND version = ?
                    """,
                    (
                        task.version,
                        task.updated_at,
                        _serialize_task(task),
                        task.task_id,
                        expected_version,
                    ),
                )
        except (CoordinationNotFoundError, CoordinationVersionConflict):
            raise
        except sqlite3.Error:
            raise CoordinationStoreError("Could not write coordinated task") from None


def _validate_task_id(task_id: str) -> None:
    if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
        raise ValueError("task_id must contain 1 through 128 characters")
    try:
        if len(task_id.encode("utf-8")) > 512:
            raise ValueError("task_id exceeds 512 UTF-8 bytes")
    except UnicodeEncodeError:
        raise ValueError("task_id must be valid UTF-8") from None


def _copy_task(task: MultiAgentTask) -> MultiAgentTask:
    """Detach returned JSON mappings from the caller's snapshot."""
    return MultiAgentTask.model_validate_json(_serialize_task(task))


def _serialize_task(task: MultiAgentTask) -> str:
    validated = MultiAgentTask.model_validate(task.model_dump(mode="python"))
    return validated.model_dump_json(exclude_none=False)
