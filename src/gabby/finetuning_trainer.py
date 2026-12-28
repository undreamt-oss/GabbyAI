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

"""Optional Hugging Face SFT training runner for existing foundation models."""

from __future__ import annotations

import importlib
import json
import os
import re
import stat
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .finetuning_adapter import inspect_finetuning_adapter
from .finetuning_config import FineTuningJobConfig, load_finetuning_job_config


class FineTuningTrainingError(RuntimeError):
    """A training job could not start or finish safely."""


@dataclass(frozen=True)
class FineTuningRunReport:
    """Summary of an SFT run and its local adapter output."""

    config: FineTuningJobConfig
    train_example_count: int
    validation_example_count: int
    train_dataset_sha256: str
    validation_dataset_sha256: str
    framework_versions: dict[str, str]
    metrics: dict[str, Any]
    output_dir: Path
    resumed_from_checkpoint: Path | None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable run summary without dataset contents or secrets."""
        return {
            "config": self.config.as_dict(),
            "train_example_count": self.train_example_count,
            "validation_example_count": self.validation_example_count,
            "train_dataset_sha256": self.train_dataset_sha256,
            "validation_dataset_sha256": self.validation_dataset_sha256,
            "framework_versions": self.framework_versions,
            "metrics": self.metrics,
            "output_dir": str(self.output_dir),
            "resumed_from_checkpoint": (
                str(self.resumed_from_checkpoint) if self.resumed_from_checkpoint else None
            ),
            "training_started": True,
            "checks_not_performed": [
                "model licensing and terms",
                "model-specific hardware fit",
                "model quality or task suitability",
            ],
            "artifacts": [
                str(self.output_dir / "adapter_config.json"),
                str(self.output_dir / "training-run.json"),
                str(self.output_dir / "training-result.json"),
            ],
        }


def train_finetuning_job(
    config_path: str | Path,
    *,
    resume_from_checkpoint: str | Path | None = None,
) -> FineTuningRunReport:
    """Run a validated SFT LoRA/QLoRA job and save its adapter locally.

    Hugging Face and PyTorch packages are imported only when this function is called. A new run
    requires a nonexistent output directory; resumes require a complete checkpoint with matching
    local run provenance.
    """
    validation = load_finetuning_job_config(config_path)
    config = validation.config
    output_dir = config.output_dir
    checkpoint_path = (
        _validate_resume_checkpoint(output_dir, resume_from_checkpoint, config)
        if resume_from_checkpoint is not None
        else None
    )
    if resume_from_checkpoint is None and output_dir.exists():
        raise FineTuningTrainingError(
            "training output directory already exists; choose a new output_dir to avoid overwrite"
        )
    if checkpoint_path is not None:
        if (output_dir / "training-result.json").exists():
            raise FineTuningTrainingError(
                "training output already has a completed result; use a new output_dir"
            )
        _validate_resume_manifest(output_dir, config, validation)

    try:
        torch = importlib.import_module("torch")
        datasets = importlib.import_module("datasets")
        peft = importlib.import_module("peft")
        transformers = importlib.import_module("transformers")
        trl = importlib.import_module("trl")
        bitsandbytes_config = getattr(transformers, "BitsAndBytesConfig", None)
        if config.method == "qlora" and not callable(bitsandbytes_config):
            raise FineTuningTrainingError(
                "installed Transformers does not expose BitsAndBytesConfig; upgrade the "
                "finetuning extras"
            )
    except ImportError as exc:
        package = exc.name or "a fine-tuning dependency"
        extras = "finetuning,qlora" if config.method == "qlora" else "finetuning"
        raise FineTuningTrainingError(
            f"cannot import {package}; install with `pip install 'gabby-ai[{extras}]'`"
        ) from None

    framework_versions = _framework_versions(config.method)
    if checkpoint_path is None:
        try:
            output_dir.parent.mkdir(parents=True, exist_ok=True)
            output_dir.mkdir(exist_ok=False)
        except OSError:
            raise FineTuningTrainingError(
                "training output directory could not be created; verify its parent and permissions"
            ) from None
    else:
        _validate_resume_manifest(output_dir, config, validation, framework_versions)

    try:
        dataset_dict = datasets.load_dataset(
            "json",
            data_files={
                "train": str(config.train_dataset),
                "validation": str(config.validation_dataset),
            },
        )
        current_validation = load_finetuning_job_config(config_path)
        if (
            current_validation.config != config
            or current_validation.train_dataset.sha256 != validation.train_dataset.sha256
            or current_validation.validation_dataset.sha256
            != validation.validation_dataset.sha256
        ):
            raise FineTuningTrainingError(
                "training configuration or dataset changed while preparing the run; restart it"
            )

        tokenizer = transformers.AutoTokenizer.from_pretrained(
            config.model_id,
            revision=config.model_revision,
        )
        if tokenizer.pad_token is None:
            if tokenizer.eos_token is None:
                raise FineTuningTrainingError(
                    "model tokenizer has no padding or end-of-sequence token"
                )
            tokenizer.pad_token = tokenizer.eos_token

        model_kwargs: dict[str, Any] = {"revision": config.model_revision}
        model_kwargs["dtype"] = (
            "auto" if config.model_dtype == "auto" else getattr(torch, config.model_dtype)
        )
        if config.method == "qlora":
            if not callable(bitsandbytes_config):
                raise FineTuningTrainingError(
                    "installed Transformers does not expose BitsAndBytesConfig"
                )
            quantization_factory: Any = bitsandbytes_config
            quantization = quantization_factory(
                load_in_4bit=True,
                bnb_4bit_quant_type=config.quantization_type,
                bnb_4bit_use_double_quant=config.double_quantization,
                bnb_4bit_compute_dtype=getattr(torch, config.compute_dtype or "bfloat16"),
            )
            model_kwargs["quantization_config"] = quantization

        model = transformers.AutoModelForCausalLM.from_pretrained(
            config.model_id,
            **model_kwargs,
        )
        resolved_revision = getattr(getattr(model, "config", None), "_commit_hash", None)
        if not isinstance(resolved_revision, str) or not resolved_revision:
            resolved_revision = config.model_revision
        if checkpoint_path is not None:
            previous_manifest = _read_run_manifest(output_dir)
            previous_revision = previous_manifest.get("base_model_resolved_revision")
            if previous_revision is not None and previous_revision != resolved_revision:
                raise FineTuningTrainingError(
                    "resolved base-model revision differs from the saved checkpoint; "
                    "pin the original model revision"
                )
        else:
            _write_run_manifest(
                output_dir,
                _run_manifest(config, validation, framework_versions, resolved_revision),
            )
        if config.method == "qlora":
            model = peft.prepare_model_for_kbit_training(model)

        lora_config = peft.LoraConfig(
            r=config.lora_rank,
            lora_alpha=config.lora_alpha,
            lora_dropout=config.lora_dropout,
            target_modules=(
                config.target_modules
                if isinstance(config.target_modules, str)
                else list(config.target_modules)
            ),
            revision=config.model_revision,
            bias="none",
            task_type="CAUSAL_LM",
        )
        training_args = trl.SFTConfig(
            output_dir=str(output_dir),
            num_train_epochs=config.num_train_epochs,
            per_device_train_batch_size=config.per_device_train_batch_size,
            per_device_eval_batch_size=config.per_device_train_batch_size,
            gradient_accumulation_steps=config.gradient_accumulation_steps,
            learning_rate=config.learning_rate,
            max_length=config.max_length,
            logging_steps=config.logging_steps,
            gradient_checkpointing=config.gradient_checkpointing,
            eval_strategy="epoch",
            save_strategy="epoch",
            report_to="none",
            push_to_hub=False,
            seed=config.seed,
        )
        trainer = trl.SFTTrainer(
            model=model,
            args=training_args,
            train_dataset=dataset_dict["train"],
            eval_dataset=dataset_dict["validation"],
            processing_class=tokenizer,
            peft_config=lora_config,
        )
        train_output = trainer.train(
            resume_from_checkpoint=str(checkpoint_path) if checkpoint_path else None
        )
        trainer.save_model(str(output_dir))
        tokenizer.save_pretrained(str(output_dir))
        metrics = dict(train_output.metrics)
        metrics["eval"] = trainer.evaluate()
        trainer.save_metrics("train", train_output.metrics)
        trainer.save_metrics("eval", metrics["eval"])
        trainer.save_state()
        report = FineTuningRunReport(
            config=config,
            train_example_count=validation.train_dataset.example_count,
            validation_example_count=validation.validation_dataset.example_count,
            train_dataset_sha256=validation.train_dataset.sha256,
            validation_dataset_sha256=validation.validation_dataset.sha256,
            framework_versions={
                name: _package_version(name)
                for name in (
                    "torch",
                    "datasets",
                    "peft",
                    "transformers",
                    "trl",
                    *(('bitsandbytes',) if config.method == "qlora" else ()),
                )
            },
            metrics=metrics,
            output_dir=output_dir,
            resumed_from_checkpoint=checkpoint_path,
        )
        result_path = output_dir / "training-result.json"
        with result_path.open("x", encoding="utf-8") as stream:
            json.dump(report.as_dict(), stream, ensure_ascii=True, sort_keys=True, indent=2)
            stream.write("\n")
        return report
    except FineTuningTrainingError:
        raise
    except Exception as exc:
        detail = " ".join(str(exc).split())[:512]
        if not detail:
            detail = "no additional details available"
        raise FineTuningTrainingError(
            f"fine-tuning job failed ({type(exc).__name__}): {detail}; "
            f"partial outputs, if any, are in {output_dir}"
        ) from None


def _package_version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "unknown"


def _framework_versions(method: str) -> dict[str, str]:
    packages: tuple[str, ...] = ("torch", "datasets", "peft", "transformers", "trl")
    if method == "qlora":
        packages += ("bitsandbytes",)
    return {name: _package_version(name) for name in packages}


def _validate_resume_checkpoint(
    output_dir: Path,
    resume_from_checkpoint: str | Path,
    config: FineTuningJobConfig,
) -> Path:
    try:
        resolved_output = output_dir.resolve(strict=True)
        checkpoint = Path(resume_from_checkpoint).expanduser().resolve(strict=True)
    except OSError:
        raise FineTuningTrainingError(
            "resume checkpoint or output directory is unavailable"
        ) from None
    if not resolved_output.is_dir() or checkpoint.parent != resolved_output:
        raise FineTuningTrainingError(
            "resume checkpoint must be a direct child of the configured output_dir"
        )
    if not re.fullmatch(r"checkpoint-[1-9][0-9]*", checkpoint.name):
        raise FineTuningTrainingError("resume path must name a Trainer checkpoint-N directory")
    try:
        checkpoint_is_directory = stat.S_ISDIR(checkpoint.lstat().st_mode)
    except OSError:
        checkpoint_is_directory = False
    if not checkpoint_is_directory:
        raise FineTuningTrainingError("resume checkpoint must be a regular directory")
    for name in ("trainer_state.json", "optimizer.pt", "scheduler.pt", "adapter_config.json"):
        file_path = checkpoint / name
        if not _is_nonempty_regular_file(file_path):
            raise FineTuningTrainingError(f"resume checkpoint is missing required file {name}")
    adapter_weights = [
        checkpoint / name
        for name in ("adapter_model.safetensors", "adapter_model.bin")
        if _is_regular_file(checkpoint / name)
    ]
    if len(adapter_weights) != 1 or not _is_nonempty_regular_file(adapter_weights[0]):
        raise FineTuningTrainingError("resume checkpoint is missing its PEFT adapter weights")
    adapter = inspect_finetuning_adapter(checkpoint)
    if (
        adapter.base_model_id != config.model_id
        or adapter.base_model_revision != config.model_revision
        or adapter.rank != config.lora_rank
        or adapter.alpha != config.lora_alpha
        or adapter.dropout != config.lora_dropout
    ):
        raise FineTuningTrainingError(
            "resume checkpoint PEFT metadata differs from the configured model or LoRA settings"
        )
    state = _read_json_mapping(checkpoint / "trainer_state.json", 16 * 1024 * 1024)
    global_step = state.get("global_step")
    if type(global_step) is not int or global_step < 1:
        raise FineTuningTrainingError("resume checkpoint has an invalid trainer global_step")
    return checkpoint


def _validate_resume_manifest(
    output_dir: Path,
    config: FineTuningJobConfig,
    validation: Any,
    framework_versions: dict[str, str] | None = None,
) -> None:
    manifest = _read_run_manifest(output_dir)
    expected_datasets = {
        "train": {
            "example_count": validation.train_dataset.example_count,
            "sha256": validation.train_dataset.sha256,
        },
        "validation": {
            "example_count": validation.validation_dataset.example_count,
            "sha256": validation.validation_dataset.sha256,
        },
    }
    if manifest.get("version") != 1 or manifest.get("config") != config.as_dict():
        raise FineTuningTrainingError(
            "resume config differs from the saved run; use the original config"
        )
    if manifest.get("datasets") != expected_datasets:
        raise FineTuningTrainingError(
            "resume datasets differ from the saved run; restore the original dataset files"
        )
    if framework_versions is not None and manifest.get("framework_versions") != framework_versions:
        raise FineTuningTrainingError(
            "installed fine-tuning package versions differ from the saved run"
        )


def _run_manifest(
    config: FineTuningJobConfig,
    validation: Any,
    framework_versions: dict[str, str],
    resolved_revision: str | None,
) -> dict[str, Any]:
    return {
        "version": 1,
        "config": config.as_dict(),
        "datasets": {
            "train": {
                "example_count": validation.train_dataset.example_count,
                "sha256": validation.train_dataset.sha256,
            },
            "validation": {
                "example_count": validation.validation_dataset.example_count,
                "sha256": validation.validation_dataset.sha256,
            },
        },
        "framework_versions": framework_versions,
        "base_model_resolved_revision": resolved_revision,
    }


def _write_run_manifest(output_dir: Path, manifest: dict[str, Any]) -> None:
    target = output_dir / "training-run.json"
    temporary = output_dir / ".training-run.json.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, ensure_ascii=True, sort_keys=True, indent=2)
            stream.write("\n")
        os.replace(temporary, target)
    except OSError:
        raise FineTuningTrainingError("training run manifest could not be saved") from None


def _read_run_manifest(output_dir: Path) -> dict[str, Any]:
    return _read_json_mapping(output_dir / "training-run.json", 1024 * 1024)


def _read_json_mapping(path: Path, limit: int) -> dict[str, Any]:
    if not _is_regular_file(path):
        raise FineTuningTrainingError("saved run metadata must be a regular file")
    try:
        with path.open("rb") as stream:
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise FineTuningTrainingError("saved run metadata exceeds its size limit")
        value = json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except FineTuningTrainingError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise FineTuningTrainingError("saved run metadata is invalid JSON") from None
    if not isinstance(value, dict):
        raise FineTuningTrainingError("saved run metadata must contain a JSON object")
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise FineTuningTrainingError("saved run metadata contains duplicate JSON keys")
        value[key] = item
    return value


def _reject_constant(value: str) -> None:
    raise FineTuningTrainingError("saved run metadata contains an invalid JSON number")


def _is_regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _is_nonempty_regular_file(path: Path) -> bool:
    if not _is_regular_file(path):
        return False
    try:
        return path.stat().st_size > 0
    except OSError:
        return False
