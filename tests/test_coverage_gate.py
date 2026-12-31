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

"""Tests for the repository line-coverage CI gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.check_coverage import line_coverage_percent, main


@pytest.mark.parametrize("value", [90, 90.0, 91.5])
def test_line_coverage_reads_statement_metric(value: float) -> None:
    assert line_coverage_percent({"totals": {"percent_statements_covered": value}}) == value


@pytest.mark.parametrize(
    "report", [[], {}, {"totals": []}, {"totals": {"percent_statements_covered": True}}]
)
def test_line_coverage_rejects_malformed_reports(report: object) -> None:
    with pytest.raises(ValueError):
        line_coverage_percent(report)


def test_coverage_gate_requires_ninety_percent_and_reports_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "coverage.json"
    path.write_text(json.dumps({"totals": {"percent_statements_covered": 89.99}}), encoding="utf-8")
    assert main([str(path)]) == 1
    assert "89.99%" in capsys.readouterr().out
    path.write_text(json.dumps({"totals": {"percent_statements_covered": 90.0}}), encoding="utf-8")
    assert main([str(path)]) == 0
    assert "required: 90.00%" in capsys.readouterr().out


def test_coverage_gate_reports_invalid_path_and_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([]) == 2
    assert "Usage:" in capsys.readouterr().err
    assert main([str(tmp_path / "missing.json")]) == 2
    assert "Unable to read coverage report" in capsys.readouterr().err
