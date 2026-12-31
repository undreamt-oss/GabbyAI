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

"""Tests for specialist manifest validation and deterministic package integrity."""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from typing import Any, cast

import pytest

import gabby.specialist_packages as specialist_module
from gabby.knowledge import Document
from gabby.specialist_packages import (
    SpecialistPackageError,
    _load_json_index,
    _resolve_local_file,
    _safe_member_name,
    _safe_relative,
    _specialist_manifest_candidates,
    inspect_specialist_package,
    pack_specialist,
    resolve_specialist,
    validate_specialist_manifest,
)


def _project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "agent.yaml").write_text(
        "name: specialist-agent\n"
        "model: {provider: openai_compatible, model: fixture-model}\n"
        "instructions: Answer from the configured context.\n"
        "tools: []\n"
        "policies: {allowed_tools: [], max_steps: 1, timeout_seconds: 5}\n",
        encoding="utf-8",
    )
    (root / "evaluation.jsonl").write_text(
        '{"id":"basic","input":"question","expected_output":"answer"}\n',
        encoding="utf-8",
    )
    manifest = root / "specialist.yaml"
    manifest.write_text(
        "format: gabby-specialist\n"
        "format_version: 1\n"
        "name: support-specialist\n"
        "version: 1.2.3\n"
        "agent: agent.yaml\n"
        "knowledge_bases: []\n"
        "evaluations: [{id: behavior, kind: agent, dataset: evaluation.jsonl}]\n"
        "compatibility: {gabby: '>=0.1.0', python: '>=3.11'}\n",
        encoding="utf-8",
    )
    return manifest


def test_validate_pack_and_inspect_specialist_package(tmp_path: Path) -> None:
    manifest = _project(tmp_path / "project")

    validated = validate_specialist_manifest(manifest)
    first = pack_specialist(manifest, tmp_path / "first.gabsp")
    second = pack_specialist(manifest, tmp_path / "second.gabsp")
    inspected = inspect_specialist_package(first.path)

    assert validated.name == "support-specialist"
    assert validated.model_id == "fixture-model"
    assert validated.evaluations == 1
    assert first.sha256 == second.sha256
    assert inspected.sha256 == first.sha256
    assert inspected.as_dict()["model_weights_included"] is False
    with pytest.raises(SpecialistPackageError, match="refusing to overwrite"):
        pack_specialist(manifest, first.path)


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"name": "../unsafe"}, "safe identifier"),
        ({"version": "01.2.3"}, "semantic version"),
        ({"agent": "../agent.yaml"}, "normalized relative"),
        (
            {
                "knowledge_bases": [
                    {"id": "x", "backend": "local", "uri": "file://db"},
                    {"id": "x", "backend": "local", "uri": "file://db2"},
                ]
            },
            "unique safe identifiers",
        ),
        (
            {"knowledge_bases": [{"id": "x", "backend": "local", "uri": "bad uri"}]},
            "without whitespace",
        ),
        ({"evaluations": []}, "between 1 and 100"),
        (
            {"evaluations": [{"id": "bad", "kind": "unknown", "dataset": "evaluation.jsonl"}]},
            "kind must be",
        ),
        ({"compatibility": {}}, "compatibility needs"),
    ],
)
def test_manifest_rejects_unsafe_or_invalid_declarations(
    tmp_path: Path, changes: dict[str, Any], message: str
) -> None:
    path = _project(tmp_path / "project")
    content = path.read_text(encoding="utf-8")
    for key, value in changes.items():
        if isinstance(value, str):
            replacement = f"{key}: {value}\n"
        else:
            replacement = f"{key}: {json.dumps(value)}\n"
        line = next(line for line in content.splitlines() if line.startswith(f"{key}:"))
        content = content.replace(line + "\n", replacement)
    path.write_text(content, encoding="utf-8")

    with pytest.raises(SpecialistPackageError, match=message):
        validate_specialist_manifest(path)


@pytest.mark.parametrize("value", ["", "/absolute", "../escape", "a/../b", "a\\b", "./a"])
def test_specialist_paths_reject_non_normalized_or_escaping_names(value: str) -> None:
    with pytest.raises(SpecialistPackageError, match="normalized relative"):
        _safe_relative(value)
    with pytest.raises(SpecialistPackageError, match="normalized relative"):
        _safe_member_name(value)


def test_package_inspection_rejects_path_traversal_and_checksum_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "unsafe.gabsp"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../outside", b"bad")
        archive.writestr(".gabby-specialist.json", b"{}")
    with pytest.raises(SpecialistPackageError, match="normalized relative"):
        inspect_specialist_package(path)

    manifest = _project(tmp_path / "source")
    package = pack_specialist(manifest, tmp_path / "valid.gabsp").path
    tampered = tmp_path / "tampered.gabsp"
    with zipfile.ZipFile(package, "r") as source, zipfile.ZipFile(tampered, "w") as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "agent.yaml":
                contents += b"# tampered\n"
            target.writestr(item, contents)
    with pytest.raises(SpecialistPackageError, match="checksum mismatch"):
        inspect_specialist_package(tampered)


