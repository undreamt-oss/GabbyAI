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

"""Read-only inspection for local PEFT LoRA adapter artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

MAX_ADAPTER_CONFIG_BYTES = 1024 * 1024
MAX_TRAINING_RESULT_BYTES = 4 * 1024 * 1024
_WEIGHT_FILES = ("adapter_model.safetensors", "adapter_model.bin")


class FineTuningAdapterError(ValueError):
    """A local PEFT adapter bundle is missing or malformed."""


@dataclass(frozen=True)
class FineTuningAdapterInspection:
    """Bounded PEFT metadata and fingerprints for an adapter directory."""

    adapter_dir: Path
    base_model_id: str
    base_model_revision: str | None
    method: str
    rank: int
    alpha: int | float
    dropout: int | float
    target_modules: str | tuple[str, ...] | None
    weight_file: str
    weight_bytes: int
    weight_sha256: str
    training_provenance: dict[str, Any] | None
    warnings: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready inspection report without loading model weights."""
        return {
            "adapter_dir": str(self.adapter_dir),
            "adapter_type": "peft-lora",
            "base_model": {
                "id": self.base_model_id,
                "revision": self.base_model_revision,
            },
            "method": self.method,
            "lora": {
                "r": self.rank,
                "alpha": self.alpha,
                "dropout": self.dropout,
                "target_modules": (
                    list(self.target_modules)
                    if isinstance(self.target_modules, tuple)
                    else self.target_modules
                ),
            },
            "weights": {
                "file": self.weight_file,
                "bytes": self.weight_bytes,
                "sha256": self.weight_sha256,
            },
            "training_provenance": self.training_provenance,
            "warnings": list(self.warnings),
            "model_loaded": False,
            "compatibility_confirmed": False,
        }


def inspect_finetuning_adapter(path: str | Path) -> FineTuningAdapterInspection:
    """Inspect a local LoRA adapter bundle without importing PEFT or loading tensor files."""
    adapter_dir = Path(path).expanduser().resolve()
    try:
        if not adapter_dir.is_dir():
            raise FineTuningAdapterError("adapter path must name an existing directory")
        config_path = adapter_dir / "adapter_config.json"
        config = _read_json_mapping(config_path, MAX_ADAPTER_CONFIG_BYTES, "adapter config")
    except OSError:
        raise FineTuningAdapterError("adapter directory is unavailable") from None

    if config.get("peft_type") != "LORA":
        raise FineTuningAdapterError("only PEFT LoRA adapter bundles are supported")
    base_model = config.get("base_model_name_or_path")
    if not isinstance(base_model, str) or not base_model.strip() or len(base_model) > 4096:
        raise FineTuningAdapterError("adapter config must identify its base model")
    revision_value = config.get("revision")
    if revision_value is not None and (
        not isinstance(revision_value, str)
        or not revision_value.strip()
        or len(revision_value) > 512
    ):
        raise FineTuningAdapterError("adapter config has an invalid base-model revision")
    rank = _positive_integer(config.get("r"), "r")
    alpha = _positive_number(config.get("lora_alpha"), "lora_alpha")
    dropout = _dropout(config.get("lora_dropout", 0.0))
    targets = _target_modules(config.get("target_modules"))

    found_weights = [name for name in _WEIGHT_FILES if _is_regular_file(adapter_dir / name)]
    if len(found_weights) != 1:
        raise FineTuningAdapterError(
            "adapter bundle must contain exactly one adapter_model.safetensors or adapter_model.bin"
        )
    weight_path = adapter_dir / found_weights[0]
    weight_bytes, weight_digest = _fingerprint_file(weight_path)
    if weight_bytes == 0:
        raise FineTuningAdapterError("adapter weight file must not be empty")
    provenance, warnings = _read_provenance(
        adapter_dir,
        base_model,
        revision_value,
        {
            "r": rank,
            "lora_alpha": alpha,
            "lora_dropout": dropout,
            "target_modules": targets,
        },
    )
    return FineTuningAdapterInspection(
        adapter_dir=adapter_dir,
        base_model_id=base_model,
        base_model_revision=revision_value,
        method=(provenance.get("method", "unknown") if provenance else "unknown"),
        rank=rank,
        alpha=alpha,
        dropout=dropout,
        target_modules=targets,
        weight_file=found_weights[0],
        weight_bytes=weight_bytes,
        weight_sha256=weight_digest,
        training_provenance=provenance,
        warnings=warnings,
    )


