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

"""Enforce the repository-wide executable line coverage target from coverage.py JSON."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

MINIMUM_LINE_COVERAGE = 90.0


def line_coverage_percent(report: Any) -> float:
    """Return statement coverage from a coverage.py JSON document."""
    if not isinstance(report, dict):
        raise ValueError("coverage report must be a JSON object")
    totals = report.get("totals")
    if not isinstance(totals, dict):
        raise ValueError("coverage report must contain totals")
    value = totals.get("percent_statements_covered")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("coverage report must contain a numeric statement coverage total")
    return float(value)


def main(arguments: list[str] | None = None) -> int:
    """Read a coverage JSON file and fail when statement coverage is below 90%."""
    paths = sys.argv[1:] if arguments is None else arguments
    if len(paths) != 1:
        print("Usage: check_coverage.py COVERAGE_JSON", file=sys.stderr)
        return 2
    try:
        report = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
        percent = line_coverage_percent(report)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"Unable to read coverage report: {exc}", file=sys.stderr)
        return 2
    print(f"Repository line coverage: {percent:.2f}% (required: {MINIMUM_LINE_COVERAGE:.2f}%)")
    if percent < MINIMUM_LINE_COVERAGE:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
