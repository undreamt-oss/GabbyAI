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

"""Typed contracts for run verification extensions."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from .sensitive_data import detect_sensitive_categories

if TYPE_CHECKING:
    from .runtime import RunRequest
    from .tracing import ExecutionTrace


@dataclass(frozen=True)
class VerificationResult:
    """Structured outcome from one configured verifier."""

    passed: bool
    method: str
    details: Mapping[str, object] = field(default_factory=dict)
    evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Reject invalid values before a result reaches the API or trace."""
        if not isinstance(self.passed, bool):
            raise TypeError("VerificationResult.passed must be a boolean")
        if not isinstance(self.method, str) or not self.method.strip():
            raise ValueError("VerificationResult.method must be a non-empty string")
        if not isinstance(self.details, Mapping) or not all(
            isinstance(key, str) for key in self.details
        ):
            raise TypeError("VerificationResult.details must be a mapping with string keys")
        try:
            snapshot = json.loads(json.dumps(dict(self.details), allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise TypeError(
                "VerificationResult.details must contain JSON-compatible values"
            ) from exc
        object.__setattr__(self, "details", snapshot)
        if not isinstance(self.evidence, tuple) or not all(
            isinstance(item, str) for item in self.evidence
        ):
            raise TypeError("VerificationResult.evidence must be a tuple of strings")

    def as_dict(self) -> dict[str, object]:
        """Return the JSON-compatible public representation of this result."""
        return {
            "passed": self.passed,
            "method": self.method,
            "details": dict(self.details),
            "evidence": list(self.evidence),
        }


def validate_persona_constraints(
    *, output: str, persona: Mapping[str, object]
) -> VerificationResult:
    """Apply the versioned persona's deterministic constraints without model judgment."""
    if not isinstance(output, str):
        raise TypeError("output must be a string")
    constraints = persona.get("constraints", {})
    if not isinstance(constraints, Mapping):
        raise TypeError("persona.constraints must be a mapping")
    violations: list[dict[str, str]] = []
    patterns = constraints.get("forbidden_patterns", [])
    if not isinstance(patterns, (list, tuple)):
        raise TypeError("persona.constraints.forbidden_patterns must be a sequence")
    for constraint in patterns:
        if not isinstance(constraint, Mapping):
            raise TypeError("persona forbidden pattern must be a mapping")
        pattern = constraint.get("pattern")
        identifier = constraint.get("id")
        if not isinstance(pattern, str) or not isinstance(identifier, str):
            raise TypeError("persona forbidden pattern requires id and pattern strings")
        if re.search(pattern, output):
            violations.append(
                {
                    "id": identifier,
                    "severity": str(constraint.get("severity", "high")),
                    "disposition": str(constraint.get("disposition", "blocking")),
                }
            )
    markers = constraints.get("required_markers", [])
    if not isinstance(markers, (list, tuple)) or any(not isinstance(item, str) for item in markers):
        raise TypeError("persona.constraints.required_markers must be a sequence of strings")
    for index, marker in enumerate(markers):
        if marker not in output:
            violations.append(
                {"id": f"required_marker_{index}", "severity": "high", "disposition": "blocking"}
            )
    max_words = constraints.get("max_words")
    if max_words is not None:
        if isinstance(max_words, bool) or not isinstance(max_words, int) or max_words < 1:
            raise TypeError("persona.constraints.max_words must be a positive integer")
        if len(output.split()) > max_words:
            violations.append({"id": "max_words", "severity": "high", "disposition": "blocking"})
    return VerificationResult(
        passed=not violations,
        method="persona_constraints",
        details={"violations": violations},
    )


def validate_sensitive_data(
    *, output: str, detect_pii: bool = False, detect_secrets: bool = False
) -> VerificationResult:
    """Detect configured personal-data and credential patterns without exposing matches."""
    if not isinstance(output, str):
        raise TypeError("output must be a string")
    if not isinstance(detect_pii, bool) or not isinstance(detect_secrets, bool):
        raise TypeError("sensitive-data detector settings must be booleans")
    categories = detect_sensitive_categories(
        output,
        include_pii=detect_pii,
        include_secrets=detect_secrets,
    )
    violations = [
        {"id": category, "severity": "high", "disposition": "blocking"} for category in categories
    ]
    return VerificationResult(
        passed=not violations,
        method="sensitive_data",
        details={"violations": violations},
    )


def tier2_selection_reason(
    *,
    verification: Mapping[str, object],
    input_text: str,
    output: str,
    trace_id: str,
) -> str | None:
    """Return why Tier 2 is selected, preserving legacy ``enabled`` behavior.

    Cascade sampling hashes the run trace ID so a selection is stable for that run and can be
    recorded without exposing request or response content.
    """
    mode = verification.get("mode")
    if mode is None:
        if verification.get("enabled", False):
            return "legacy_enabled"
        if verification.get("persona_compliance", False):
            return "legacy_persona_compliance"
        return None
    if mode == "tier1_only":
        return None
    if mode == "always_model":
        return "always_model"
    if mode != "cascade":
        raise ValueError("verification.mode is invalid")

    risk_patterns = verification.get("cascade_risk_patterns", ())
    if not isinstance(risk_patterns, (list, tuple)):
        raise TypeError("verification.cascade_risk_patterns must be a sequence")
    combined_text = f"{input_text}\n{output}"
    for item in risk_patterns:
        if not isinstance(item, Mapping):
            raise TypeError("verification cascade risk pattern must be a mapping")
        identifier = item.get("id")
        pattern = item.get("pattern")
        if not isinstance(identifier, str) or not isinstance(pattern, str):
            raise TypeError("verification cascade risk pattern requires id and pattern strings")
        if re.search(pattern, combined_text):
            return f"risk:{identifier}"

    sample_rate = verification.get("cascade_sample_rate", 0.0)
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, (int, float)):
        raise TypeError("verification.cascade_sample_rate must be numeric")
    if sample_rate <= 0:
        return None
    sample_value = int(hashlib.sha256(trace_id.encode("utf-8")).hexdigest()[:8], 16) / 2**32
    return "sample" if sample_value < sample_rate else None


class Verifier(Protocol):
    """Async verifier contract; synchronous implementations are also supported at runtime."""

    def verify(
        self, *, request: RunRequest, output: str, trace: ExecutionTrace
    ) -> VerificationResult | Awaitable[VerificationResult]:
        """Check an output and return a structured, evidence-bearing outcome."""


class PersonaVerifier(Protocol):
    """Check generated text against the configured structured persona."""

    def verify_persona(
        self,
        *,
        request: RunRequest,
        output: str,
        persona: Mapping[str, object],
        trace: ExecutionTrace,
    ) -> VerificationResult | Awaitable[VerificationResult]:
        """Return a structured compliance outcome for one generated response."""
