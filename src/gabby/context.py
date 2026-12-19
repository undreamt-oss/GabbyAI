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

"""Bounded, deterministic assembly of host-selected execution context."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictBool,
    StrictInt,
    StrictStr,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .sessions import SessionRecord

MAX_CONTEXT_ITEMS = 1_000
MAX_CONTEXT_ITEM_BYTES = 65_536
MAX_CONTEXT_INPUT_BYTES = 4 * 1024 * 1024
MAX_CONTEXT_OUTPUT_BYTES = 1_048_576
MAX_CONTEXT_HISTORY_WINDOW = 1_000
MAX_CONTEXT_TOKEN_BUDGET = 100_000

ContextLayer = Literal[
    "task_progress",
    "pinned_fact",
    "structured_state",
    "session_summary",
    "recent_history",
    "tool_result",
    "historical",
]
ContextTrust = Literal[
    "trusted", "host_provided", "retrieved", "tool_output", "model_generated", "untrusted"
]
ConflictPolicy = Literal["highest_priority", "reject"]
TokenEstimator = Callable[[str], int]

_LAYER_PRIORITY: dict[str, int] = {
    "task_progress": 1_000,
    "pinned_fact": 900,
    "structured_state": 800,
    "session_summary": 700,
    "recent_history": 600,
    "tool_result": 500,
    "historical": 400,
}


class ContextError(ValueError):
    """Base error for invalid or unavailable context assembly operations."""


class ContextConflictError(ContextError):
    """Context items with the same key could not be resolved safely."""


class ContextBudgetError(ContextError):
    """Required context does not fit within the configured budget."""


class ContextItem(BaseModel):
    """One explicitly supplied, bounded piece of context and its provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: Annotated[StrictStr, StringConstraints(min_length=1, max_length=128)]
    layer: ContextLayer
    content: Any
    source: Annotated[StrictStr, StringConstraints(min_length=1, max_length=256)]
    trust_level: ContextTrust = "host_provided"
    source_version: Annotated[StrictStr, StringConstraints(max_length=128)] | None = None
    priority: StrictInt | None = Field(default=None, ge=-1_000, le=1_000)
    conflict_key: Annotated[StrictStr, StringConstraints(min_length=1, max_length=256)] | None = (
        None
    )
    created_at: FiniteFloat = Field(default_factory=time.time, ge=0)
    required: StrictBool = False

    @model_validator(mode="after")
    def validate_content(self) -> ContextItem:
        """Require finite JSON content within the per-item size bound."""
        try:
            encoded = _json_bytes(self.content)
        except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
            raise ValueError("context content must contain finite JSON values") from None
        if len(encoded) > MAX_CONTEXT_ITEM_BYTES:
            raise ValueError(f"context item exceeds {MAX_CONTEXT_ITEM_BYTES} bytes")
        return self

    @property
    def effective_priority(self) -> int:
        """Return explicit priority or the default priority for this context layer."""
        return self.priority if self.priority is not None else _LAYER_PRIORITY[self.layer]


class ContextProvenance(BaseModel):
    """Source metadata for one selected context item, without its content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str
    layer: ContextLayer
    source: str
    trust_level: ContextTrust
    source_version: str | None
    priority: int
    estimated_tokens: int


class ContextOmission(BaseModel):
    """Reason an eligible context item was excluded from the assembled snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str
    reason: Literal["history_window", "conflict", "duplicate", "token_budget", "byte_limit"]
    winner_id: str | None = None


