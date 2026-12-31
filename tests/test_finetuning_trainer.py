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

"""Tests for fine-tuning run metadata and safe resume validation."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import gabby.finetuning_trainer as trainer
from gabby.finetuning_config import FineTuningConfigError, load_finetuning_job_config
from gabby.finetuning_trainer import FineTuningTrainingError


def _config(tmp_path: Path) -> Path:
    (tmp_path / "train.jsonl").write_text(
        '{"messages":[{"role":"user","content":"question"},'
        '{"role":"assistant","content":"answer"}]}\n',
        encoding="utf-8",
    )
    (tmp_path / "validation.jsonl").write_text(
        '{"messages":[{"role":"user","content":"validation"},'
        '{"role":"assistant","content":"answer"}]}\n',
        encoding="utf-8",
    )
    path = tmp_path / "job.yaml"
    path.write_text(
        "version: 1\nmodel: {id: org/model, revision: pinned}\n"
        "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
        "method: lora\noutput_dir: output\n",
        encoding="utf-8",
    )
    return path


def test_run_manifest_round_trip_and_resume_validation(tmp_path: Path) -> None:
    path = _config(tmp_path)
    validation = load_finetuning_job_config(path)
    config = validation.config
    versions = {"torch": "2.0", "trl": "1.0"}
    output = config.output_dir
    output.mkdir()
    manifest = trainer._run_manifest(config, validation, versions, "resolved")
    trainer._write_run_manifest(output, manifest)

    assert trainer._read_run_manifest(output) == manifest
    trainer._validate_resume_manifest(output, config, validation)
    trainer._validate_resume_manifest(output, config, validation, versions)
    assert trainer._framework_versions("lora").keys() == {
        "torch",
        "datasets",
        "peft",
        "transformers",
        "trl",
    }
    assert trainer._framework_versions("qlora").get("bitsandbytes") is not None


def test_resume_checkpoint_requires_complete_local_checkpoint_and_matching_config(
    tmp_path: Path,
) -> None:
    path = _config(tmp_path)
    config = load_finetuning_job_config(path).config
    output = config.output_dir
    checkpoint = output / "checkpoint-8"
    checkpoint.mkdir(parents=True)
    for name in ("trainer_state.json", "optimizer.pt", "scheduler.pt"):
        (checkpoint / name).write_bytes(b"state")
    (checkpoint / "trainer_state.json").write_text('{"global_step":8}', encoding="utf-8")
    (checkpoint / "adapter_config.json").write_text(
        '{"peft_type":"LORA","base_model_name_or_path":"org/model",'
        '"revision":"pinned","r":16,"lora_alpha":32,"lora_dropout":0.05}',
        encoding="utf-8",
    )
    (checkpoint / "adapter_model.safetensors").write_bytes(b"weights")

    assert trainer._validate_resume_checkpoint(output, checkpoint, config) == checkpoint.resolve()

    (checkpoint / "trainer_state.json").write_text('{"global_step":0}', encoding="utf-8")
    with pytest.raises(FineTuningTrainingError, match="invalid trainer global_step"):
        trainer._validate_resume_checkpoint(output, checkpoint, config)


@pytest.mark.parametrize(
    "relative, message",
    [
        ("checkpoint-0", "checkpoint-N"),
        ("checkpoint-1/nested", "direct child"),
        ("missing/checkpoint-1", "unavailable"),
    ],
)
def test_resume_checkpoint_rejects_untrusted_paths(
    tmp_path: Path, relative: str, message: str
) -> None:
    config_path = _config(tmp_path)
    config = load_finetuning_job_config(config_path).config
    config.output_dir.mkdir()
    checkpoint = config.output_dir / relative
    if relative != "missing/checkpoint-1":
        checkpoint.mkdir(parents=True)
    with pytest.raises(FineTuningTrainingError, match=message):
        trainer._validate_resume_checkpoint(config.output_dir, checkpoint, config)


def test_resume_manifest_rejects_dataset_config_and_version_drift(tmp_path: Path) -> None:
    path = _config(tmp_path)
    validation = load_finetuning_job_config(path)
    config = validation.config
    output = config.output_dir
    output.mkdir()
    manifest = trainer._run_manifest(config, validation, {"torch": "1"}, None)

    for changed, expected in (
        ({**manifest, "config": {"model": "other"}}, "resume config differs"),
        ({**manifest, "datasets": {}}, "resume datasets differ"),
        ({**manifest, "version": 2}, "resume config differs"),
    ):
        (output / "training-run.json").write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(FineTuningTrainingError, match=expected):
            trainer._validate_resume_manifest(output, config, validation)

    (output / "training-run.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(FineTuningTrainingError, match="package versions differ"):
        trainer._validate_resume_manifest(output, config, validation, {"torch": "2"})


@pytest.mark.parametrize(
    "raw, message",
    [
        ("not json", "invalid JSON"),
        ("[]", "JSON object"),
        ('{"step": 1, "step": 2}', "duplicate JSON keys"),
        ('{"step": Infinity}', "invalid JSON number"),
    ],
)
def test_run_metadata_rejects_invalid_files(tmp_path: Path, raw: str, message: str) -> None:
    path = tmp_path / "metadata.json"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(FineTuningTrainingError, match=message):
        trainer._read_json_mapping(path, 1024)


def test_training_fails_before_dependency_import_when_output_exists(tmp_path: Path) -> None:
    path = _config(tmp_path)
    (tmp_path / "output").mkdir()
    with pytest.raises(FineTuningTrainingError, match="already exists"):
        trainer.train_finetuning_job(path)


def test_training_dependency_errors_are_actionable_without_leaking_causes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _config(tmp_path)

    def missing_dependency(_name: str) -> Any:
        error = ImportError("install the optional package")
        error.name = "transformers"
        raise error

    monkeypatch.setattr(cast(Any, trainer).importlib, "import_module", missing_dependency)
    with pytest.raises(FineTuningTrainingError, match="install with .*finetuning") as error:
        trainer.train_finetuning_job(path)
    assert error.value.__cause__ is None


def test_training_job_runs_with_isolated_dependency_stubs_and_writes_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _config(tmp_path)
    calls: list[dict[str, Any]] = []

    class Tokenizer:
        pad_token = None
        eos_token = "eos"

        @staticmethod
        def from_pretrained(*_args: object, **_kwargs: object) -> Tokenizer:
            return Tokenizer()

        def save_pretrained(self, output_dir: str) -> None:
            calls.append({"tokenizer_saved": output_dir})

    class ModelLoader:
        @staticmethod
        def from_pretrained(*_args: object, **kwargs: object) -> Any:
            calls.append({"model_kwargs": kwargs})
            return SimpleNamespace(config=SimpleNamespace(_commit_hash="resolved-model"))

    class Trainer:
        def __init__(self, **kwargs: object) -> None:
            calls.append({"trainer_kwargs": kwargs})

        def train(self, *, resume_from_checkpoint: str | None) -> Any:
            calls.append({"resume": resume_from_checkpoint})
            return SimpleNamespace(metrics={"loss": 0.25})

        def save_model(self, output_dir: str) -> None:
            output = Path(output_dir)
            (output / "adapter_config.json").write_text("{}", encoding="utf-8")
            (output / "adapter_model.safetensors").write_bytes(b"adapter")

        def evaluate(self) -> dict[str, float]:
            return {"eval_loss": 0.2}

        def save_metrics(self, _name: str, _metrics: object) -> None:
            calls.append({"metrics_saved": _name})

        def save_state(self) -> None:
            return None

    def load_dataset(*_args: object, **kwargs: Any) -> dict[str, list[Any]]:
        calls.append({"dataset": kwargs})
        return {"train": [], "validation": []}

    modules = {
        "torch": SimpleNamespace(float16="float16", bfloat16="bfloat16", float32="float32"),
        "datasets": SimpleNamespace(load_dataset=load_dataset),
        "peft": SimpleNamespace(LoraConfig=lambda **kwargs: kwargs),
        "transformers": SimpleNamespace(
            AutoTokenizer=Tokenizer,
            AutoModelForCausalLM=ModelLoader,
        ),
        "trl": SimpleNamespace(SFTConfig=lambda **kwargs: kwargs, SFTTrainer=Trainer),
    }
    monkeypatch.setattr(cast(Any, trainer).importlib, "import_module", lambda name: modules[name])
    monkeypatch.setattr(trainer, "_package_version", lambda package: f"{package}-v")

    report = trainer.train_finetuning_job(path)

    assert report.metrics == {"loss": 0.25, "eval": {"eval_loss": 0.2}}
    assert report.output_dir.is_dir()
    assert report.as_dict()["training_started"] is True
    saved = json.loads((report.output_dir / "training-result.json").read_text(encoding="utf-8"))
    assert saved["framework_versions"]["torch"] == "torch-v"
    run = json.loads((report.output_dir / "training-run.json").read_text(encoding="utf-8"))
    assert run["base_model_resolved_revision"] == "resolved-model"


def test_run_manifest_refuses_existing_temporary_file(tmp_path: Path) -> None:
    path = _config(tmp_path)
    validation = load_finetuning_job_config(path)
    validation.config.output_dir.mkdir()
    temporary = validation.config.output_dir / ".training-run.json.tmp"
    temporary.write_text("stale", encoding="utf-8")
    with pytest.raises(FineTuningTrainingError, match="could not be saved"):
        trainer._write_run_manifest(validation.config.output_dir, {})
    assert temporary.read_text(encoding="utf-8") == "stale"


def test_config_load_errors_are_not_misreported_as_training_errors(tmp_path: Path) -> None:
    with pytest.raises(FineTuningConfigError):
        load_finetuning_job_config(tmp_path / "missing.yaml")
