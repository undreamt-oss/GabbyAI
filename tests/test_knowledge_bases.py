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

"""Tests for the local named knowledge-base catalog contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gabby.knowledge_bases import (
    KnowledgeBaseError,
    create_knowledge_base,
    forget_knowledge_base,
    list_knowledge_bases,
    load_knowledge_base,
)


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlinks unavailable (enable Developer Mode or run elevated)")
        raise


def test_catalog_create_load_list_and_forget_preserves_source_and_database(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    source_file = source / "notes.md"
    source_file.write_text("retain this data", encoding="utf-8")
    database = tmp_path / "index.db"
    catalog = tmp_path / "catalog"

    created = create_knowledge_base("support", source, database, catalog_dir=catalog)
    loaded = load_knowledge_base("support", catalog_dir=catalog)

    assert created == loaded
    assert created.chunk_size == 2000
    assert created.chunk_overlap == 160
    assert created.as_dict()["database"] == str(database.resolve())
    assert [item.name for item in list_knowledge_bases(catalog_dir=catalog)] == ["support"]
    removed = forget_knowledge_base("support", catalog_dir=catalog)
    assert removed == created.config_path
    assert not removed.exists()
    assert source_file.read_text(encoding="utf-8") == "retain this data"
    assert not database.exists()


def test_catalog_supports_external_backends_and_snapshots_json_settings(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    settings: dict[str, Any] = {
        "endpoint": "https://example.test",
        "token_env": "VECTOR_TOKEN",
        "nested": {"k": 1},
    }

    definition = create_knowledge_base(
        "remote", source, backend="remote_store", settings=settings, catalog_dir=catalog
    )
    settings["nested"]["k"] = 2
    loaded = load_knowledge_base("remote", catalog_dir=catalog)

    assert definition.database is None
    assert definition.chunk_size == 2000
    assert definition.chunk_overlap == 160
    assert loaded.settings["nested"]["k"] == 1


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"name": "../escape"}, "name must be"),
        ({"backend": "bad backend"}, "backend must be"),
        ({"chunker": "unknown"}, "chunker must be"),
        ({"chunk_size": 0}, "chunk_size must be"),
        ({"chunk_size": 5, "chunk_overlap": 5}, "chunk_overlap must be"),
        ({"settings": {"api_key": "secret"}}, "cannot store credentials"),
        (
            {"settings": {"nested": [{"authorization": "Bearer secret"}]}},
            "cannot store credentials",
        ),
    ],
)
def test_create_catalog_entry_validates_options_and_protects_secrets(
    tmp_path: Path, kwargs: dict[str, Any], message: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    values: dict[str, Any] = {
        "name": "valid",
        "source_dir": source,
        "catalog_dir": tmp_path / "catalog",
    }
    values.update(kwargs)
    with pytest.raises(KnowledgeBaseError, match=message):
        create_knowledge_base(**values)


def test_create_catalog_entry_rejects_existing_database_and_non_sqlite_database(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    database = tmp_path / "index.db"
    create_knowledge_base("first", source, database, catalog_dir=catalog)
    with pytest.raises(KnowledgeBaseError, match="already assigned"):
        create_knowledge_base("second", source, database, catalog_dir=catalog)
    with pytest.raises(KnowledgeBaseError, match="only valid with"):
        create_knowledge_base("external", source, database, backend="remote", catalog_dir=catalog)


@pytest.mark.parametrize(
    "record, message",
    [
        ({"format": "wrong"}, "missing or unknown fields"),
        ({"format": "gabby-knowledge-base", "format_version": 2}, "missing or unknown fields"),
        ({"format": "wrong", "format_version": 1}, "missing or unknown fields"),
    ],
)
def test_load_rejects_incomplete_catalog_records(
    tmp_path: Path, record: dict[str, Any], message: str
) -> None:
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    path = catalog / "item.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match=message):
        load_knowledge_base(path)


@pytest.mark.parametrize(
    "raw, message",
    [
        ("not json", "valid UTF-8 JSON"),
        ("[]", "JSON object"),
        ('{"x": 1, "x": 2}', "must not repeat JSON keys"),
    ],
)
def test_load_rejects_malformed_catalog_json(tmp_path: Path, raw: str, message: str) -> None:
    path = tmp_path / "item.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match=message):
        load_knowledge_base(path)


def test_catalog_rejects_symlinks_mismatched_names_and_missing_entries(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    with pytest.raises(KnowledgeBaseError, match="unavailable"):
        load_knowledge_base("missing", catalog_dir=catalog)
    with pytest.raises(KnowledgeBaseError, match="name must be"):
        load_knowledge_base("bad name", catalog_dir=catalog)

    entry = create_knowledge_base("named", source, catalog_dir=catalog).config_path
    entry.rename(catalog / "different.json")
    with pytest.raises(KnowledgeBaseError, match="filename does not match"):
        list_knowledge_bases(catalog_dir=catalog)
    (catalog / "different.json").rename(entry)

    _symlink_or_skip(catalog / "link.json", catalog / "missing.json")
    with pytest.raises(KnowledgeBaseError, match="not a regular file"):
        list_knowledge_bases(catalog_dir=catalog)


def test_catalog_rejects_invalid_settings_and_non_absolute_paths(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    definition = create_knowledge_base("entry", source, catalog_dir=catalog)
    record = json.loads(definition.config_path.read_text(encoding="utf-8"))

    for field, value, message in (
        ("source_dir", "relative/source", "absolute local paths"),
        ("database", "relative.db", "database paths must be absolute"),
        ("settings", {"api_key": "secret"}, "cannot store credentials"),
        ("chunk_size", True, "chunk_size must be"),
    ):
        updated = {**record, field: value}
        definition.config_path.write_text(json.dumps(updated), encoding="utf-8")
        with pytest.raises(KnowledgeBaseError, match=message):
            load_knowledge_base("entry", catalog_dir=catalog)


def test_forget_reports_missing_entry_and_catalog_creation_refuses_symlink(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    with pytest.raises(KnowledgeBaseError, match="unavailable"):
        forget_knowledge_base("missing", catalog_dir=tmp_path / "catalog")

    target = tmp_path / "real-catalog"
    target.mkdir()
    link = tmp_path / "catalog-link"
    _symlink_or_skip(link, target)
    with pytest.raises(KnowledgeBaseError, match="symbolic link"):
        create_knowledge_base("entry", source, catalog_dir=link)


@pytest.mark.parametrize(
    "source_path, database, catalog, message",
    [
        ("missing", None, "catalog", "source directory must exist"),
        ("file", None, "catalog", "source directory must be a directory"),
        ("source", "directory", "catalog", "database path must name a file"),
        ("source", None, "file", "catalog path must be a regular directory"),
    ],
)
def test_create_catalog_entry_rejects_invalid_filesystem_paths(
    tmp_path: Path, source_path: str, database: str | None, catalog: str, message: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (tmp_path / "file").write_text("not a directory", encoding="utf-8")
    (tmp_path / "directory").mkdir()
    catalog_path = tmp_path / catalog
    if catalog == "file":
        catalog_path.write_text("not a directory", encoding="utf-8")

    with pytest.raises(KnowledgeBaseError, match=message):
        create_knowledge_base(
            "entry",
            tmp_path / source_path,
            tmp_path / database if database else None,
            catalog_dir=catalog_path,
        )


def test_settings_and_catalog_limits_are_validated(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    with pytest.raises(KnowledgeBaseError, match="finite JSON values"):
        create_knowledge_base(
            "nan", source, settings={"score": float("nan")}, catalog_dir=tmp_path / "nan"
        )
    with pytest.raises(KnowledgeBaseError, match="config limit"):
        create_knowledge_base(
            "large", source, settings={"payload": "x" * 70_000}, catalog_dir=tmp_path / "large"
        )

    catalog = tmp_path / "catalog"
    catalog.mkdir()
    config = catalog / "entry.json"
    config.write_text("{}", encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match="missing or unknown fields"):
        load_knowledge_base("entry", catalog_dir=catalog)


def test_load_rejects_oversized_config_and_invalid_backend_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gabby.knowledge_bases as knowledge_bases

    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    definition = create_knowledge_base("entry", source, catalog_dir=catalog)
    record = json.loads(definition.config_path.read_text(encoding="utf-8"))

    definition.config_path.write_text(
        json.dumps({**record, "backend": "invalid backend"}), encoding="utf-8"
    )
    with pytest.raises(KnowledgeBaseError, match="backend must be"):
        load_knowledge_base("entry", catalog_dir=catalog)

    definition.config_path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(knowledge_bases, "_MAX_CONFIG_BYTES", 4)
    with pytest.raises(KnowledgeBaseError, match="size limit"):
        load_knowledge_base("entry", catalog_dir=catalog)


def test_catalog_rejects_duplicate_names_databases_and_symlink_databases(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    catalog = tmp_path / "catalog"
    first_db = tmp_path / "first.db"
    first = create_knowledge_base("first", source, first_db, catalog_dir=catalog)
    with pytest.raises(KnowledgeBaseError, match="already exists"):
        create_knowledge_base("first", source, tmp_path / "different.db", catalog_dir=catalog)

    second = create_knowledge_base("second", source, tmp_path / "second.db", catalog_dir=catalog)
    first_record = json.loads(first.config_path.read_text(encoding="utf-8"))
    second_record = json.loads(second.config_path.read_text(encoding="utf-8"))
    second_record["database"] = first_record["database"]
    second.config_path.write_text(json.dumps(second_record), encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match="distinct database path"):
        list_knowledge_bases(catalog_dir=catalog)

    target = tmp_path / "target.db"
    target.write_bytes(b"db")
    link = tmp_path / "link.db"
    _symlink_or_skip(link, target)
    with pytest.raises(KnowledgeBaseError, match="database path must not be a symbolic link"):
        create_knowledge_base("linked", source, link, catalog_dir=tmp_path / "other-catalog")


def test_custom_chunking_and_external_backend_record_contract(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    definition = create_knowledge_base(
        "custom",
        source,
        backend="remote",
        chunker="llamaindex",
        chunk_size=300,
        chunk_overlap=20,
        settings={"api_key_env": "REMOTE_KEY"},
        catalog_dir=tmp_path / "catalog",
    )
    assert (definition.chunker, definition.chunk_size, definition.chunk_overlap) == (
        "llamaindex",
        300,
        20,
    )
    record = json.loads(definition.config_path.read_text(encoding="utf-8"))
    record["database"] = str(tmp_path / "forbidden.db")
    definition.config_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(KnowledgeBaseError, match="non-SQLite knowledge bases"):
        load_knowledge_base("custom", catalog_dir=tmp_path / "catalog")