def _read_json_mapping(path: Path, limit: int, label: str) -> dict[str, Any]:
    if not _is_regular_file(path):
        raise FineTuningAdapterError(f"{label} must be a regular file")
    try:
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
    except OSError:
        raise FineTuningAdapterError(f"{label} could not be read") from None
    if len(content) > limit:
        raise FineTuningAdapterError(f"{label} exceeds its {limit}-byte limit")
    try:
        value = json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise FineTuningAdapterError(f"{label} must be valid UTF-8 JSON") from None
    except FineTuningAdapterError:
        raise
    if not isinstance(value, dict):
        raise FineTuningAdapterError(f"{label} must contain a JSON object")
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FineTuningAdapterError(f"JSON repeats key {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise FineTuningAdapterError(f"JSON contains unsupported numeric constant {value}")


def _is_regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _fingerprint_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    total_bytes = 0
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                total_bytes += len(chunk)
                digest.update(chunk)
    except OSError:
        raise FineTuningAdapterError("adapter weight file could not be read") from None
    return total_bytes, digest.hexdigest()


def _positive_integer(value: Any, field_name: str) -> int:
    if type(value) is not int or value < 1:
        raise FineTuningAdapterError(f"adapter config {field_name} must be a positive integer")
    return value


def _positive_number(value: Any, field_name: str) -> int | float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or (isinstance(value, float) and not math.isfinite(value))
        or value <= 0
    ):
        raise FineTuningAdapterError(f"adapter config {field_name} must be a positive number")
    return cast(int | float, value)


def _dropout(value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1:
        raise FineTuningAdapterError("adapter config lora_dropout must be from 0 to less than 1")
    return cast(int | float, value)


def _target_modules(value: Any) -> str | tuple[str, ...] | None:
    if value is None:
        return value
    if isinstance(value, str):
        if not value.strip():
            raise FineTuningAdapterError("adapter config target_modules must not be empty")
        return value
    if (
        not isinstance(value, list)
        or any(not isinstance(item, str) or not item.strip() for item in value)
        or len(set(value)) != len(value)
    ):
        raise FineTuningAdapterError(
            "adapter config target_modules must be a string or string list"
        )
    return tuple(value)


def _read_provenance(
    adapter_dir: Path,
    base_model: str,
    revision: str | None,
    adapter_lora: dict[str, Any],
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    provenance_path = adapter_dir / "training-result.json"
    if not provenance_path.exists():
        return None, ("training-result.json is absent; run provenance is unavailable",)
    raw = _read_json_mapping(
        provenance_path,
        MAX_TRAINING_RESULT_BYTES,
        "training result",
    )
    warnings: list[str] = []
    config_value = raw.get("config")
    model_value = config_value.get("model") if isinstance(config_value, dict) else None
    recorded_id = model_value.get("id") if isinstance(model_value, dict) else None
    recorded_revision = model_value.get("revision") if isinstance(model_value, dict) else None
    if recorded_id != base_model:
        warnings.append("training result and PEFT config record different base model identifiers")
    if revision is not None and recorded_revision != revision:
        warnings.append("training result and PEFT config record different base model revisions")
    method = config_value.get("method") if isinstance(config_value, dict) else None
    if not isinstance(method, str) or method not in {"lora", "qlora"}:
        warnings.append("training result does not contain a recognized SFT method")
        method = "unknown"
    training_lora = config_value.get("lora") if isinstance(config_value, dict) else None
    if isinstance(training_lora, dict):
        for field_name in ("r", "lora_alpha", "lora_dropout", "target_modules"):
            recorded_value = training_lora.get(field_name)
            adapter_value = adapter_lora[field_name]
            if field_name == "target_modules" and isinstance(adapter_value, tuple):
                adapter_value = list(adapter_value)
            if recorded_value != adapter_value:
                warnings.append(f"training result and PEFT config disagree on LoRA {field_name}")
    else:
        warnings.append("training result does not contain LoRA settings")
    train_sha256 = raw.get("train_dataset_sha256")
    validation_sha256 = raw.get("validation_dataset_sha256")
    versions = raw.get("framework_versions")
    return (
        {
            "method": method,
            "base_model": {"id": recorded_id, "revision": recorded_revision},
            "lora": {
                field_name: (
                    list(value) if isinstance(value, tuple) else value
                )
                for field_name, value in adapter_lora.items()
            },
            "dataset_fingerprints": {
                "train": train_sha256,
                "validation": validation_sha256,
            },
            "framework_versions": (
                {
                    key: value
                    for key, value in versions.items()
                    if isinstance(key, str) and isinstance(value, str)
                }
                if isinstance(versions, dict)
                else {}
            ),
        },
        tuple(warnings),
    )
