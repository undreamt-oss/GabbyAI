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

"""Read-only local environment checks for a declarative fine-tuning job."""

from __future__ import annotations

import importlib
import os
import shutil
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .finetuning_config import FineTuningJobConfig, load_finetuning_job_config

_TRAINING_PACKAGES = ("torch", "transformers", "peft", "trl")


@dataclass(frozen=True)
class FineTuningPreflightReport:
    """Local prerequisites and resource facts without claiming model fit."""

    config: FineTuningJobConfig
    status: str
    packages: dict[str, str | None]
    missing_packages: tuple[str, ...]
    accelerator: dict[str, Any]
    host_memory_bytes: int | None
    output_disk_free_bytes: int | None
    checks_not_performed: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        """Return a stable JSON-serializable report without credentials or dataset contents."""
        return {
            "config": self.config.as_dict(),
            "status": self.status,
            "model_fit_confirmed": False,
            "training_started": False,
            "packages": self.packages,
            "missing_packages": list(self.missing_packages),
            "accelerator": self.accelerator,
            "host_memory_bytes": self.host_memory_bytes,
            "output_disk_free_bytes": self.output_disk_free_bytes,
            "checks_not_performed": list(self.checks_not_performed),
        }


def inspect_finetuning_environment(
    config_path: str | Path,
) -> FineTuningPreflightReport:
    """Inspect local training prerequisites; never download models or start training."""
    validation = load_finetuning_job_config(config_path)
    config = validation.config
    required = list(_TRAINING_PACKAGES)
    if config.method == "qlora":
        required.append("bitsandbytes")
    packages = {name: _installed_version(name) for name in required}
    missing = tuple(name for name, installed in packages.items() if installed is None)
    accelerator = _inspect_accelerator(packages.get("torch") is not None)
    return FineTuningPreflightReport(
        config=config,
        status="missing-local-dependencies" if missing else "local-dependencies-present",
        packages=packages,
        missing_packages=missing,
        accelerator=accelerator,
        host_memory_bytes=_host_memory_bytes(),
        output_disk_free_bytes=_disk_free_bytes(config.output_dir),
        checks_not_performed=(
            "model availability, revision, and license terms",
            "model architecture, parameter count, and model-specific VRAM estimate",
            "chat-template and target-module compatibility",
            "runtime GPU kernel and quantization compatibility",
            "Hub authentication or access approval",
        ),
    )


def _installed_version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _inspect_accelerator(torch_installed: bool) -> dict[str, Any]:
    if not torch_installed:
        return {"kind": "unknown", "devices": [], "reason": "PyTorch is not installed"}
    try:
        torch = importlib.import_module("torch")
    except Exception as exc:  # Optional binary packages can fail at import time.
        return {
            "kind": "unknown",
            "devices": [],
            "reason": f"PyTorch could not be imported ({type(exc).__name__})",
        }

    devices: list[dict[str, Any]] = []
    try:
        cuda_available = bool(torch.cuda.is_available())
    except Exception:
        cuda_available = False
    if cuda_available:
        try:
            device_count = int(torch.cuda.device_count())
        except Exception:
            device_count = 0
        for index in range(max(0, device_count)):
            try:
                properties = torch.cuda.get_device_properties(index)
                devices.append(
                    {
                        "kind": "cuda",
                        "index": index,
                        "name": str(properties.name),
                        "memory_total_bytes": int(properties.total_memory),
                    }
                )
            except Exception:
                devices.append({"kind": "cuda", "index": index, "details": "unavailable"})
        return {"kind": "cuda", "devices": devices}

    try:
        mps_available = bool(torch.backends.mps.is_available())
    except Exception:
        mps_available = False
    if mps_available:
        return {
            "kind": "mps",
            "devices": [{"kind": "mps", "memory_total_bytes": None}],
        }
    return {"kind": "cpu", "devices": [{"kind": "cpu", "memory_total_bytes": None}]}


def _host_memory_bytes() -> int | None:
    try:
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        page_count = int(os.sysconf("SC_PHYS_PAGES"))
        return page_size * page_count
    except (AttributeError, OSError, ValueError):
        return None


def _disk_free_bytes(path: Path) -> int | None:
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    try:
        return int(shutil.disk_usage(candidate).free)
    except OSError:
        return None
