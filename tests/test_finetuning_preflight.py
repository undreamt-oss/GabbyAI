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

"""Tests for read-only local fine-tuning environment inspection."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from gabby import finetuning_preflight
from gabby.finetuning_config import FineTuningConfigError


def _config(tmp_path: Path, method: str = "lora") -> Path:
    (tmp_path / "train.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q"},{"role":"assistant","content":"a"}]}\n',
        encoding="utf-8",
    )
    (tmp_path / "validation.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q2"},{"role":"assistant","content":"a2"}]}\n',
        encoding="utf-8",
    )
    path = tmp_path / "job.yaml"
    path.write_text(
        "version: 1\nmodel: {id: org/model}\n"
        "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
        f"method: {method}\noutput_dir: output\n",
        encoding="utf-8",
    )
    return path


def test_inspect_finetuning_environment_reports_missing_dependencies_without_training(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(finetuning_preflight, "version", lambda _name: None)
    report = finetuning_preflight.inspect_finetuning_environment(_config(tmp_path, "qlora"))

    assert report.status == "missing-local-dependencies"
    assert report.missing_packages == ("torch", "transformers", "peft", "trl", "bitsandbytes")
    assert report.accelerator["reason"] == "PyTorch is not installed"
    assert report.host_memory_bytes is None or report.host_memory_bytes > 0
    assert report.output_disk_free_bytes is not None
    assert report.as_dict()["training_started"] is False
    assert report.as_dict()["model_fit_confirmed"] is False


def test_inspect_finetuning_environment_reports_present_packages_and_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(finetuning_preflight, "version", lambda _name: "1.2.3")
    torch = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    report = finetuning_preflight.inspect_finetuning_environment(_config(tmp_path))

    assert report.status == "local-dependencies-present"
    assert set(report.packages) == {"torch", "transformers", "peft", "trl"}
    assert report.accelerator == {
        "kind": "cpu",
        "devices": [{"kind": "cpu", "memory_total_bytes": None}],
    }


def test_inspect_accelerator_handles_import_cuda_mps_and_device_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert finetuning_preflight._inspect_accelerator(False)["kind"] == "unknown"

    def fail_import(_name: str) -> Any:
        raise RuntimeError("binary mismatch")

    preflight_module = cast(Any, finetuning_preflight)
    monkeypatch.setattr(preflight_module.importlib, "import_module", fail_import)
    assert "RuntimeError" in finetuning_preflight._inspect_accelerator(True)["reason"]

    cuda = SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 2,
        get_device_properties=lambda index: (
            SimpleNamespace(name="GPU", total_memory=4096)
            if index == 0
            else (_ for _ in ()).throw(OSError())
        ),
    )
    monkeypatch.setattr(
        preflight_module.importlib,
        "import_module",
        lambda _name: SimpleNamespace(cuda=cuda),
    )
    devices = finetuning_preflight._inspect_accelerator(True)["devices"]
    assert devices[0]["name"] == "GPU"
    assert devices[1]["details"] == "unavailable"

    mps = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: False),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
    )
    monkeypatch.setattr(preflight_module.importlib, "import_module", lambda _name: mps)
    assert finetuning_preflight._inspect_accelerator(True)["kind"] == "mps"


def test_preflight_helpers_return_none_on_unsupported_host_queries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        cast(Any, finetuning_preflight).os,
        "sysconf",
        lambda _name: (_ for _ in ()).throw(OSError()),
        raising=False,
    )
    assert finetuning_preflight._host_memory_bytes() is None
    monkeypatch.setattr(
        cast(Any, finetuning_preflight).shutil,
        "disk_usage",
        lambda _path: (_ for _ in ()).throw(OSError()),
    )
    assert finetuning_preflight._disk_free_bytes(tmp_path / "missing" / "child") is None


def test_preflight_rejects_invalid_training_config(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config.write_text("version: invalid\n", encoding="utf-8")
    with pytest.raises(FineTuningConfigError):
        finetuning_preflight.inspect_finetuning_environment(config)