def test_local_package_file_containment_uses_canonical_root(tmp_path: Path) -> None:
    root = tmp_path / "package"
    (tmp_path / "alias-component").mkdir(parents=True)
    root.mkdir()
    target = root / "agent.yaml"
    target.write_text("format: gabby-agent/v1\n", encoding="utf-8")
    aliased_root = tmp_path / "alias-component" / ".." / "package"

    assert _resolve_local_file(aliased_root, "agent.yaml", "agent") == target.resolve()


def test_manifest_discovery_skips_directories_and_bounds_yaml_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(specialist_module, "_MAX_MANIFEST_BYTES", 64)
    root = tmp_path / "package"
    root.mkdir()
    (root / "data.yaml").mkdir()
    (root / "data.yaml" / "cases.jsonl").write_text("{}", encoding="utf-8")
    (root / "agent.yaml").write_text("name: " + "x" * 256, encoding="utf-8")
    manifest = root / "specialist.yaml"
    manifest.write_text("format: gabby-specialist\nformat_version: 1\n", encoding="utf-8")
    oversized = root / "large.yaml"
    oversized.write_text(
        "format: gabby-specialist\nformat_version: 1\npayload: " + "x" * 512,
        encoding="utf-8",
    )

    assert _specialist_manifest_candidates(root) == [manifest]


@pytest.mark.parametrize(
    "raw, message",
    [
        (b"not json", "invalid JSON"),
        (b"{}", "unsupported format"),
        (
            json.dumps(
                {
                    "format": "gabby-specialist",
                    "format_version": 1,
                    "name": "x",
                    "version": "1.0.0",
                    "files": [{"path": "../x", "size": 0, "sha256": "0" * 64}],
                }
            ).encode(),
            "normalized relative",
        ),
    ],
)
def test_package_index_validation_rejects_bad_json_and_records(raw: bytes, message: str) -> None:
    with pytest.raises(SpecialistPackageError, match=message):
        _load_json_index(raw)


def test_resolve_specialist_injects_host_owned_retrievers_and_cleans_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _project(tmp_path / "source")
    text = manifest.read_text(encoding="utf-8").replace(
        "knowledge_bases: []",
        "knowledge_bases: [{id: docs, backend: local, uri: sqlite:///host.db, "
        "retrieval: {top_k: 2}}]",
    )
    manifest.write_text(text, encoding="utf-8")
    seen: list[object] = []

    class FakeAgent:
        def __init__(self, _definition: object, **kwargs: object) -> None:
            seen.append(kwargs.get("retriever"))
            self.closed = False

        def close(self) -> None:
            self.closed = True

        async def aclose(self) -> None:
            self.closed = True

    class FakeRetriever:
        async def retrieve(
            self, query: str, *, limit: int = 5, filters: dict[str, Any] | None = None
        ) -> list[Document]:
            del query, filters
            return [
                Document(text=f"doc-{index}", source="test", id=str(index))
                for index in range(limit)
            ]

    monkeypatch.setattr(specialist_module, "Agent", FakeAgent)
    resolved = resolve_specialist(manifest, knowledge_resolver=lambda _reference: FakeRetriever())
    assert resolved.definition.knowledge["top_k"] == 2
    combined = seen[0]
    assert combined is not None
    results = asyncio.run(combined.retrieve("question", limit=3))  # type: ignore[attr-defined]
    assert [item.text for item in results] == ["doc-0", "doc-1"]
    resolved.close()
    resolved.close()
    assert resolved._closed

    package = pack_specialist(manifest, tmp_path / "bundle.gabsp")
    unpacked = resolve_specialist(
        package.path, knowledge_resolver=lambda _reference: FakeRetriever()
    )
    extracted = unpacked._temporary_directory.name
    asyncio.run(unpacked.aclose())
    assert unpacked._closed
    assert not Path(extracted).exists()


def test_resolve_specialist_requires_valid_resolver_and_cleans_temporary_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _project(tmp_path / "source")
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "knowledge_bases: []",
            "knowledge_bases: [{id: docs, backend: local, uri: sqlite:///host.db, "
            "retrieval: {top_k: 0}}]",
        ),
        encoding="utf-8",
    )

    with pytest.raises(SpecialistPackageError, match="explicit knowledge_resolver"):
        resolve_specialist(manifest)
    with pytest.raises(SpecialistPackageError, match="top_k"):
        resolve_specialist(manifest, knowledge_resolver=lambda _reference: cast(Any, object()))

    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("top_k: 0", "top_k: 1"), encoding="utf-8"
    )
    with pytest.raises(SpecialistPackageError, match="did not return a Retriever"):
        resolve_specialist(manifest, knowledge_resolver=lambda _reference: cast(Any, object()))


def test_resolve_specialist_hides_resolver_exceptions(tmp_path: Path) -> None:
    manifest = _project(tmp_path / "source")
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "knowledge_bases: []",
            "knowledge_bases: [{id: docs, backend: local, uri: sqlite:///host.db}]",
        ),
        encoding="utf-8",
    )

    def fail(_reference: object) -> object:
        raise RuntimeError("private host error")

    with pytest.raises(SpecialistPackageError, match="could not be resolved") as error:
        resolve_specialist(manifest, knowledge_resolver=fail)  # type: ignore[arg-type]
    assert error.value.__cause__ is None
