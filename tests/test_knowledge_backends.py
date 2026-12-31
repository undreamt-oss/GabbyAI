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

"""Tests for built-in and entry-point knowledge backend resolution."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import gabby.knowledge_backends as backends
from gabby.knowledge_bases import KnowledgeBaseDefinition, KnowledgeBaseError


def _definition(backend: str, database: Path | None = None) -> KnowledgeBaseDefinition:
    return KnowledgeBaseDefinition(
        name="test",
        source_dir=Path("/source"),
        database=database,
        chunker="paragraph",
        chunk_size=100,
        chunk_overlap=10,
        config_path=Path("/catalog/test.json"),
        backend=backend,
    )


def test_builtin_backend_creates_sqlite_store_and_requires_database(tmp_path: Path) -> None:
    store = backends.create_knowledge_store(_definition("sqlite_fts5", tmp_path / "store.db"))
    assert store is not None
    with pytest.raises(KnowledgeBaseError, match="require a database path"):
        backends.create_knowledge_store(_definition("sqlite_fts5"))


def test_plugins_are_listed_stably_and_factories_must_return_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    methods = {
        name: lambda *_args, **_kwargs: None
        for name in ("retrieve", "ingest", "replace_source", "delete_source")
    }
    plugin = SimpleNamespace(
        name="remote", load=lambda: lambda _definition: SimpleNamespace(**methods)
    )
    monkeypatch.setattr(backends, "entry_points", lambda *, group: [plugin])

    assert backends.available_knowledge_backends() == ("sqlite_fts5", "remote")
    assert backends.create_knowledge_store(_definition("remote")) is not None

    bad_plugin = SimpleNamespace(name="invalid", load=lambda: lambda _definition: object())
    monkeypatch.setattr(backends, "entry_points", lambda *, group: [bad_plugin])
    with pytest.raises(KnowledgeBaseError, match="did not return a KnowledgeStore"):
        backends.create_knowledge_store(_definition("invalid"))


@pytest.mark.parametrize(
    "name, message",
    [("bad name", "safe 1-64"), ("sqlite_fts5", "reserved"), ("remote", "multiple plugins")],
)
def test_plugin_discovery_rejects_unsafe_reserved_duplicate_or_broken_entries(
    monkeypatch: pytest.MonkeyPatch, name: str, message: str
) -> None:
    plugins = (
        [SimpleNamespace(name=name), SimpleNamespace(name=name)]
        if name == "remote"
        else [SimpleNamespace(name=name)]
    )
    monkeypatch.setattr(backends, "entry_points", lambda *, group: plugins)
    with pytest.raises(KnowledgeBaseError, match=message):
        backends.available_knowledge_backends()

    monkeypatch.setattr(
        backends,
        "entry_points",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("metadata failure")),
    )
    with pytest.raises(KnowledgeBaseError, match="could not be discovered"):
        backends.available_knowledge_backends()


def test_plugin_factory_and_unknown_backend_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(KnowledgeBaseError, match="is unavailable"):
        backends.create_knowledge_store(_definition("not-installed"))

    plugin = SimpleNamespace(name="raises", load=lambda: (_ for _ in ()).throw(RuntimeError()))
    monkeypatch.setattr(backends, "entry_points", lambda *, group: [plugin])
    with pytest.raises(KnowledgeBaseError, match="could not create its store") as error:
        backends.create_knowledge_store(_definition("raises"))
    assert error.value.__cause__ is None