class ContextConflictResolution(BaseModel):
    """Resolution metadata for context items sharing a conflict key."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conflict_key: str
    winner_id: str
    discarded_ids: tuple[str, ...]
    policy: ConflictPolicy


class ContextSnapshot(BaseModel):
    """Versioned context ready for inclusion in a bounded agent run request."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Annotated[StrictStr, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    serialized_context: StrictStr
    provenance: tuple[ContextProvenance, ...]
    omissions: tuple[ContextOmission, ...]
    conflicts: tuple[ContextConflictResolution, ...]
    token_budget: StrictInt = Field(ge=1, le=MAX_CONTEXT_TOKEN_BUDGET)
    estimated_tokens: StrictInt = Field(ge=0)
    serialized_bytes: StrictInt = Field(ge=0)

    def serialize(self) -> str:
        """Return the execution-ready context envelope, including source labels."""
        return self.serialized_context

    def as_dict(self) -> dict[str, Any]:
        """Return version and provenance metadata without context content."""
        return {
            "version": self.version,
            "provenance": [item.model_dump(mode="json") for item in self.provenance],
            "omissions": [item.model_dump(mode="json") for item in self.omissions],
            "conflicts": [item.model_dump(mode="json") for item in self.conflicts],
            "token_budget": self.token_budget,
            "estimated_tokens": self.estimated_tokens,
            "serialized_bytes": self.serialized_bytes,
        }


class ContextAssembler(Protocol):
    """Interface for selecting explicit inputs and producing a bounded context snapshot."""

    def assemble(
        self,
        items: Sequence[ContextItem],
        *,
        token_budget: int | None = None,
        history_window: int | None = None,
        conflict_policy: ConflictPolicy | None = None,
    ) -> ContextSnapshot:
        """Select, resolve, budget, and serialize the supplied context items."""
        ...


