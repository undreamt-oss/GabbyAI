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

"""Safe CLI bridge and bounded report reading for the optional AutoRAG engine."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .config import ConfigError

MAX_AUTORAG_SUMMARY_BYTES = 10 * 1024 * 1024
MAX_AUTORAG_SUMMARY_ROWS = 10_000


def autorag_evaluate_arguments(
    *,
    config: str | Path,
    qa_data: str | Path,
    corpus_data: str | Path,
    project_dir: str | Path,
) -> list[str]:
    """Build the upstream AutoRAG CLI argument vector after checking its inputs."""
    config_path = _existing_file(config, "AutoRAG config")
    qa_path = _existing_file(qa_data, "AutoRAG QA dataset")
    corpus_path = _existing_file(corpus_data, "AutoRAG corpus dataset")
    output_dir = Path(project_dir).expanduser().resolve(strict=False)
    if output_dir.exists() and not output_dir.is_dir():
        raise ConfigError("AutoRAG project_dir must be a directory")
    return [
        "evaluate",
        "--config",
        str(config_path),
        "--qa_data_path",
        str(qa_path),
        "--corpus_data_path",
        str(corpus_path),
        "--project_dir",
        str(output_dir),
    ]


def autorag_extract_arguments(*, trial_path: str | Path, output_path: str | Path) -> list[str]:
    """Build a non-overwriting upstream extract-best-config command."""
    source = Path(trial_path).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ConfigError("AutoRAG trial_path must name a directory")
    destination = Path(output_path).expanduser()
    if destination.exists() or destination.is_symlink():
        raise ConfigError(f"Output already exists; refusing to overwrite: {destination}")
    return [
        "extract_best_config",
        "--trial_path",
        str(source),
        "--output_path",
        str(destination.resolve(strict=False)),
    ]


def read_autorag_summary(path: str | Path) -> dict[str, Any]:
    """Read an AutoRAG summary CSV as bounded, lossless string-valued JSON rows."""
    summary_path = Path(path).expanduser()
    if summary_path.is_symlink() or not summary_path.is_file():
        raise ConfigError("AutoRAG summary must be a regular, non-symlink file")
    if summary_path.stat().st_size > MAX_AUTORAG_SUMMARY_BYTES:
        raise ConfigError("AutoRAG summary exceeds its 10 MiB size limit")
    try:
        with summary_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames or any(not field for field in reader.fieldnames):
                raise ConfigError("AutoRAG summary must contain a CSV header")
            if len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ConfigError("AutoRAG summary must not repeat CSV column names")
            rows: list[dict[str, str | None]] = []
            for row in reader:
                if None in row:
                    raise ConfigError("AutoRAG summary row has more fields than its CSV header")
                rows.append(dict(row))
                if len(rows) > MAX_AUTORAG_SUMMARY_ROWS:
                    raise ConfigError("AutoRAG summary exceeds its 10000-row limit")
    except (OSError, UnicodeError, csv.Error):
        raise ConfigError("AutoRAG summary could not be read as UTF-8 CSV") from None
    return {
        "format": "autorag-summary",
        "path": str(summary_path.resolve()),
        "columns": reader.fieldnames,
        "row_count": len(rows),
        "rows": rows,
    }


def _existing_file(path: str | Path, label: str) -> Path:
    result = Path(path).expanduser()
    if result.is_symlink() or not result.is_file():
        raise ConfigError(f"{label} must be a regular, non-symlink file")
    return result.resolve(strict=True)
