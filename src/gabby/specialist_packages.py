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

"""Versioned, reference-oriented specialist packages."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from .agent import Agent
from .config import AgentDefinition, ConfigError, load_agent
from .embedding_evaluation import load_embedding_evaluation_dataset
from .evaluation import load_evaluation_dataset
from .knowledge import MAX_RETRIEVAL_DOCUMENTS, Document, Retriever
from .retrieval_evaluation import load_retrieval_evaluation_dataset
from .skill_trust import SkillTrustPolicy

_FORMAT = "gabby-specialist"
_FORMAT_VERSION = 1
_PACKAGE_INDEX = ".gabby-specialist.json"
_MAX_MANIFEST_BYTES = 1024 * 1024
_MAX_FILE_BYTES = 10 * 1024 * 1024
_MAX_TOTAL_BYTES = 100 * 1024 * 1024
_MAX_FILES = 256
_SEMVER = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z"
)
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class SpecialistPackageError(ValueError):
    """A specialist manifest or package is malformed or unsafe."""


@dataclass(frozen=True)
class SpecialistPackageInfo:
    """Validated manifest summary and package artifact information."""

    name: str
    version: str
    path: Path
    sha256: str
    files: tuple[tuple[str, int, str], ...]
    model_provider: str
    model_id: str
    knowledge_bases: int
    evaluations: int

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible summary of the validated specialist package."""
        return {
            "format": _FORMAT,
            "format_version": _FORMAT_VERSION,
            "name": self.name,
            "version": self.version,
            "path": str(self.path),
            "sha256": self.sha256,
            "files": [
                {"path": path, "size_bytes": size, "sha256": digest}
                for path, size, digest in self.files
            ],
            "model": {"provider": self.model_provider, "id": self.model_id},
            "knowledge_bases": self.knowledge_bases,
            "evaluations": self.evaluations,
            "model_weights_included": False,
            "knowledge_data_included": False,
        }


@dataclass(frozen=True)
class SpecialistKnowledgeReference:
    """One external knowledge reference declared by a specialist manifest."""

    id: str
    backend: str
    uri: str
    embedding: dict[str, Any]
    retrieval: dict[str, Any]