class ContextManager:
    """Select, prioritize, and serialize explicit context under stable resource bounds."""

    def __init__(
        self,
        *,
        token_budget: int = 4_096,
        history_window: int = 20,
        max_items: int = MAX_CONTEXT_ITEMS,
        max_serialized_bytes: int = MAX_CONTEXT_OUTPUT_BYTES,
        conflict_policy: ConflictPolicy = "highest_priority",
        token_estimator: TokenEstimator | None = None,
    ) -> None:
        self.token_budget = _positive_int(
            token_budget, "token_budget", maximum=MAX_CONTEXT_TOKEN_BUDGET
        )
        self.history_window = _positive_int(
            history_window, "history_window", maximum=MAX_CONTEXT_HISTORY_WINDOW
        )
        self.max_items = _positive_int(max_items, "max_items", maximum=MAX_CONTEXT_ITEMS)
        self.max_serialized_bytes = _positive_int(
            max_serialized_bytes,
            "max_serialized_bytes",
            maximum=MAX_CONTEXT_OUTPUT_BYTES,
        )
        if conflict_policy not in ("highest_priority", "reject"):
            raise ValueError("conflict_policy must be 'highest_priority' or 'reject'")
        if token_estimator is not None and not callable(token_estimator):
            raise TypeError("token_estimator must be callable")
        self.conflict_policy = conflict_policy
        self._token_estimator = token_estimator or _estimate_tokens

    def recent_session_history(self, session: SessionRecord) -> tuple[ContextItem, ...]:
        """Convert only the newest configured session turns into untrusted history items."""
        if not isinstance(session, SessionRecord):
            raise TypeError("session must be a SessionRecord")
        items: list[ContextItem] = []
        for turn in session.turns[-self.history_window :]:
            turn_digest = hashlib.sha256(
                f"{session.session_id}:{turn.turn_id}".encode()
            ).hexdigest()[:32]
            content: list[dict[str, str]] = []
            for message in turn.messages:
                entry = {"role": message.role, "content": message.content}
                if message.tool_name is not None:
                    entry["tool_name"] = message.tool_name
                content.append(entry)
            try:
                item = ContextItem(
                    item_id=f"session-turn-{turn_digest}",
                    layer="recent_history",
                    content=content,
                    source=f"session:{session.session_id}",
                    trust_level="untrusted",
                    source_version=str(session.version),
                    created_at=turn.created_at,
                )
            except ValidationError:
                raise ContextError("session turn exceeds context item bounds") from None
            items.append(item)
        return tuple(items)

    def assemble(
        self,
        items: Sequence[ContextItem],
        *,
        token_budget: int | None = None,
        history_window: int | None = None,
        conflict_policy: ConflictPolicy | None = None,
    ) -> ContextSnapshot:
        """Assemble an immutable versioned snapshot from explicit host-selected items."""
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            raise TypeError("items must be a sequence of ContextItem values")
        if len(items) > self.max_items:
            raise ContextError(f"items may contain at most {self.max_items} entries")
        if any(not isinstance(item, ContextItem) for item in items):
            raise TypeError("items must contain ContextItem values")
        try:
            items = tuple(
                ContextItem.model_validate(item.model_dump(mode="python")) for item in items
            )
        except ValidationError:
            raise ContextError("context items changed to invalid values before assembly") from None
        if len({item.item_id for item in items}) != len(items):
            raise ContextError("context item IDs must be unique")
        selected_budget = (
            self.token_budget
            if token_budget is None
            else _positive_int(token_budget, "token_budget", maximum=MAX_CONTEXT_TOKEN_BUDGET)
        )
        selected_history_window = (
            self.history_window
            if history_window is None
            else _positive_int(history_window, "history_window", maximum=MAX_CONTEXT_HISTORY_WINDOW)
        )
        policy = self.conflict_policy if conflict_policy is None else conflict_policy
        if policy not in ("highest_priority", "reject"):
            raise ValueError("conflict_policy must be 'highest_priority' or 'reject'")
        input_bytes = sum(len(_json_bytes(item.model_dump(mode="json"))) for item in items)
        if input_bytes > MAX_CONTEXT_INPUT_BYTES:
            raise ContextError(f"context inputs exceed {MAX_CONTEXT_INPUT_BYTES} bytes")

        omissions: list[ContextOmission] = []
        eligible = self._window_history(items, selected_history_window, omissions)
        eligible, conflicts = self._resolve_conflicts(eligible, policy, omissions)
        eligible.sort(key=_selection_key)

        chosen: list[ContextItem] = []
        provenance: list[ContextProvenance] = []
        estimated_tokens = 0
        for item in eligible:
            candidate = chosen + [item]
            serialized = self._serialize(candidate, version="0" * 64)
            item_tokens = self._estimate(serialized)
            item_bytes = len(serialized.encode("utf-8"))
            if item_tokens > selected_budget:
                if item.required:
                    raise ContextBudgetError(
                        f"required context item {item.item_id!r} exceeds the token budget"
                    )
                omissions.append(ContextOmission(item_id=item.item_id, reason="token_budget"))
                continue
            if item_bytes > self.max_serialized_bytes:
                if item.required:
                    raise ContextBudgetError(
                        f"required context item {item.item_id!r} exceeds the byte limit"
                    )
                omissions.append(ContextOmission(item_id=item.item_id, reason="byte_limit"))
                continue
            chosen.append(item)
            estimated_tokens = item_tokens
            provenance.append(
                ContextProvenance(
                    item_id=item.item_id,
                    layer=item.layer,
                    source=item.source,
                    trust_level=item.trust_level,
                    source_version=item.source_version,
                    priority=item.effective_priority,
                    estimated_tokens=self._estimate(self._serialize([item], version="0" * 64)),
                )
            )

        payload = self._payload(chosen)
        version_material = _json_bytes(
            {
                "payload": payload,
                "token_budget": selected_budget,
                "history_window": selected_history_window,
                "conflict_policy": policy,
            }
        )
        version = hashlib.sha256(version_material).hexdigest()
        serialized_context = self._serialize(chosen, version=version)
        estimated_tokens = self._estimate(serialized_context)
        serialized_bytes = len(serialized_context.encode("utf-8"))
        if estimated_tokens > selected_budget or serialized_bytes > self.max_serialized_bytes:
            raise ContextBudgetError("assembled context exceeds its configured budget")
        return ContextSnapshot(
            version=version,
            serialized_context=serialized_context,
            provenance=tuple(provenance),
            omissions=tuple(sorted(omissions, key=lambda value: value.item_id)),
            conflicts=tuple(conflicts),
            token_budget=selected_budget,
            estimated_tokens=estimated_tokens,
            serialized_bytes=serialized_bytes,
        )

    def _window_history(
        self,
        items: Sequence[ContextItem],
        history_window: int,
        omissions: list[ContextOmission],
    ) -> list[ContextItem]:
        history = sorted(
            (item for item in items if item.layer == "recent_history"),
            key=lambda item: (-item.created_at, item.item_id),
        )
        retained_ids = {item.item_id for item in history[:history_window]}
        retained_ids.update(item.item_id for item in history if item.required)
        for item in history[history_window:]:
            if item.required:
                continue
            omissions.append(ContextOmission(item_id=item.item_id, reason="history_window"))
        return [
            item for item in items if item.layer != "recent_history" or item.item_id in retained_ids
        ]

    def _resolve_conflicts(
        self,
        items: Sequence[ContextItem],
        policy: ConflictPolicy,
        omissions: list[ContextOmission],
    ) -> tuple[list[ContextItem], list[ContextConflictResolution]]:
        groups: dict[str, list[ContextItem]] = defaultdict(list)
        for item in items:
            if item.conflict_key is not None:
                groups[item.conflict_key].append(item)
        conflict_ids = {item.item_id for group in groups.values() for item in group}
        resolved = [item for item in items if item.item_id not in conflict_ids]
        conflict_records: list[ContextConflictResolution] = []
        for key in sorted(groups):
            group = sorted(groups[key], key=_selection_key)
            values = {_canonical_content(item.content) for item in group}
            if len(values) > 1 and policy == "reject":
                raise ContextConflictError(f"conflicting context values for key {key!r}")
            required = [item for item in group if item.required]
            if len({_canonical_content(item.content) for item in required}) > 1:
                raise ContextConflictError(f"required context values conflict for key {key!r}")
            top_priority = group[0].effective_priority
            top = required or [item for item in group if item.effective_priority == top_priority]
            top_values = {_canonical_content(item.content) for item in top}
            if len(top_values) > 1:
                raise ContextConflictError(
                    f"conflicting context values for key {key!r} have equal priority"
                )
            winner = top[0]
            resolved.append(winner)
            discarded = [item for item in group if item.item_id != winner.item_id]
            for item in discarded:
                reason: Literal["duplicate", "conflict"] = (
                    "duplicate"
                    if _canonical_content(item.content) == _canonical_content(winner.content)
                    else "conflict"
                )
                omissions.append(
                    ContextOmission(item_id=item.item_id, reason=reason, winner_id=winner.item_id)
                )
            if len(values) > 1:
                conflict_records.append(
                    ContextConflictResolution(
                        conflict_key=key,
                        winner_id=winner.item_id,
                        discarded_ids=tuple(sorted(item.item_id for item in discarded)),
                        policy=policy,
                    )
                )
        return resolved, conflict_records

    def _payload(self, items: Sequence[ContextItem]) -> list[dict[str, Any]]:
        return [
            {
                "item_id": item.item_id,
                "layer": item.layer,
                "source": item.source,
                "trust_level": item.trust_level,
                "source_version": item.source_version,
                "content": item.content,
            }
            for item in items
        ]

    def _serialize(self, items: Sequence[ContextItem], *, version: str) -> str:
        return json.dumps(
            {"version": version, "items": self._payload(items)},
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    def _estimate(self, value: str) -> int:
        try:
            estimate = self._token_estimator(value)
        except Exception:
            raise ContextError("token estimator failed") from None
        if isinstance(estimate, bool) or not isinstance(estimate, int) or estimate < 0:
            raise ContextError("token estimator must return a non-negative integer")
        return estimate


def _selection_key(item: ContextItem) -> tuple[int, int, float, str]:
    return (-int(item.required), -item.effective_priority, -item.created_at, item.item_id)


def _canonical_content(value: Any) -> str:
    return _json_bytes(value).decode("utf-8")


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _estimate_tokens(value: str) -> int:
    """Estimate tokens from UTF-8 bytes; providers can supply a model-specific estimator."""
    return math.ceil(len(value.encode("utf-8")) / 4)


def _positive_int(value: int, name: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} must be from 1 through {maximum}")
    return value
