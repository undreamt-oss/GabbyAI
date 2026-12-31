#!/usr/bin/env python3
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

"""Generate the checked-in lightweight SDK packages from their repository templates."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "sdks" / "templates"
WIRE_CONTRACT_FIXTURE = ROOT / "sdks" / "fixtures" / "wire-contract.json"


def _replace_generated_tree(
    source: Path,
    destination: Path,
    *,
    preserve_files: tuple[str, ...] = (),
    additional_files: tuple[tuple[Path, str], ...] = (),
) -> None:
    """Build beside the destination and restore its previous tree if installation fails."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup_root: Path | None = None
    backup: Path | None = None
    with tempfile.TemporaryDirectory(
        prefix=f".{destination.name}.stage-", dir=destination.parent
    ) as staging_root:
        staged = Path(staging_root) / destination.name
        try:
            shutil.copytree(source, staged)
            for filename in preserve_files:
                original = destination / filename
                if original.is_file():
                    shutil.copy2(original, staged / filename)
            for source_file, relative_destination in additional_files:
                generated_file = staged / relative_destination
                generated_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, generated_file)
        except OSError as exc:
            raise RuntimeError(
                f"Could not stage generated SDK for {destination}; "
                "the existing tree was left intact"
            ) from exc

        try:
            if destination.exists():
                backup_root = Path(
                    tempfile.mkdtemp(prefix=f".{destination.name}.backup-", dir=destination.parent)
                )
                backup = backup_root / destination.name
                os.replace(destination, backup)
            os.replace(staged, destination)
        except OSError as install_error:
            if backup is not None and backup.exists():
                try:
                    os.replace(backup, destination)
                except OSError as restore_error:
                    raise RuntimeError(
                        f"Could not install generated SDK at {destination}; "
                        f"the previous tree is preserved at {backup}"
                    ) from restore_error
                if backup_root is not None:
                    shutil.rmtree(backup_root, ignore_errors=True)
                raise RuntimeError(
                    f"Could not install generated SDK at {destination}; "
                    "the previous tree was restored"
                ) from install_error
            if backup_root is not None:
                shutil.rmtree(backup_root, ignore_errors=True)
            raise RuntimeError(
                f"Could not install generated SDK at {destination}; "
                "the previous tree was left intact"
            ) from install_error

    if backup_root is not None:
        try:
            shutil.rmtree(backup_root)
        except OSError as exc:
            raise RuntimeError(
                f"Generated SDK at {destination}, but the previous tree remains at {backup}"
            ) from exc


def main() -> None:
    for language in ("typescript", "go", "rust"):
        source = TEMPLATES / language
        destination = ROOT / "sdks" / language
        if not source.is_dir():
            raise SystemExit(f"Missing SDK template directory: {source}")
        _replace_generated_tree(
            source,
            destination,
            preserve_files=("Cargo.lock",) if language == "rust" else (),
            additional_files=((WIRE_CONTRACT_FIXTURE, "testdata/wire-contract.json"),),
        )
    print("Generated TypeScript, Go, and Rust clients from sdks/templates.")


if __name__ == "__main__":
    main()
