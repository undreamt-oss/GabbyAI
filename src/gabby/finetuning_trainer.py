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
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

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
            "training_started": True,
            "checks_not_performed": [
                "model licensing and terms",
                "model-specific hardware fit",
                "model quality or task suitability",
            ],
            "artifacts": [
                str(self.output_dir / "adapter_config.json"),
                str(self.output_dir / "training-result.json"),
            ],
        }


def train_finetuning_job(config_path: str | Path) -> FineTuningRunReport:
    """Run a validated SFT LoRA/QLoRA job and save its adapter locally.

    Hugging Face and PyTorch packages are imported only when this function is called. Output paths
    must not already exist so a new run can never overwrite an earlier adapter or checkpoint.
    """
    validation = load_finetuning_job_config(config_path)
    config = validation.config
    output_dir = config.output_dir
    if output_dir.exists():
        raise FineTuningTrainingError(
            "training output directory already exists; choose a new output_dir to avoid overwrite"
        )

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

    try:
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(exist_ok=False)
    except OSError:
        raise FineTuningTrainingError(
            "training output directory could not be created; verify its parent and permissions"
        ) from None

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
        train_output = trainer.train()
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
