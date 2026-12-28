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

"""Declarative, offline-validated SFT and PEFT training configuration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from .finetuning_data import SFTDatasetValidationReport, load_sft_dataset

MAX_FINETUNING_CONFIG_BYTES = 1024 * 1024
_TOP_LEVEL_FIELDS = frozenset(
    {"version", "model", "dataset", "method", "output_dir", "training", "lora", "quantization"}
)


class _UniqueLoader(yaml.SafeLoader):  # type: ignore[misc]
    pass


def _construct_unique_mapping(loader: Any, node: Any, deep: bool = False) -> dict[str, Any]:
    mapping: dict[str, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise FineTuningConfigError("configuration mapping keys must be strings")
        if key in mapping:
            raise FineTuningConfigError(f"configuration repeats key {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


class FineTuningConfigError(ValueError):
    """A fine-tuning configuration or referenced dataset is invalid."""


@dataclass(frozen=True)
class FineTuningJobConfig:
    """Validated model, dataset, training, and adapter settings for an SFT job."""

    model_id: str
    model_revision: str | None
    model_dtype: str
    train_dataset: Path
    validation_dataset: Path
    output_dir: Path
    method: Literal["lora", "qlora"]
    num_train_epochs: float
    per_device_train_batch_size: int
    gradient_accumulation_steps: int
    learning_rate: float
    max_length: int
    logging_steps: int
    seed: int
    gradient_checkpointing: bool
    lora_rank: int
    lora_alpha: int
    lora_dropout: float
    target_modules: tuple[str, ...] | Literal["all-linear"]
    quantization_bits: int | None
    quantization_type: str | None
    double_quantization: bool | None
    compute_dtype: str | None

    def as_dict(self) -> dict[str, Any]:
        """Return a normalized, secret-free configuration summary."""
        lora: dict[str, Any] = {
            "r": self.lora_rank,
            "lora_alpha": self.lora_alpha,
            "lora_dropout": self.lora_dropout,
            "target_modules": (
                self.target_modules
                if isinstance(self.target_modules, str)
                else list(self.target_modules)
            ),
        }
        result: dict[str, Any] = {
            "version": 1,
            "model": {
                "id": self.model_id,
                "revision": self.model_revision,
                "dtype": self.model_dtype,
            },
            "dataset": {
                "train": str(self.train_dataset),
                "validation": str(self.validation_dataset),
            },
            "method": self.method,
            "output_dir": str(self.output_dir),
            "training": {
                "num_train_epochs": self.num_train_epochs,
                "per_device_train_batch_size": self.per_device_train_batch_size,
                "gradient_accumulation_steps": self.gradient_accumulation_steps,
                "learning_rate": self.learning_rate,
                "max_length": self.max_length,
                "logging_steps": self.logging_steps,
                "seed": self.seed,
                "gradient_checkpointing": self.gradient_checkpointing,
            },
            "lora": lora,
        }
        if self.method == "qlora":
            result["quantization"] = {
                "bits": self.quantization_bits,
                "type": self.quantization_type,
                "double_quantization": self.double_quantization,
                "compute_dtype": self.compute_dtype,
            }
        return result


@dataclass(frozen=True)
class FineTuningConfigValidationReport:
    """Validated training config plus bounded dataset summaries."""

    config: FineTuningJobConfig
    train_dataset: SFTDatasetValidationReport
    validation_dataset: SFTDatasetValidationReport

    def as_dict(self) -> dict[str, Any]:
        """Return validation results without example contents or external model claims."""
        return {
            "config": self.config.as_dict(),
            "train_dataset": self.train_dataset.as_dict(),
            "validation_dataset": self.validation_dataset.as_dict(),
            "checks_not_performed": [
                "model availability and revision resolution",
                "model license and terms",
                "chat-template compatibility",
                "hardware and VRAM capacity",
                "provider or Hub authentication",
            ],
            "training_started": False,
        }


def load_finetuning_job_config(path: str | Path) -> FineTuningConfigValidationReport:
    """Load and strictly validate a version-1 SFT LoRA/QLoRA YAML configuration offline."""
    config_path = Path(path).expanduser()
    try:
        with config_path.open("rb") as stream:
            content = stream.read(MAX_FINETUNING_CONFIG_BYTES + 1)
    except OSError:
        raise FineTuningConfigError("Fine-tuning configuration is unavailable") from None
    if len(content) > MAX_FINETUNING_CONFIG_BYTES:
        raise FineTuningConfigError("Fine-tuning configuration exceeds 1 MiB")
    try:
        value = yaml.load(content.decode("utf-8"), Loader=_UniqueLoader)
    except FineTuningConfigError:
        raise
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError):
        raise FineTuningConfigError("Fine-tuning configuration must be valid UTF-8 YAML") from None
    if not isinstance(value, dict):
        raise FineTuningConfigError("Fine-tuning configuration must be a YAML mapping")
    _reject_unknown(value, "configuration", _TOP_LEVEL_FIELDS)
    if type(value.get("version")) is not int or value.get("version") != 1:
        raise FineTuningConfigError("Fine-tuning configuration requires version: 1")

    model = _mapping(value.get("model"), "model")
    _reject_unknown(model, "model", frozenset({"id", "revision", "dtype"}))
    model_id = _required_string(model.get("id"), "model.id", max_length=512)
    if model_id.startswith("replace-with-"):
        raise FineTuningConfigError("model.id must be replaced with an existing foundation model")
    revision_value = model.get("revision")
    model_revision = (
        _required_string(revision_value, "model.revision", max_length=256)
        if revision_value is not None
        else None
    )
    model_dtype = model.get("dtype", "auto")
    if not isinstance(model_dtype, str) or model_dtype not in {
        "auto",
        "bfloat16",
        "float16",
        "float32",
    }:
        raise FineTuningConfigError(
            "model.dtype must be auto, bfloat16, float16, or float32"
        )

    dataset = _mapping(value.get("dataset"), "dataset")
    _reject_unknown(dataset, "dataset", frozenset({"train", "validation"}))
    train_path = _resolve_file(dataset.get("train"), "dataset.train", config_path.parent)
    validation_path = _resolve_file(
        dataset.get("validation"), "dataset.validation", config_path.parent
    )
    if train_path == validation_path:
        raise FineTuningConfigError("training and validation datasets must use different files")

    method_value = value.get("method")
    if not isinstance(method_value, str) or method_value not in {"lora", "qlora"}:
        raise FineTuningConfigError("method must be 'lora' or 'qlora'")
    method: Literal["lora", "qlora"] = cast(Literal["lora", "qlora"], method_value)
    output_dir = _resolve_output_dir(value.get("output_dir"), config_path.parent)
    training = _mapping(value.get("training", {}), "training")
    _reject_unknown(
        training,
        "training",
        frozenset(
            {
                "num_train_epochs",
                "per_device_train_batch_size",
                "gradient_accumulation_steps",
                "learning_rate",
                "max_length",
                "logging_steps",
                "seed",
                "gradient_checkpointing",
            }
        ),
    )
    lora = _mapping(value.get("lora", {}), "lora")
    _reject_unknown(lora, "lora", frozenset({"r", "lora_alpha", "lora_dropout", "target_modules"}))
    target_modules = _target_modules(lora.get("target_modules", "all-linear"))

    quantization_value = value.get("quantization")
    if method == "lora" and quantization_value is not None:
        raise FineTuningConfigError("quantization is only supported when method is 'qlora'")
    if method == "qlora":
        quantization = _mapping(quantization_value or {}, "quantization")
        _reject_unknown(
            quantization,
            "quantization",
            frozenset({"bits", "type", "double_quantization", "compute_dtype"}),
        )
        bits = quantization.get("bits", 4)
        if type(bits) is not int or bits != 4:
            raise FineTuningConfigError("QLoRA currently requires quantization.bits: 4")
        quantization_type = quantization.get("type", "nf4")
        if not isinstance(quantization_type, str) or quantization_type not in {"nf4", "fp4"}:
            raise FineTuningConfigError("quantization.type must be 'nf4' or 'fp4'")
        double_quantization = _boolean(
            quantization.get("double_quantization", True), "quantization.double_quantization"
        )
        compute_dtype = quantization.get("compute_dtype", "bfloat16")
        if not isinstance(compute_dtype, str) or compute_dtype not in {
            "bfloat16",
            "float16",
            "float32",
        }:
            raise FineTuningConfigError(
                "quantization.compute_dtype must be bfloat16, float16, or float32"
            )
        quantization_bits: int | None = bits
    else:
        quantization_bits = None
        quantization_type = None
        double_quantization = None
        compute_dtype = None

    config = FineTuningJobConfig(
        model_id=model_id,
        model_revision=model_revision,
        model_dtype=model_dtype,
        train_dataset=train_path,
        validation_dataset=validation_path,
        output_dir=output_dir,
        method=method,
        num_train_epochs=_number(
            training.get("num_train_epochs", 3.0), "training.num_train_epochs", 0, 1000
        ),
        per_device_train_batch_size=_integer(
            training.get("per_device_train_batch_size", 1),
            "training.per_device_train_batch_size",
            1,
            1024,
        ),
        gradient_accumulation_steps=_integer(
            training.get("gradient_accumulation_steps", 8),
            "training.gradient_accumulation_steps",
            1,
            4096,
        ),
        learning_rate=_number(training.get("learning_rate", 2e-4), "training.learning_rate", 0, 1),
        max_length=_integer(training.get("max_length", 2048), "training.max_length", 8, 131072),
        logging_steps=_integer(
            training.get("logging_steps", 10), "training.logging_steps", 1, 1_000_000
        ),
        seed=_integer(training.get("seed", 42), "training.seed", 0, 2**32 - 1),
        gradient_checkpointing=_boolean(
            training.get("gradient_checkpointing", method == "qlora"),
            "training.gradient_checkpointing",
        ),
        lora_rank=_integer(lora.get("r", 16), "lora.r", 1, 1024),
        lora_alpha=_integer(lora.get("lora_alpha", 32), "lora.lora_alpha", 1, 4096),
        lora_dropout=_dropout(lora.get("lora_dropout", 0.05)),
        target_modules=target_modules,
        quantization_bits=quantization_bits,
        quantization_type=quantization_type,
        double_quantization=double_quantization,
        compute_dtype=compute_dtype,
    )
    train_report = load_sft_dataset(train_path)
    validation_report = load_sft_dataset(validation_path)
    if train_report.sha256 == validation_report.sha256:
        raise FineTuningConfigError(
            "training and validation datasets must not contain identical bytes"
        )
    return FineTuningConfigValidationReport(
        config=config,
        train_dataset=train_report,
        validation_dataset=validation_report,
    )


def _mapping(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise FineTuningConfigError(f"{field_name} must be a mapping")
    return value


def _reject_unknown(value: dict[str, Any], field_name: str, allowed: frozenset[str]) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise FineTuningConfigError(
            f"{field_name} contains unknown field(s): " + ", ".join(sorted(unknown))
        )


def _required_string(value: Any, field_name: str, *, max_length: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise FineTuningConfigError(
            f"{field_name} must be a non-empty string of at most {max_length} characters"
        )
    return value


def _resolve_file(value: Any, field_name: str, base: Path) -> Path:
    raw = _required_string(value, field_name, max_length=4096)
    path = Path(raw).expanduser()
    resolved = path.resolve() if path.is_absolute() else (base / path).resolve()
    if not resolved.is_file():
        raise FineTuningConfigError(f"{field_name} must name an existing regular file")
    return resolved


def _resolve_output_dir(value: Any, base: Path) -> Path:
    raw = _required_string(value, "output_dir", max_length=4096)
    path = Path(raw).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def _integer(value: Any, field_name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise FineTuningConfigError(
            f"{field_name} must be an integer from {minimum} through {maximum}"
        )
    return value


def _number(value: Any, field_name: str, minimum: float, maximum: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not minimum < value <= maximum
    ):
        raise FineTuningConfigError(f"{field_name} must be finite and greater than {minimum}")
    return float(value)


def _dropout(value: Any) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 <= value < 1
    ):
        raise FineTuningConfigError(
            "lora.lora_dropout must be finite and from 0 inclusive to 1 exclusive"
        )
    return float(value)


def _boolean(value: Any, field_name: str) -> bool:
    if type(value) is not bool:
        raise FineTuningConfigError(f"{field_name} must be a boolean")
    return value


def _target_modules(value: Any) -> tuple[str, ...] | Literal["all-linear"]:
    if value == "all-linear":
        return "all-linear"
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in value)
        or len(set(value)) != len(value)
    ):
        raise FineTuningConfigError(
            "lora.target_modules must be 'all-linear' or unique module names"
        )
    return tuple(value)
