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

"""Heuristic recognition of common personal data and credential patterns."""

from __future__ import annotations

import re

EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_PATTERN = re.compile(r"(?<!\w)(?:\+?\d[\d .()-]{8,}\d)(?!\w)")
SECRET_PATTERNS = (
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
)


def detect_sensitive_categories(
    value: str,
    *,
    include_pii: bool = True,
    include_secrets: bool = True,
) -> tuple[str, ...]:
    """Return detected category identifiers without retaining matched values.

    Redaction markers are included because the default payload filter runs before Tier 1
    verification. They indicate that the model response contained a recognizable value that was
    removed before it could be returned.
    """
    categories: set[str] = set()
    if include_pii:
        if EMAIL_PATTERN.search(value) or "[REDACTED_EMAIL]" in value:
            categories.add("pii_email")
        if PHONE_PATTERN.search(value) or "[REDACTED_PHONE]" in value:
            categories.add("pii_phone")
    if include_secrets and (
        any(pattern.search(value) for pattern in SECRET_PATTERNS) or "[REDACTED_SECRET]" in value
    ):
        categories.add("secret")
    return tuple(sorted(categories))