@dataclass
class ResolvedSpecialist:
    """A validated package and stateless runtime agent; injected retrievers remain host-owned."""

    package: SpecialistPackageInfo
    definition: AgentDefinition
    knowledge_references: tuple[SpecialistKnowledgeReference, ...]
    agent: Agent
    _temporary_directory: Any = field(default=None, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    def close(self) -> None:
        """Close the runtime agent and remove any temporary package extraction."""
        if self._closed:
            return
        try:
            self.agent.close()
        finally:
            if self._temporary_directory is not None:
                self._temporary_directory.cleanup()
            self._closed = True

    async def aclose(self) -> None:
        """Asynchronously close the runtime agent and remove temporary package files."""
        if self._closed:
            return
        try:
            await self.agent.aclose()
        finally:
            if self._temporary_directory is not None:
                self._temporary_directory.cleanup()
            self._closed = True

    def __enter__(self) -> ResolvedSpecialist:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    async def __aenter__(self) -> ResolvedSpecialist:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()


KnowledgeResolver = Callable[[SpecialistKnowledgeReference], Retriever]


class _CombinedRetriever:
    """Interleave independent knowledge backends without comparing their score spaces."""

    def __init__(self, retrievers: tuple[Retriever, ...], limits: tuple[int, ...]) -> None:
        self._retrievers = retrievers
        self._limits = limits

    async def retrieve(
        self,
        query: str,
        *,
        limit: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[Document]:
        batches = await asyncio.gather(
            *(
                retriever.retrieve(query, limit=min(limit, configured_limit), filters=filters)
                for retriever, configured_limit in zip(self._retrievers, self._limits, strict=True)
            )
        )
        combined: list[Document] = []
        seen: set[tuple[str, str]] = set()
        for rank in range(limit):
            for batch in batches:
                if rank >= len(batch):
                    continue
                document = batch[rank]
                identity = (document.source, document.id or document.text)
                if identity in seen:
                    continue
                seen.add(identity)
                combined.append(document)
                if len(combined) >= limit:
                    return combined
        return combined


def resolve_specialist(
    manifest_path: str | Path,
    *,
    knowledge_resolver: KnowledgeResolver | None = None,
    skill_trust_policy: SkillTrustPolicy | None = None,
) -> ResolvedSpecialist:
    """Resolve a versioned specialist manifest with host-owned knowledge references.

    Model, persona, policy, verification, tools, and environment configuration come from the
    referenced agent definition. Knowledge is supplied by the explicit resolver, so this function
    keeps no package registry, index handles, conversations, or user state between calls.
    """
    path = Path(manifest_path).expanduser()
    temporary_directory = None
    try:
        if path.suffix == ".gabsp":
            info = inspect_specialist_package(path)
            raw = _read_regular_file(path, _MAX_TOTAL_BYTES, "specialist package")
            if hashlib.sha256(raw).hexdigest() != info.sha256:
                raise SpecialistPackageError("Specialist package changed during resolution")
            temporary_directory = tempfile.TemporaryDirectory(prefix="gabby-specialist-run-")
            root = Path(temporary_directory.name)
            manifest_path_in_package = _extract_verified_package(raw, root)
            manifest = _load_yaml(
                _read_regular_file(manifest_path_in_package, _MAX_MANIFEST_BYTES, "manifest"),
                "manifest",
            )
            validated = validate_specialist_manifest(manifest_path_in_package)
            if validated.name != info.name or validated.version != info.version:
                raise SpecialistPackageError(
                    "Specialist package identity changed during resolution"
                )
        else:
            info = validate_specialist_manifest(path)
            manifest = _load_yaml(
                _read_regular_file(path, _MAX_MANIFEST_BYTES, "manifest"), "manifest"
            )
            root = path.resolve(strict=True).parent
        definition = load_agent(_resolve_local_file(root, manifest["agent"], "agent"))
        references = tuple(
            SpecialistKnowledgeReference(
                id=item["id"],
                backend=item["backend"],
                uri=item["uri"],
                embedding=dict(item.get("embedding", {})),
                retrieval=dict(item.get("retrieval", {})),
            )
            for item in manifest["knowledge_bases"]
        )
        retrievers: list[Retriever] = []
        limits: list[int] = []
        if references and knowledge_resolver is None:
            raise SpecialistPackageError(
                "Specialist knowledge references require an explicit knowledge_resolver"
            )
        for reference in references:
            configured_limit = reference.retrieval.get("top_k", 5)
            if (
                isinstance(configured_limit, bool)
                or not isinstance(configured_limit, int)
                or not 1 <= configured_limit <= MAX_RETRIEVAL_DOCUMENTS
            ):
                raise SpecialistPackageError(
                    f"Knowledge reference {reference.id!r} retrieval.top_k must be from 1 "
                    f"through {MAX_RETRIEVAL_DOCUMENTS}"
                )
            limits.append(configured_limit)
        for reference in references:
            assert knowledge_resolver is not None
            try:
                retriever = knowledge_resolver(reference)
            except Exception:
                raise SpecialistPackageError(
                    f"Knowledge reference {reference.id!r} could not be resolved"
                ) from None
            if not callable(getattr(retriever, "retrieve", None)):
                raise SpecialistPackageError(
                    f"Knowledge resolver for {reference.id!r} did not return a Retriever"
                )
            retrievers.append(retriever)
        if limits:
            definition.knowledge["top_k"] = max(max(limits), definition.knowledge.get("top_k", 1))
        agent = Agent(
            definition,
            retriever=(
                _CombinedRetriever(tuple(retrievers), tuple(limits)) if retrievers else None
            ),
            skill_trust_policy=skill_trust_policy,
        )
    except ConfigError as exc:
        if temporary_directory is not None:
            temporary_directory.cleanup()
        raise SpecialistPackageError(
            f"Specialist runtime configuration is invalid: {exc}"
        ) from None
    except Exception:
        if temporary_directory is not None:
            temporary_directory.cleanup()
        raise
    return ResolvedSpecialist(info, definition, references, agent, temporary_directory)


def validate_specialist_manifest(path: str | Path) -> SpecialistPackageInfo:
    """Validate a versioned manifest and its local agent/evaluation references."""
    manifest_path = Path(path).expanduser()
    manifest_bytes = _read_regular_file(manifest_path, _MAX_MANIFEST_BYTES, "manifest")
    manifest = _load_yaml(manifest_bytes, "specialist manifest")
    root = manifest_path.resolve(strict=True).parent
    name, version = _validate_manifest(manifest)

    agent_path = _resolve_local_file(root, manifest["agent"], "agent")
    try:
        agent = load_agent(agent_path)
    except (ConfigError, OSError) as exc:
        raise SpecialistPackageError(f"Agent definition is invalid: {exc}") from None
    provider = agent.model.get("provider", "openai_compatible")
    model_id = agent.model.get("model")
    if not isinstance(provider, str) or not isinstance(model_id, str) or not model_id.strip():
        raise SpecialistPackageError("agent.yaml must declare a model provider and model ID")

    files: dict[str, tuple[int, str]] = {manifest["agent"]: _fingerprint(agent_path)}
    for item in manifest["evaluations"]:
        dataset_path = _resolve_local_file(root, item["dataset"], "evaluation dataset")
        try:
            if item["kind"] == "agent":
                load_evaluation_dataset(dataset_path)
            elif item["kind"] == "retrieval":
                load_retrieval_evaluation_dataset(dataset_path)
            else:
                load_embedding_evaluation_dataset(dataset_path)
        except (ConfigError, ValueError, OSError) as exc:
            raise SpecialistPackageError(
                f"Evaluation dataset {item['dataset']!r} is invalid: {exc}"
            ) from None
        files[item["dataset"]] = _fingerprint(dataset_path)

    info = SpecialistPackageInfo(
        name=name,
        version=version,
        path=manifest_path.resolve(),
        sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        files=tuple((relative, size, digest) for relative, (size, digest) in sorted(files.items())),
        model_provider=provider,
        model_id=model_id,
        knowledge_bases=len(manifest["knowledge_bases"]),
        evaluations=len(manifest["evaluations"]),
    )
    return info


def pack_specialist(manifest_path: str | Path, output: str | Path) -> SpecialistPackageInfo:
    """Create a deterministic package containing its manifest, agent, and evaluation datasets.

    Model weights, adapters, and knowledge-base data are deliberately external references and are
    never copied into this archive.
    """
    info = validate_specialist_manifest(manifest_path)
    source = info.path.parent
    destination = Path(output).expanduser()
    if destination.exists() or destination.is_symlink():
        raise SpecialistPackageError(f"Output already exists; refusing to overwrite: {destination}")
    manifest_relative = info.path.name
    members = [
        (manifest_relative, info.path),
        *[(relative, source / relative) for relative, _, _ in info.files],
    ]
    if len(members) > _MAX_FILES:
        raise SpecialistPackageError("Specialist package contains too many files")
    file_records: list[dict[str, str | int]] = []
    for relative, path in members:
        size, digest = _fingerprint(path)
        file_records.append({"path": relative, "size": size, "sha256": digest})
    index = {
        "format": _FORMAT,
        "format_version": _FORMAT_VERSION,
        "name": info.name,
        "version": info.version,
        "files": file_records,
    }
    if sum(int(item["size"]) for item in file_records) > _MAX_TOTAL_BYTES:
        raise SpecialistPackageError("Specialist package exceeds its total size limit")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(
            destination, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as archive:
            for relative, path in sorted(members):
                _write_member(archive, relative, path.read_bytes())
            _write_member(
                archive,
                _PACKAGE_INDEX,
                json.dumps(
                    index, ensure_ascii=True, sort_keys=True, separators=(",", ":")
                ).encode(),
            )
    except (OSError, zipfile.BadZipFile) as exc:
        destination.unlink(missing_ok=True)
        raise SpecialistPackageError(f"Could not create specialist package: {exc}") from None
    return SpecialistPackageInfo(
        **{**info.__dict__, "path": destination.resolve(), "sha256": _hash_file(destination)}
    )


def inspect_specialist_package(path: str | Path) -> SpecialistPackageInfo:
    """Validate archive paths and checksums, then report the packaged specialist metadata."""
    archive_path = Path(path).expanduser()
    raw = _read_regular_file(archive_path, _MAX_TOTAL_BYTES, "specialist package")
    temp = Path(tempfile.mkdtemp(prefix=".gabby-specialist-inspect-"))
    try:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                infos = archive.infolist()
                if len(infos) < 2 or len(infos) > _MAX_FILES + 1:
                    raise SpecialistPackageError("Specialist package has an invalid file count")
                names: set[str] = set()
                payload_total = 0
                for member in infos:
                    relative = _safe_member_name(member.filename)
                    if relative in names:
                        raise SpecialistPackageError("Specialist package repeats a file path")
                    names.add(relative)
                    mode = member.external_attr >> 16
                    if stat.S_ISLNK(mode) or member.is_dir():
                        raise SpecialistPackageError(
                            "Specialist package must contain regular files only"
                        )
                    if member.file_size > _MAX_FILE_BYTES:
                        raise SpecialistPackageError(
                            "Specialist package member exceeds its size limit"
                        )
                    payload_total += member.file_size
                if payload_total > _MAX_TOTAL_BYTES or _PACKAGE_INDEX not in names:
                    raise SpecialistPackageError(
                        "Specialist package is oversized or missing its index"
                    )
                index_bytes = archive.read(_PACKAGE_INDEX)
                index = _load_json_index(index_bytes)
                records = index["files"]
                if len(records) != len(names) - 1:
                    raise SpecialistPackageError(
                        "Specialist package index does not match its contents"
                    )
                expected = {record["path"]: record for record in records}
                if set(expected) != names - {_PACKAGE_INDEX}:
                    raise SpecialistPackageError(
                        "Specialist package index does not match its contents"
                    )
                for relative, record in expected.items():
                    data = archive.read(relative)
                    if (
                        len(data) != record["size"]
                        or hashlib.sha256(data).hexdigest() != record["sha256"]
                    ):
                        raise SpecialistPackageError(
                            f"Specialist package checksum mismatch: {relative}"
                        )
                    target = temp.joinpath(*PurePosixPath(relative).parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
        except (OSError, zipfile.BadZipFile, KeyError) as exc:
            raise SpecialistPackageError("Specialist package could not be read") from exc
        manifest_candidates = _specialist_manifest_candidates(temp)
        if len(manifest_candidates) != 1:
            raise SpecialistPackageError(
                "Package must contain exactly one root specialist manifest"
            )
        info = validate_specialist_manifest(manifest_candidates[0])
        if info.name != index["name"] or info.version != index["version"]:
            raise SpecialistPackageError("Package identity does not match its specialist manifest")
        return SpecialistPackageInfo(
            **{
                **info.__dict__,
                "path": archive_path.resolve(),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def _validate_manifest(value: dict[str, Any]) -> tuple[str, str]:
    required = {
        "format",
        "format_version",
        "name",
        "version",
        "agent",
        "knowledge_bases",
        "evaluations",
        "compatibility",
    }
    if set(value) != required:
        raise SpecialistPackageError(
            "Manifest fields must be exactly: " + ", ".join(sorted(required))
        )
    if (
        value["format"] != _FORMAT
        or type(value["format_version"]) is not int
        or value["format_version"] != _FORMAT_VERSION
    ):
        raise SpecialistPackageError("Unsupported specialist manifest format or version")
    name, version = value["name"], value["version"]
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
        raise SpecialistPackageError("name must be a safe identifier")
    if not isinstance(version, str) or not _SEMVER.fullmatch(version):
        raise SpecialistPackageError("version must be a semantic version")
    if not isinstance(value["agent"], str):
        raise SpecialistPackageError("agent must be a relative path to an agent YAML file")
    _safe_relative(value["agent"])
    knowledge = value["knowledge_bases"]
    if not isinstance(knowledge, list) or len(knowledge) > 100:
        raise SpecialistPackageError("knowledge_bases must be a list with at most 100 entries")
    seen: set[str] = set()
    for item in knowledge:
        if (
            not isinstance(item, dict)
            or not {"id", "backend", "uri"}.issubset(item)
            or set(item) - {"id", "backend", "uri", "embedding", "retrieval"}
        ):
            raise SpecialistPackageError(
                "Each knowledge base needs id, backend, uri, and optional embedding/retrieval maps"
            )
        identifier, provider, uri = item["id"], item["backend"], item["uri"]
        if (
            not isinstance(identifier, str)
            or not _IDENTIFIER.fullmatch(identifier)
            or identifier in seen
        ):
            raise SpecialistPackageError("Knowledge-base IDs must be unique safe identifiers")
        if not isinstance(provider, str) or not _IDENTIFIER.fullmatch(provider):
            raise SpecialistPackageError("Knowledge-base backend must be a safe identifier")
        if (
            not isinstance(uri, str)
            or not uri.strip()
            or len(uri) > 4096
            or any(char.isspace() for char in uri)
        ):
            raise SpecialistPackageError(
                "Knowledge-base uri must be a non-empty URI/reference without whitespace"
            )
        if any(
            key in item and not isinstance(item[key], dict) for key in ("embedding", "retrieval")
        ):
            raise SpecialistPackageError(
                "Knowledge-base embedding and retrieval values must be maps"
            )
        seen.add(identifier)
    evaluations = value["evaluations"]
    if not isinstance(evaluations, list) or not evaluations or len(evaluations) > 100:
        raise SpecialistPackageError("evaluations must contain between 1 and 100 entries")
    seen.clear()
    for item in evaluations:
        if (
            not isinstance(item, dict)
            or set(item) - {"id", "kind", "dataset", "result"}
            or not {"id", "kind", "dataset"}.issubset(item)
        ):
            raise SpecialistPackageError(
                "Each evaluation needs id, kind, dataset, and optional result"
            )
        if (
            not isinstance(item["id"], str)
            or not _IDENTIFIER.fullmatch(item["id"])
            or item["id"] in seen
        ):
            raise SpecialistPackageError("Evaluation IDs must be unique safe identifiers")
        if not isinstance(item["kind"], str) or item["kind"] not in {
            "agent",
            "retrieval",
            "embedding",
        }:
            raise SpecialistPackageError("Evaluation kind must be agent, retrieval, or embedding")
        if not isinstance(item["dataset"], str):
            raise SpecialistPackageError("Evaluation dataset must be a relative file path")
        _safe_relative(item["dataset"])
        if "result" in item and (not isinstance(item["result"], str) or not item["result"].strip()):
            raise SpecialistPackageError("Evaluation result must be a non-empty external reference")
        seen.add(item["id"])
    compatibility = value["compatibility"]
    if (
        not isinstance(compatibility, dict)
        or not compatibility
        or set(compatibility) - {"gabby", "python"}
        or any(
            not isinstance(version_range, str) or not version_range.strip()
            for version_range in compatibility.values()
        )
    ):
        raise SpecialistPackageError(
            "compatibility needs non-empty gabby and/or python version constraints"
        )
    return name, version


def _resolve_local_file(root: Path, relative: str, label: str) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        candidate = resolved_root.joinpath(*_safe_relative(relative).parts)
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(resolved_root)
    except (OSError, ValueError):
        raise SpecialistPackageError(
            f"{label} path is missing or escapes the project directory"
        ) from None
    if candidate.is_symlink() or not resolved.is_file():
        raise SpecialistPackageError(f"{label} must be a regular, non-symlink file")
    return resolved


def _safe_relative(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or str(path) != value
        or any(part in {"", ".", ".."} for part in path.parts)
        or "\\" in value
    ):
        raise SpecialistPackageError("Package paths must be normalized relative POSIX paths")
    return path


def _safe_member_name(value: str) -> str:
    path = _safe_relative(value)
    if str(path) != value:
        raise SpecialistPackageError("Package contains a non-normalized member path")
    return value


def _load_yaml(raw: bytes, label: str) -> dict[str, Any]:
    class UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
        pass

    def construct_mapping(
        loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Any, Any]:
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise SpecialistPackageError(f"{label} mapping keys must be strings")
            if key in result:
                raise SpecialistPackageError(f"{label} repeats key {key!r}")
            result[key] = loader.construct_object(value_node, deep=deep)
        return result

    UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping
    )
    try:
        value = yaml.load(raw.decode("utf-8"), Loader=UniqueKeyLoader)
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError) as exc:
        raise SpecialistPackageError(f"{label} must be valid UTF-8 YAML: {exc}") from None
    if not isinstance(value, dict):
        raise SpecialistPackageError(f"{label} must be a YAML mapping")
    return value


def _load_json_index(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SpecialistPackageError("Specialist package index is invalid JSON") from None
    if (
        not isinstance(value, dict)
        or value.get("format") != _FORMAT
        or value.get("format_version") != _FORMAT_VERSION
        or not isinstance(value.get("files"), list)
    ):
        raise SpecialistPackageError("Specialist package index has an unsupported format")
    for item in value["files"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"path", "size", "sha256"}
            or not isinstance(item["path"], str)
            or type(item["size"]) is not int
            or item["size"] < 0
            or not isinstance(item["sha256"], str)
            or not _SHA256.fullmatch(item["sha256"])
        ):
            raise SpecialistPackageError("Specialist package index has an invalid file record")
        _safe_member_name(item["path"])
    if not isinstance(value.get("name"), str) or not isinstance(value.get("version"), str):
        raise SpecialistPackageError("Specialist package index identity is invalid")
    return value


def _extract_verified_package(raw: bytes, destination: Path) -> Path:
    """Materialize an already inspected archive without trusting its path names."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for member in archive.infolist():
                if member.filename == _PACKAGE_INDEX:
                    continue
                relative = _safe_member_name(member.filename)
                target = destination.joinpath(*PurePosixPath(relative).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(member))
    except (OSError, zipfile.BadZipFile, KeyError):
        raise SpecialistPackageError("Specialist package could not be materialized") from None
    manifests = _specialist_manifest_candidates(destination)
    if len(manifests) != 1:
        raise SpecialistPackageError("Package must contain exactly one root specialist manifest")
    return manifests[0]


def _specialist_manifest_candidates(directory: Path) -> list[Path]:
    candidates: list[Path] = []
    for child in directory.iterdir():
        if not child.is_file() or child.suffix not in {".yaml", ".yml"}:
            continue
        try:
            if child.stat().st_size > _MAX_MANIFEST_BYTES:
                if child.name != "agent.yaml":
                    continue
                with child.open("rb") as stream:
                    raw = stream.read(_MAX_MANIFEST_BYTES + 1)
            else:
                raw = child.read_bytes()
            manifest = _load_yaml(raw, "specialist manifest")
        except SpecialistPackageError:
            continue
        if manifest.get("format") == _FORMAT and manifest.get("format_version") == _FORMAT_VERSION:
            candidates.append(child)
    return candidates


def _read_regular_file(path: Path, limit: int, label: str) -> bytes:
    try:
        if path.is_symlink() or not path.is_file():
            raise SpecialistPackageError(f"{label} must be a regular, non-symlink file")
        if path.stat().st_size > limit:
            raise SpecialistPackageError(f"{label} exceeds its {limit}-byte limit")
        return path.read_bytes()
    except OSError:
        raise SpecialistPackageError(f"{label} is unavailable") from None


def _fingerprint(path: Path) -> tuple[int, str]:
    raw = _read_regular_file(path, _MAX_FILE_BYTES, "package file")
    return len(raw), hashlib.sha256(raw).hexdigest()


def _hash_file(path: Path) -> str:
    return hashlib.sha256(_read_regular_file(path, _MAX_TOTAL_BYTES, "package file")).hexdigest()


def _write_member(archive: zipfile.ZipFile, relative: str, data: bytes) -> None:
    safe = _safe_member_name(relative)
    info = zipfile.ZipInfo(safe, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(info, data)
