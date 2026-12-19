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

"""Contracts for bounded, provenance-aware context assembly."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from gabby import (
    ContextBudgetError,
    ContextConflictError,
    ContextError,
    ContextItem,
    ContextManager,
    SessionMessage,
    SessionRecord,
    SessionTurn,
)


def test_context_assembly_windows_history_and_emits_versioned_provenance() -> None:
    manager = ContextManager(token_budget=10_000, history_window=2, token_estimator=len)
    items = (
        ContextItem(
            item_id="history-old",
            layer="recent_history",
            content="old request details",
            source="session:s-1",
            source_version="4",
            created_at=1,
            trust_level="host_provided",
        ),
        ContextItem(
            item_id="history-newer",
            layer="recent_history",
            content="new request details",
            source="session:s-1",
            source_version="4",
            created_at=2,
        ),
        ContextItem(
            item_id="history-newest",
            layer="recent_history",
            content="current request details",
            source="session:s-1",
            source_version="4",
            created_at=3,
        ),
        ContextItem(
            item_id="session-state",
            layer="structured_state",
            content={"region": "west", "order_count": 2},
            source="session:s-1",
            source_version="4",
        ),
        ContextItem(
            item_id="task-progress",
            layer="task_progress",
            content="Verify the order status.",
            source="host:task",
            trust_level="trusted",
        ),
    )

    snapshot = manager.assemble(items)
    repeated = manager.assemble(tuple(reversed(items)))
    payload = json.loads(snapshot.serialize())

    assert snapshot.version == repeated.version
    assert snapshot.estimated_tokens == len(snapshot.serialize())
    assert snapshot.serialized_bytes == len(snapshot.serialize().encode("utf-8"))
    assert [entry["item_id"] for entry in payload["items"]] == [
        "task-progress",
        "session-state",
        "history-newest",
        "history-newer",
    ]
    assert [item.item_id for item in snapshot.provenance] == [
        "task-progress",
        "session-state",
        "history-newest",
        "history-newer",
    ]
    assert snapshot.omissions[0].item_id == "history-old"
    assert snapshot.omissions[0].reason == "history_window"
    assert snapshot.provenance[0].source == "host:task"
    assert snapshot.provenance[0].trust_level == "trusted"
    assert snapshot.provenance[1].source_version == "4"
    assert "current request details" not in json.dumps(snapshot.as_dict())


def test_context_assembly_allows_an_empty_selection() -> None:
    snapshot = ContextManager().assemble([])

    assert json.loads(snapshot.serialize())["items"] == []
    assert snapshot.provenance == ()
    assert snapshot.estimated_tokens > 0


def test_context_manager_adapts_only_recent_session_turns() -> None:
    session = SessionRecord(
        session_id="support-42",
        version=8,
        created_at=1,
        updated_at=4,
        turns=tuple(
            SessionTurn(
                created_at=float(index),
                messages=(SessionMessage(role="user", content=f"message-{index}"),),
            )
            for index in range(1, 5)
        ),
    )

    items = ContextManager(history_window=2).recent_session_history(session)

    assert len(items) == 2
    assert [item.source_version for item in items] == ["8", "8"]
    assert [item.trust_level for item in items] == ["untrusted", "untrusted"]
    assert [item.content[0]["content"] for item in items] == ["message-3", "message-4"]


def test_context_budget_keeps_higher_priority_and_reports_omissions() -> None:
    manager = ContextManager(token_budget=5_000, token_estimator=len)
    important = ContextItem(
        item_id="task",
        layer="task_progress",
        content="Current task",
        source="host",
    )
    optional = ContextItem(
        item_id="retrieved",
        layer="historical",
        content="Long historical detail " * 10,
        source="host-retrieval",
    )
    budget = manager.assemble([important]).estimated_tokens

    snapshot = manager.assemble([optional, important], token_budget=budget)

    assert [entry.item_id for entry in snapshot.provenance] == ["task"]
    assert snapshot.omissions[0].item_id == "retrieved"
    assert snapshot.omissions[0].reason == "token_budget"


def test_context_conflicts_use_priority_and_report_the_resolution() -> None:
    manager = ContextManager(token_estimator=len)
    old = ContextItem(
        item_id="old-region",
        layer="historical",
        content={"region": "east"},
        source="retrieval:old",
        conflict_key="region",
        source_version="1",
    )
    current = ContextItem(
        item_id="current-region",
        layer="structured_state",
        content={"region": "west"},
        source="session",
        conflict_key="region",
        source_version="5",
    )

    snapshot = manager.assemble([old, current])

    assert [item.item_id for item in snapshot.provenance] == ["current-region"]
    assert snapshot.conflicts[0].winner_id == "current-region"
    assert snapshot.conflicts[0].discarded_ids == ("old-region",)
    assert snapshot.omissions[0].reason == "conflict"
    with pytest.raises(ContextConflictError, match="equal priority"):
        manager.assemble([old, current.model_copy(update={"priority": old.effective_priority})])
    with pytest.raises(ContextConflictError, match="conflicting context values"):
        manager.assemble([old, current], conflict_policy="reject")


def test_context_budget_rejects_required_item_that_does_not_fit() -> None:
    manager = ContextManager(token_estimator=len)
    required = ContextItem(
        item_id="task",
        layer="task_progress",
        content="The task cannot be omitted.",
        source="host",
        required=True,
    )

    with pytest.raises(ContextBudgetError, match="required context item"):
        manager.assemble([required], token_budget=1)


def test_required_context_survives_history_window_and_wins_conflict_resolution() -> None:
    manager = ContextManager(history_window=1)
    required_history = ContextItem(
        item_id="required-history",
        layer="recent_history",
        content="Keep this prior instruction.",
        source="host",
        created_at=1,
        required=True,
        conflict_key="region",
    )
    current_value = ContextItem(
        item_id="current-state",
        layer="structured_state",
        content="current value",
        source="session",
        created_at=2,
        conflict_key="region",
    )
    newest_history = ContextItem(
        item_id="newest-history",
        layer="recent_history",
        content="Recent exchange.",
        source="session",
        created_at=3,
    )

    snapshot = manager.assemble([required_history, current_value, newest_history])

    assert {item.item_id for item in snapshot.provenance} == {
        "required-history",
        "newest-history",
    }
    assert snapshot.conflicts[0].winner_id == "required-history"


@pytest.mark.parametrize(
    "content",
    [
        object(),
        float("nan"),
        {"nested": object()},
        pytest.param("x" * 65_537, id="oversized-content"),
    ],
)
def test_context_item_rejects_non_json_and_oversized_content(content: Any) -> None:
    with pytest.raises(ValidationError):
        ContextItem(
            item_id="bad",
            layer="recent_history",
            content=content,
            source="host",
        )


def test_context_manager_rejects_duplicate_ids_invalid_estimates_and_unbounded_options() -> None:
    item = ContextItem(
        item_id="same",
        layer="task_progress",
        content="task",
        source="host",
    )
    with pytest.raises(ContextError, match="unique"):
        ContextManager().assemble([item, item.model_copy(update={"layer": "historical"})])
    with pytest.raises(ContextError, match="non-negative integer"):
        ContextManager(token_estimator=lambda _text: -1).assemble([item])
    with pytest.raises(ValueError, match="history_window"):
        ContextManager(history_window=0)
