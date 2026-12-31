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

"""Named extension points for independently configured knowledge stores."""

from __future__ import annotations

import re
from collections.abc import Callable
from importlib.metadata import EntryPoint, entry_points
from typing import cast

from .knowledge import KnowledgeStore, SQLiteFTS5Store
from .knowledge_bases import KnowledgeBaseDefinition, KnowledgeBaseError

KnowledgeBackendFactory = Callable[[KnowledgeBaseDefinition], KnowledgeStore]
_ENTRY_POINT_GROUP = "gabby.knowledge_backends"
_BACKEND_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")


def available_knowledge_backends() -> tuple[str, ...]:
    """Return built-in and installed backend IDs without importing plugin code."""
    return ("sqlite_fts5", *_plugin_entry_points().keys())


def create_knowledge_store(definition: KnowledgeBaseDefinition) -> KnowledgeStore:
    """Create a knowledge store from a built-in backend or installed plugin entry point."""
    if definition.backend == "sqlite_fts5":
        if definition.database is None:
            raise KnowledgeBaseError("sqlite_fts5 knowledge bases require a database path")
        return SQLiteFTS5Store(definition.database)

    plugin = _plugin_entry_points().get(definition.backend)
    if plugin is None:
        raise KnowledgeBaseError(
            f"knowledge backend {definition.backend!r} is unavailable; install a plugin that "
            f"registers it in the {_ENTRY_POINT_GROUP!r} entry-point group"
        )
    try:
        factory = plugin.load()
        if not callable(factory):
            raise TypeError
        store = factory(definition)
    except Exception:
        raise KnowledgeBaseError(
            f"knowledge backend {definition.backend!r} could not create its store"
        ) from None
    required_methods = ("retrieve", "ingest", "replace_source", "delete_source")
    if any(not callable(getattr(store, method, None)) for method in required_methods):
        raise KnowledgeBaseError(
            f"knowledge backend {definition.backend!r} did not return a KnowledgeStore"
        )
    return cast(KnowledgeStore, store)


def _plugin_entry_points() -> dict[str, EntryPoint]:
    try:
        discovered = entry_points(group=_ENTRY_POINT_GROUP)
    except Exception:
        raise KnowledgeBaseError("knowledge backend plugins could not be discovered") from None
    plugins: dict[str, EntryPoint] = {}
    for plugin in discovered:
        if not _BACKEND_NAME.fullmatch(plugin.name):
            raise KnowledgeBaseError("knowledge plugin ID must be a safe 1-64 character name")
        if plugin.name == "sqlite_fts5":
            raise KnowledgeBaseError("knowledge plugin ID 'sqlite_fts5' is reserved")
        if plugin.name in plugins:
            raise KnowledgeBaseError(f"multiple plugins register knowledge backend {plugin.name!r}")
        plugins[plugin.name] = plugin
    return dict(sorted(plugins.items()))
