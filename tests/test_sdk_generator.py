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

from __future__ import annotations

import os
from pathlib import Path

import pytest

from scripts import generate_client_sdks


def test_generated_tree_preserves_lockfile_and_replaces_template_files(tmp_path: Path) -> None:
    source = tmp_path / "template"
    destination = tmp_path / "rust"
    source.mkdir()
    destination.mkdir()
    (source / "src").mkdir()
    (source / "src" / "lib.rs").write_text("new source", encoding="utf-8")
    fixture = tmp_path / "wire-contract.json"
    fixture.write_text('{"input":"example"}', encoding="utf-8")
    (destination / "Cargo.lock").write_text("pinned dependencies", encoding="utf-8")
    (destination / "old-file").write_text("stale", encoding="utf-8")

    generate_client_sdks._replace_generated_tree(
        source,
        destination,
        preserve_files=("Cargo.lock",),
        additional_files=((fixture, "testdata/wire-contract.json"),),
    )

    assert (destination / "Cargo.lock").read_text(encoding="utf-8") == "pinned dependencies"
    assert (destination / "src" / "lib.rs").read_text(encoding="utf-8") == "new source"
    assert (destination / "testdata" / "wire-contract.json").read_text(encoding="utf-8") == (
        '{"input":"example"}'
    )
    assert not (destination / "old-file").exists()


def test_failed_generated_tree_install_restores_previous_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "template"
    destination = tmp_path / "rust"
    source.mkdir()
    destination.mkdir()
    (source / "new-file").write_text("new", encoding="utf-8")
    (destination / "Cargo.lock").write_text("pinned dependencies", encoding="utf-8")
    (destination / "old-file").write_text("current", encoding="utf-8")

    replace = os.replace
    replace_calls = 0

    def fail_staged_install(
        source_path: str | os.PathLike[str], destination_path: str | os.PathLike[str]
    ) -> None:
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 2:
            raise OSError("simulated staged install failure")
        replace(source_path, destination_path)

    monkeypatch.setattr(os, "replace", fail_staged_install)

    with pytest.raises(RuntimeError, match="previous tree was restored"):
        generate_client_sdks._replace_generated_tree(
            source, destination, preserve_files=("Cargo.lock",)
        )

    assert (destination / "Cargo.lock").read_text(encoding="utf-8") == "pinned dependencies"
    assert (destination / "old-file").read_text(encoding="utf-8") == "current"
    assert not (destination / "new-file").exists()
