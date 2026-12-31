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

"""Ensure cross-platform test jobs execute and retain their test reports."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import yaml

from scripts.check_workflows import (
    LINUX_PYTEST_COMMAND,
    NON_LINUX_PYTEST_COMMAND,
    platform_test_reporting_errors,
)

ROOT = Path(__file__).resolve().parents[1]


def _platform_job() -> dict[str, Any]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    return cast(dict[str, Any], deepcopy(workflow["jobs"]["platform"]))


def _step_with_run(job: dict[str, Any], command: str) -> dict[str, Any]:
    return cast(dict[str, Any], next(step for step in job["steps"] if step.get("run") == command))


def _upload_step(job: dict[str, Any]) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        next(step for step in job["steps"] if step.get("name") == "Upload platform test results"),
    )


def test_platform_tests_pair_commands_with_complementary_os_conditions() -> None:
    assert platform_test_reporting_errors(_platform_job()) == []


def test_platform_tests_reject_duplicate_linux_condition() -> None:
    job = _platform_job()
    step = _step_with_run(job, NON_LINUX_PYTEST_COMMAND)
    step["if"] = "runner.os == 'Linux'"

    errors = platform_test_reporting_errors(job)

    assert "CI platform pytest command must use condition \"runner.os != 'Linux'\"." in errors


def test_platform_tests_reject_disabled_test_step() -> None:
    job = _platform_job()
    step = _step_with_run(
        job,
        LINUX_PYTEST_COMMAND,
    )
    step["if"] = False

    errors = platform_test_reporting_errors(job)

    assert "CI platform pytest command must use condition \"runner.os == 'Linux'\"." in errors


def test_platform_results_upload_rejects_disabled_condition() -> None:
    job = _platform_job()
    _upload_step(job)["if"] = False

    errors = platform_test_reporting_errors(job)

    assert "CI platform test results upload step must run with if: always()." in errors


def test_platform_results_upload_fails_when_junit_report_is_missing() -> None:
    job = _platform_job()
    _upload_step(job)["with"]["if-no-files-found"] = "ignore"

    errors = platform_test_reporting_errors(job)

    assert "CI platform test results upload input 'if-no-files-found' must be 'error'." in errors
