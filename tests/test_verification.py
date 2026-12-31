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

"""Validation and serialization contracts for verifier results."""

from __future__ import annotations

from typing import Any, cast

import pytest

from gabby.verification import (
    VerificationResult,
    tier2_selection_reason,
    validate_persona_constraints,
    validate_sensitive_data,
)


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({"passed": 1, "method": "fixture"}, TypeError),
        ({"passed": True, "method": 1}, ValueError),
        ({"passed": True, "method": " "}, ValueError),
        ({"passed": True, "method": "fixture", "details": []}, TypeError),
        ({"passed": True, "method": "fixture", "details": {1: "bad"}}, TypeError),
        (
            {"passed": True, "method": "fixture", "details": {"bad": object()}},
            TypeError,
        ),
        (
            {"passed": True, "method": "fixture", "details": {"bad": float("nan")}},
            TypeError,
        ),
        ({"passed": True, "method": "fixture", "evidence": ["not-a-tuple"]}, TypeError),
        ({"passed": True, "method": "fixture", "evidence": (1,)}, TypeError),
    ],
)
def test_verification_result_rejects_invalid_fields(
    values: dict[str, Any], error: type[Exception]
) -> None:
    with pytest.raises(error):
        VerificationResult(**values)


def test_verification_result_snapshots_and_serializes_details() -> None:
    source = {"checks": ["schema", "policy"]}
    result = VerificationResult(
        passed=True,
        method="fixture",
        details=source,
        evidence=("tests/test_contract.py",),
    )
    source["checks"].append("changed")

    assert result.as_dict() == {
        "passed": True,
        "method": "fixture",
        "details": {"checks": ["schema", "policy"]},
        "evidence": ["tests/test_contract.py"],
    }


def test_persona_constraints_report_stable_ids_without_output_text() -> None:
    result = validate_persona_constraints(
        output="Password: secret. Extra response words.",
        persona={
            "constraints": {
                "forbidden_patterns": [
                    {
                        "id": "no-passwords",
                        "pattern": r"(?i)password\s*:",
                        "severity": "critical",
                        "disposition": "blocking",
                    }
                ],
                "required_markers": ["Reference:"],
                "max_words": 2,
            }
        },
    )

    assert not result.passed
    assert result.method == "persona_constraints"
    violations = cast(list[dict[str, str]], result.details["violations"])
    assert [item["id"] for item in violations] == [
        "no-passwords",
        "required_marker_0",
        "max_words",
    ]
    assert "secret" not in str(result.details)


def test_persona_constraints_accept_matching_output() -> None:
    result = validate_persona_constraints(
        output="Reference: KB-12",
        persona={"constraints": {"required_markers": ["Reference:"], "max_words": 2}},
    )

    assert result.passed


@pytest.mark.parametrize(
    ("output", "detect_pii", "detect_secrets", "expected"),
    [
        ("Contact person@example.com", True, False, ["pii_email"]),
        ("Call +1 (415) 555-0199", True, False, ["pii_phone"]),
        ("Token sk-abcdefghijklmnopqrstuvwxyz1234", False, True, ["secret"]),
        ("[REDACTED_EMAIL] and [REDACTED_SECRET]", True, True, ["pii_email", "secret"]),
        ("Contact person@example.com", False, True, []),
        ("No sensitive values", True, True, []),
    ],
)
def test_sensitive_data_verification_reports_categories_without_values(
    output: str, detect_pii: bool, detect_secrets: bool, expected: list[str]
) -> None:
    result = validate_sensitive_data(
        output=output, detect_pii=detect_pii, detect_secrets=detect_secrets
    )

    violations = cast(list[dict[str, str]], result.details["violations"])
    assert [item["id"] for item in violations] == expected
    assert result.passed is (not expected)
    assert output not in str(result.details)


def test_tier2_selection_modes_preserve_legacy_flags_and_report_selection() -> None:
    assert (
        tier2_selection_reason(
            verification={"enabled": True},
            input_text="request",
            output="answer",
            trace_id="trace-1",
        )
        == "legacy_enabled"
    )
    assert (
        tier2_selection_reason(
            verification={"persona_compliance": True},
            input_text="request",
            output="answer",
            trace_id="trace-1",
        )
        == "legacy_persona_compliance"
    )
    assert (
        tier2_selection_reason(
            verification={"mode": "tier1_only"},
            input_text="request",
            output="answer",
            trace_id="trace-1",
        )
        is None
    )
    assert (
        tier2_selection_reason(
            verification={"mode": "always_model"},
            input_text="request",
            output="answer",
            trace_id="trace-1",
        )
        == "always_model"
    )


def test_cascade_selection_matches_request_response_or_stable_sample() -> None:
    config = {
        "mode": "cascade",
        "cascade_risk_patterns": [{"id": "high-risk", "pattern": "sensitive"}],
        "cascade_sample_rate": 0.5,
    }
    request_reason = tier2_selection_reason(
        verification=config,
        input_text="sensitive request",
        output="answer",
        trace_id="trace-1",
    )
    response_reason = tier2_selection_reason(
        verification=config,
        input_text="request",
        output="sensitive response",
        trace_id="trace-1",
    )
    sampled_reason = tier2_selection_reason(
        verification={"mode": "cascade", "cascade_sample_rate": 1.0},
        input_text="request",
        output="answer",
        trace_id="trace-1",
    )

    assert request_reason == "risk:high-risk"
    assert response_reason == "risk:high-risk"
    assert sampled_reason == "sample"
