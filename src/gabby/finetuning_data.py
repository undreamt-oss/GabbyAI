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

"""Bounded validation for conversational supervised fine-tuning datasets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_SFT_DATASET_BYTES = 1024 * 1024 * 1024
MAX_SFT_EXAMPLE_BYTES = 1024 * 1024
MAX_SFT_EXAMPLES = 100_000
MAX_SFT_MESSAGES_PER_EXAMPLE = 256
_ALLOWED_ROLES = frozenset({"system", "user", "assistant"})


class SFTDatasetError(ValueError):
    """A supervised fine-tuning dataset is malformed or exceeds its resource bounds."""


@dataclass(frozen=True)
class SFTDatasetValidationReport:
    """Counts and an exact content digest for a validated conversational JSONL dataset."""

    example_count: int
    message_count: int
    system_message_count: int
    user_message_count: int
    assistant_message_count: int
    total_content_characters: int
    dataset_bytes: int
    sha256: str

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready validation summary without exposing example contents."""
        return {
            "example_count": self.example_count,
            "message_count": self.message_count,
            "system_message_count": self.system_message_count,
            "user_message_count": self.user_message_count,
            "assistant_message_count": self.assistant_message_count,
            "total_content_characters": self.total_content_characters,
            "dataset_bytes": self.dataset_bytes,
            "sha256": self.sha256,
        }


def load_sft_dataset(path: str | Path) -> SFTDatasetValidationReport:
    """Validate bounded JSONL chat examples compatible with conversational SFT datasets.

    Each row contains ``messages`` with non-empty ``role`` and ``content`` fields. An optional
    unique string ``id`` is allowed. A single leading system message may be followed by
    alternating user and assistant messages, and every conversation must end with an assistant
    response. Tool calls and multimodal content are intentionally not part of this schema.
    """
    counts = {role: 0 for role in _ALLOWED_ROLES}
    seen_ids: set[str] = set()
    example_count = 0
    message_count = 0
    total_content_characters = 0
    total_bytes = 0
    digest = hashlib.sha256()

    try:
        stream = Path(path).expanduser().open("rb")
    except OSError:
        raise SFTDatasetError("SFT dataset is unavailable") from None

    with stream:
        line_number = 0
        while True:
            try:
                line = stream.readline(MAX_SFT_EXAMPLE_BYTES + 2)
            except OSError:
                raise SFTDatasetError("SFT dataset could not be read") from None
            if not line:
                break
            line_number += 1
            total_bytes += len(line)
            if total_bytes > MAX_SFT_DATASET_BYTES:
                raise SFTDatasetError("SFT dataset exceeds the 1 GiB limit")
            digest.update(line)
            if len(line) > MAX_SFT_EXAMPLE_BYTES + 1:
                raise SFTDatasetError(f"line {line_number} exceeds the 1 MiB example limit")
            try:
                text = line.decode("utf-8-sig" if line_number == 1 else "utf-8")
            except UnicodeDecodeError:
                raise SFTDatasetError(f"line {line_number} must use UTF-8") from None
            if not text.strip():
                continue
            try:
                value = json.loads(
                    text,
                    object_pairs_hook=_unique_object,
                    parse_constant=_reject_constant,
                )
            except SFTDatasetError as exc:
                raise SFTDatasetError(f"line {line_number}: {exc}") from None
            except (json.JSONDecodeError, RecursionError):
                raise SFTDatasetError(f"line {line_number} is not valid JSON") from None
            if not isinstance(value, dict) or set(value) - {"id", "messages"}:
                raise SFTDatasetError(
                    f"line {line_number} must contain only optional id and required messages"
                )
            identifier = value.get("id")
            if identifier is not None:
                if (
                    not isinstance(identifier, str)
                    or not identifier.strip()
                    or len(identifier) > 256
                ):
                    raise SFTDatasetError(
                        f"line {line_number} id must be a non-empty string of at most "
                        "256 characters"
                    )
                if identifier in seen_ids:
                    raise SFTDatasetError(f"line {line_number} repeats an example id")
                seen_ids.add(identifier)
            messages = value.get("messages")
            if (
                not isinstance(messages, list)
                or not 2 <= len(messages) <= MAX_SFT_MESSAGES_PER_EXAMPLE
            ):
                raise SFTDatasetError(
                    f"line {line_number} messages must contain 2 through "
                    f"{MAX_SFT_MESSAGES_PER_EXAMPLE} entries"
                )
            roles: list[str] = []
            for message_index, message in enumerate(messages, start=1):
                if not isinstance(message, dict) or set(message) != {"role", "content"}:
                    raise SFTDatasetError(
                        f"line {line_number} message {message_index} must contain role and content"
                    )
                role = message["role"]
                content = message["content"]
                if not isinstance(role, str) or role not in _ALLOWED_ROLES:
                    raise SFTDatasetError(
                        f"line {line_number} message {message_index} has an unsupported role"
                    )
                if not isinstance(content, str) or not content.strip():
                    raise SFTDatasetError(
                        f"line {line_number} message {message_index} content must be non-empty text"
                    )
                roles.append(role)
                counts[role] += 1
                total_content_characters += len(content)
            _validate_roles(roles, line_number)
            message_count += len(messages)
            example_count += 1
            if example_count > MAX_SFT_EXAMPLES:
                raise SFTDatasetError(f"SFT dataset exceeds {MAX_SFT_EXAMPLES} examples")

    if example_count == 0:
        raise SFTDatasetError("SFT dataset must contain at least one conversation")
    return SFTDatasetValidationReport(
        example_count=example_count,
        message_count=message_count,
        system_message_count=counts["system"],
        user_message_count=counts["user"],
        assistant_message_count=counts["assistant"],
        total_content_characters=total_content_characters,
        dataset_bytes=total_bytes,
        sha256=digest.hexdigest(),
    )


def _validate_roles(roles: list[str], line_number: int) -> None:
    if roles[0] == "system":
        roles = roles[1:]
        if not roles or roles[0] != "user":
            raise SFTDatasetError(f"line {line_number} system message must precede a user message")
    if roles[0] != "user" or roles[-1] != "assistant":
        raise SFTDatasetError(
            f"line {line_number} conversation must start with user and end with assistant"
        )
    if any(role not in {"user", "assistant"} for role in roles):
        raise SFTDatasetError(f"line {line_number} system message may appear only first")
    if any(left == right for left, right in zip(roles, roles[1:], strict=False)):
        raise SFTDatasetError(
            f"line {line_number} user and assistant messages must alternate"
        )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SFTDatasetError("objects must not repeat keys")
        result[key] = value
    return result


def _reject_constant(_constant: str) -> None:
    raise SFTDatasetError("JSON values must not contain NaN or Infinity")
