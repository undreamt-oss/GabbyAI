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

"""Local catalog for named, independent knowledge bases."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_FORMAT_VERSION = 1
_MAX_CONFIG_BYTES = 64 * 1024
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")


class KnowledgeBaseError(ValueError):
    """A knowledge-base name or local catalog entry is invalid."""


@dataclass(frozen=True)
class KnowledgeBaseDefinition:
    """One named local knowledge source and its isolated store configuration."""

    name: str
    source_dir: Path
    database: Path
    chunker: str
    chunk_size: int
    chunk_overlap: int
    config_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "backend": "sqlite_fts5",
            "source_dir": str(self.source_dir),
            "database": str(self.database),
            "chunker": self.chunker,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "config_path": str(self.config_path),
        }


def create_knowledge_base(
    name: str,
    source_dir: str | Path,
    database: str | Path | None = None,
    *,
    chunker: str = "paragraph",
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    catalog_dir: str | Path = "./.gabby/knowledge-bases",
) -> KnowledgeBaseDefinition:
    """Register one independent local knowledge base without replacing an existing entry."""
    _validate_name(name)
    if not isinstance(chunker, str) or chunker not in {"paragraph", "llamaindex"}:
        raise KnowledgeBaseError("chunker must be 'paragraph' or 'llamaindex'")
    default_size, default_overlap = (2000, 160) if chunker == "paragraph" else (1024, 200)
    size = default_size if chunk_size is None else chunk_size
    overlap = default_overlap if chunk_overlap is None else chunk_overlap
    _validate_chunking(size, overlap)
    source_path = Path(source_dir).expanduser()
    try:
        source_path = source_path.resolve(strict=True)
    except OSError:
        raise KnowledgeBaseError("source directory must exist") from None
    if not source_path.is_dir():
        raise KnowledgeBaseError("source directory must be a directory")
    database_path = Path(database or Path("./.gabby/knowledge") / f"{name}.db").expanduser()
    if database_path.is_symlink():
        raise KnowledgeBaseError("database path must not be a symbolic link")
    database_path = database_path.resolve(strict=False)
    if database_path.exists() and not database_path.is_file():
        raise KnowledgeBaseError("database path must name a file")
    catalog_input = Path(catalog_dir).expanduser()
    if catalog_input.is_symlink():
        raise KnowledgeBaseError("catalog path must not be a symbolic link")
    catalog = catalog_input.resolve(strict=False)
    if catalog.exists() and not catalog.is_dir():
        raise KnowledgeBaseError("catalog path must be a regular directory")
    config_path = catalog / f"{name}.json"
    for existing in list_knowledge_bases(catalog_dir=catalog):
        if existing.database == database_path:
            raise KnowledgeBaseError(
                f"database path is already assigned to knowledge base {existing.name!r}"
            )
    record = {
        "format": "gabby-knowledge-base",
        "format_version": _FORMAT_VERSION,
        "name": name,
        "source_dir": str(source_path),
        "database": str(database_path),
        "chunker": chunker,
        "chunk_size": size,
        "chunk_overlap": overlap,
    }
    try:
        catalog.mkdir(parents=True, exist_ok=True)
        if config_path.is_symlink() or config_path.exists():
            raise KnowledgeBaseError(f"knowledge base {name!r} already exists")
        with config_path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(record, stream, ensure_ascii=True, sort_keys=True, indent=2)
            stream.write("\n")
    except FileExistsError:
        raise KnowledgeBaseError(f"knowledge base {name!r} already exists") from None
    except OSError as exc:
        raise KnowledgeBaseError(f"could not create knowledge-base entry: {exc}") from None
    return _parse_record(record, config_path)


def list_knowledge_bases(
    *, catalog_dir: str | Path = "./.gabby/knowledge-bases"
) -> tuple[KnowledgeBaseDefinition, ...]:
    """Read the local catalog in stable name order without modifying indexes."""
    catalog = Path(catalog_dir).expanduser()
    if catalog.is_symlink():
        raise KnowledgeBaseError("catalog directory must not be a symbolic link")
    if not catalog.exists():
        return ()
    if not catalog.is_dir():
        raise KnowledgeBaseError("catalog path must be a directory")
    definitions: list[KnowledgeBaseDefinition] = []
    databases: set[Path] = set()
    for path in sorted(catalog.glob("*.json"), key=lambda item: item.name):
        if path.is_symlink() or not path.is_file():
            raise KnowledgeBaseError(f"catalog entry {path.name!r} is not a regular file")
        definition = load_knowledge_base(path, catalog_dir=catalog)
        if path.name != f"{definition.name}.json":
            raise KnowledgeBaseError(f"catalog filename does not match its declared name: {path}")
        if definition.database in databases:
            raise KnowledgeBaseError("each knowledge base must use a distinct database path")
        databases.add(definition.database)
        definitions.append(definition)
    return tuple(definitions)


def load_knowledge_base(
    name_or_path: str | Path,
    *,
    catalog_dir: str | Path = "./.gabby/knowledge-bases",
) -> KnowledgeBaseDefinition:
    """Load and validate one catalog entry by exact name or config path."""
    value = Path(name_or_path)
    if isinstance(name_or_path, Path) or value.suffix == ".json" or value.parent != Path("."):
        config_path = value.expanduser()
    else:
        _validate_name(str(name_or_path))
        config_path = Path(catalog_dir).expanduser() / f"{name_or_path}.json"
    if config_path.is_symlink() or not config_path.is_file():
        raise KnowledgeBaseError(f"knowledge base configuration is unavailable: {config_path}")
    try:
        if config_path.stat().st_size > _MAX_CONFIG_BYTES:
            raise KnowledgeBaseError("knowledge-base configuration exceeds its size limit")
        raw = config_path.read_bytes()
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except KnowledgeBaseError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise KnowledgeBaseError("knowledge-base configuration must be valid UTF-8 JSON") from None
    if not isinstance(record, dict):
        raise KnowledgeBaseError("knowledge-base configuration must be a JSON object")
    return _parse_record(record, config_path)


def forget_knowledge_base(
    name: str, *, catalog_dir: str | Path = "./.gabby/knowledge-bases"
) -> Path:
    """Remove a catalog entry only; preserve source files and the database unchanged."""
    definition = load_knowledge_base(name, catalog_dir=catalog_dir)
    try:
        definition.config_path.unlink()
    except OSError:
        raise KnowledgeBaseError("could not remove knowledge-base catalog entry") from None
    return definition.config_path


def _parse_record(value: dict[str, Any], config_path: Path) -> KnowledgeBaseDefinition:
    required = {
        "format",
        "format_version",
        "name",
        "source_dir",
        "database",
        "chunker",
        "chunk_size",
        "chunk_overlap",
    }
    if set(value) != required:
        raise KnowledgeBaseError("knowledge-base configuration has missing or unknown fields")
    if value["format"] != "gabby-knowledge-base":
        raise KnowledgeBaseError("knowledge-base configuration format is unsupported")
    if type(value["format_version"]) is not int or value["format_version"] != _FORMAT_VERSION:
        raise KnowledgeBaseError("knowledge-base configuration version is unsupported")
    name = value["name"]
    _validate_name(name)
    source_raw, database_raw = value["source_dir"], value["database"]
    if not isinstance(source_raw, str) or not isinstance(database_raw, str):
        raise KnowledgeBaseError("source_dir and database must be path strings")
    source = Path(source_raw).expanduser()
    database = Path(database_raw).expanduser()
    if not source.is_absolute() or not database.is_absolute():
        raise KnowledgeBaseError("catalog paths must be absolute local paths")
    if source.is_symlink() or database.is_symlink():
        raise KnowledgeBaseError("source and database paths must not be symbolic links")
    if not isinstance(value["chunker"], str) or value["chunker"] not in {
        "paragraph",
        "llamaindex",
    }:
        raise KnowledgeBaseError("knowledge-base chunker is unsupported")
    _validate_chunking(value["chunk_size"], value["chunk_overlap"])
    return KnowledgeBaseDefinition(
        name=name,
        source_dir=source,
        database=database,
        chunker=value["chunker"],
        chunk_size=value["chunk_size"],
        chunk_overlap=value["chunk_overlap"],
        config_path=config_path.resolve(strict=False),
    )


def _validate_name(name: object) -> None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise KnowledgeBaseError("name must be 1-64 letters, digits, dots, dashes, or underscores")


def _validate_chunking(size: object, overlap: object) -> None:
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise KnowledgeBaseError("chunk_size must be a positive integer")
    if isinstance(overlap, bool) or not isinstance(overlap, int) or not 0 <= overlap < size:
        raise KnowledgeBaseError(
            "chunk_overlap must be a non-negative integer smaller than chunk_size"
        )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise KnowledgeBaseError("knowledge-base configuration must not repeat JSON keys")
        result[key] = value
    return result
