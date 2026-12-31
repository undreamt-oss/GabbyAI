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

"""Tests for safe, metadata-only PEFT adapter inspection."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gabby.finetuning_adapter import FineTuningAdapterError, inspect_finetuning_adapter


def _adapter(path: Path, *, weight: str = "adapter_model.safetensors") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "adapter_config.json").write_text(
        json.dumps(
            {
                "peft_type": "LORA",
                "base_model_name_or_path": "org/model",
                "revision": "base-revision",
                "r": 8,
                "lora_alpha": 16,
                "lora_dropout": 0.1,
                "target_modules": ["q_proj", "v_proj"],
            }
        ),
        encoding="utf-8",
    )
    (path / weight).write_bytes(b"weights")
    return path


def test_inspect_adapter_reports_fingerprint_and_does_not_load_model(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path / "adapter")

    report = inspect_finetuning_adapter(adapter)

    assert report.base_model_id == "org/model"
    assert report.base_model_revision == "base-revision"
    assert report.rank == 8
    assert report.target_modules == ("q_proj", "v_proj")
    assert report.weight_bytes == len(b"weights")
    assert len(report.weight_sha256) == 64
    assert report.training_provenance is None
    assert report.warnings
    assert report.as_dict()["model_loaded"] is False


def test_inspect_adapter_reads_and_sanitizes_training_provenance(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path / "adapter")
    (adapter / "training-result.json").write_text(
        json.dumps(
            {
                "version": 1,
                "config": {
                    "method": "qlora",
                    "model": {"id": "org/model", "revision": "base-revision"},
                    "lora": {
                        "r": 8,
                        "lora_alpha": 16,
                        "lora_dropout": 0.1,
                        "target_modules": ["q_proj", "v_proj"],
                    },
                },
                "train_dataset_sha256": "a" * 64,
                "validation_dataset_sha256": "b" * 64,
                "framework_versions": {"gabby": "1.0", "unknown": 7},
            }
        ),
        encoding="utf-8",
    )

    report = inspect_finetuning_adapter(adapter)

    assert report.method == "qlora"
    assert report.training_provenance is not None
    assert report.training_provenance["framework_versions"] == {"gabby": "1.0"}
    assert not report.warnings


@pytest.mark.parametrize(
    "config, message",
    [
        ({"peft_type": "ADALORA"}, "only PEFT LoRA"),
        ({"peft_type": "LORA"}, "identify its base model"),
        ({"peft_type": "LORA", "base_model_name_or_path": "model", "r": True}, "r must be"),
        ({"peft_type": "LORA", "base_model_name_or_path": "model", "r": 1}, "lora_alpha must be"),
        (
            {
                "peft_type": "LORA",
                "base_model_name_or_path": "model",
                "r": 1,
                "lora_alpha": 1,
                "lora_dropout": 1,
            },
            "lora_dropout",
        ),
    ],
)
def test_inspect_adapter_rejects_invalid_adapter_metadata(
    tmp_path: Path, config: dict[str, object], message: str
) -> None:
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text(json.dumps(config), encoding="utf-8")
    (adapter / "adapter_model.safetensors").write_bytes(b"weights")

    with pytest.raises(FineTuningAdapterError, match=message):
        inspect_finetuning_adapter(adapter)


@pytest.mark.parametrize(
    "raw, message",
    [
        ("[]", "JSON object"),
        ("{", "valid UTF-8 JSON"),
        ('{"a": 1, "a": 2}', "repeats key"),
        ('{"value": NaN}', "unsupported numeric constant NaN"),
    ],
)
def test_inspect_adapter_rejects_invalid_json_metadata(
    tmp_path: Path, raw: str, message: str
) -> None:
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text(raw, encoding="utf-8")
    with pytest.raises(FineTuningAdapterError, match=message):
        inspect_finetuning_adapter(adapter)


def test_inspect_adapter_rejects_missing_empty_ambiguous_and_invalid_weight_files(
    tmp_path: Path,
) -> None:
    adapter = _adapter(tmp_path / "missing")
    (adapter / "adapter_model.safetensors").unlink()
    with pytest.raises(FineTuningAdapterError, match="exactly one"):
        inspect_finetuning_adapter(adapter)

    adapter = _adapter(tmp_path / "empty")
    (adapter / "adapter_model.safetensors").write_bytes(b"")
    with pytest.raises(FineTuningAdapterError, match="must not be empty"):
        inspect_finetuning_adapter(adapter)

    adapter = _adapter(tmp_path / "ambiguous")
    (adapter / "adapter_model.bin").write_bytes(b"second format")
    with pytest.raises(FineTuningAdapterError, match="exactly one"):
        inspect_finetuning_adapter(adapter)


def test_inspect_adapter_includes_provenance_mismatch_warnings(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path / "adapter")
    (adapter / "training-result.json").write_text(
        json.dumps({"config": {"model": {"id": "other/model"}, "method": "full"}}),
        encoding="utf-8",
    )

    report = inspect_finetuning_adapter(adapter)

    assert report.method == "unknown"
    assert any("different base model" in warning for warning in report.warnings)
    assert any("recognized SFT method" in warning for warning in report.warnings)
    assert any("LoRA settings" in warning for warning in report.warnings)
