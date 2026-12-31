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

"""Tests for strict, offline fine-tuning configuration validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from gabby.finetuning_config import FineTuningConfigError, load_finetuning_job_config


def _write_dataset(path: Path, user: str, answer: str) -> None:
    path.write_text(
        '{"messages":[{"role":"user","content":"'
        + user
        + '"},{"role":"assistant","content":"'
        + answer
        + '"}]}\n',
        encoding="utf-8",
    )


def _config(tmp_path: Path, *, method: str = "lora", extra: str = "") -> Path:
    _write_dataset(tmp_path / "train.jsonl", "question", "training answer")
    _write_dataset(tmp_path / "validation.jsonl", "validation question", "validation answer")
    path = tmp_path / "job.yaml"
    path.write_text(
        "version: 1\n"
        "model:\n  id: org/model\n  revision: commit-sha\n  dtype: float16\n"
        "dataset:\n  train: train.jsonl\n  validation: validation.jsonl\n"
        f"method: {method}\noutput_dir: output\n" + extra,
        encoding="utf-8",
    )
    return path


def test_load_finetuning_config_normalizes_lora_and_summarizes_safely(tmp_path: Path) -> None:
    path = _config(
        tmp_path, extra="training:\n  seed: 7\nlora:\n  target_modules: [q_proj, v_proj]\n"
    )

    report = load_finetuning_job_config(path)

    assert report.config.model_id == "org/model"
    assert report.config.model_revision == "commit-sha"
    assert report.config.method == "lora"
    assert report.config.target_modules == ("q_proj", "v_proj")
    assert report.config.seed == 7
    assert "quantization" not in report.config.as_dict()
    assert report.as_dict()["training_started"] is False
    assert report.train_dataset.example_count == 1


def test_load_finetuning_config_validates_qlora_defaults_and_serializes_quantization(
    tmp_path: Path,
) -> None:
    report = load_finetuning_job_config(
        _config(tmp_path, method="qlora", extra="quantization:\n  bits: 4\n")
    )

    assert report.config.gradient_checkpointing is True
    assert report.config.quantization_bits == 4
    assert report.config.quantization_type == "nf4"
    assert report.config.double_quantization is True
    assert report.config.as_dict()["quantization"]["compute_dtype"] == "bfloat16"


@pytest.mark.parametrize(
    "contents, message",
    [
        ("", "YAML mapping"),
        ("[]\n", "YAML mapping"),
        ("version: 2\n", "version: 1"),
        ("version: 1\nversion: 1\n", "repeats key"),
        ("version: 1\nunknown: true\n", "unknown field"),
        ("version: 1\nmodel: []\n", "model must be a mapping"),
        ("version: 1\nmodel: {id: replace-with-model}\n", "must be replaced"),
        ("version: 1\nmodel: {id: '  '}\n", "model.id must be a non-empty"),
        ("version: 1\nmodel: {id: org/model, dtype: int8}\n", "model.dtype must be"),
        ("version: 1\nmodel: {id: org/model, extra: x}\n", "model contains unknown"),
        ("version: 1\nmodel: {id: org/model}\ndataset: {}\n", "dataset.train"),
        (
            "version: 1\nmodel: {id: org/model}\ndataset: {train: missing, validation: missing}\n",
            "existing regular file",
        ),
        (
            "version: 1\nmodel: {id: org/model}\n"
            "dataset: {train: train.jsonl, validation: train.jsonl}\n"
            "method: lora\noutput_dir: out\n",
            "different files",
        ),
        (
            "version: 1\nmodel: {id: org/model}\n"
            "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
            "method: full\noutput_dir: out\n",
            "method must be",
        ),
        (
            "version: 1\nmodel: {id: org/model}\n"
            "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
            "method: lora\noutput_dir: out\ntraining: {unknown: 1}\n",
            "training contains unknown",
        ),
        (
            "version: 1\nmodel: {id: org/model}\n"
            "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
            "method: lora\noutput_dir: out\nlora: {unknown: 1}\n",
            "lora contains unknown",
        ),
        (
            "version: 1\nmodel: {id: org/model}\n"
            "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
            "method: lora\noutput_dir: out\nquantization: {bits: 4}\n",
            "only supported when method is 'qlora'",
        ),
    ],
)
def test_load_finetuning_config_rejects_invalid_yaml_contracts(
    tmp_path: Path, contents: str, message: str
) -> None:
    _write_dataset(tmp_path / "train.jsonl", "question", "answer")
    _write_dataset(tmp_path / "validation.jsonl", "question two", "answer two")
    path = tmp_path / "invalid.yaml"
    path.write_text(contents, encoding="utf-8")

    with pytest.raises(FineTuningConfigError, match=message):
        load_finetuning_job_config(path)


@pytest.mark.parametrize(
    "field_value, message",
    [
        ("num_train_epochs: 0", "training.num_train_epochs"),
        ("per_device_train_batch_size: true", "training.per_device_train_batch_size"),
        ("gradient_accumulation_steps: 0", "training.gradient_accumulation_steps"),
        ("learning_rate: 0", "training.learning_rate"),
        ("max_length: 7", "training.max_length"),
        ("logging_steps: 0", "training.logging_steps"),
        ("seed: -1", "training.seed"),
        ('gradient_checkpointing: "yes"', "training.gradient_checkpointing must be a boolean"),
    ],
)
def test_load_finetuning_config_validates_training_fields(
    tmp_path: Path, field_value: str, message: str
) -> None:
    path = _config(tmp_path, extra=f"training:\n  {field_value}\n")
    with pytest.raises(FineTuningConfigError, match=message):
        load_finetuning_job_config(path)


@pytest.mark.parametrize(
    "lora_fields, message",
    [
        ("r: 0", "lora.r"),
        ("lora_alpha: 0", "lora.lora_alpha"),
        ("lora_dropout: 1", "lora.lora_dropout"),
        ("target_modules: []", "target_modules"),
        ("target_modules: [q_proj, q_proj]", "target_modules"),
        ("target_modules: [q_proj, 1]", "target_modules"),
    ],
)
def test_load_finetuning_config_validates_lora_fields(
    tmp_path: Path, lora_fields: str, message: str
) -> None:
    path = _config(tmp_path, extra=f"lora:\n  {lora_fields}\n")
    with pytest.raises(FineTuningConfigError, match=message):
        load_finetuning_job_config(path)


@pytest.mark.parametrize(
    "quant_fields, message",
    [
        ("bits: 8", "requires quantization.bits: 4"),
        ("type: int8", "quantization.type"),
        ('double_quantization: "yes"', "quantization.double_quantization must be a boolean"),
        ("compute_dtype: int8", "quantization.compute_dtype"),
        ("unknown: true", "quantization contains unknown"),
    ],
)
def test_load_finetuning_config_validates_quantization_fields(
    tmp_path: Path, quant_fields: str, message: str
) -> None:
    path = _config(tmp_path, method="qlora", extra=f"quantization:\n  {quant_fields}\n")
    with pytest.raises(FineTuningConfigError, match=message):
        load_finetuning_job_config(path)
