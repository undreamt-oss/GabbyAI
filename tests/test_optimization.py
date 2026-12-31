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

"""Tests for isolated, measured retrieval chunking optimization."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from gabby.optimization import optimize_chunking
from gabby.retrieval_evaluation import RetrievalEvaluationCase


@pytest.mark.asyncio
async def test_optimize_chunking_uses_isolated_candidates_and_returns_ranked_report(
    tmp_path: Path,
) -> None:
    await asyncio.to_thread(
        (tmp_path / "guide.md").write_text,
        "Reset a password through the account settings page.",
        encoding="utf-8",
    )
    cases = (RetrievalEvaluationCase("password", "reset a password", ("guide.md",)),)

    report = await optimize_chunking(
        tmp_path,
        cases,
        chunk_sizes=(30, 50),
        chunk_overlaps=(0, 10),
        top_ks=(1, 2),
    )

    assert len(report.candidates) == 8
    assert report.selected == report.candidates[0]
    assert report.selected.passed_count == 1
    assert report.selected.top_k in {1, 2}
    assert report.selected.as_dict()["unit"] == "characters"
    assert report.as_dict()["selected_config"]["strategy"] == "paragraph"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"strategy": "unknown"}, "strategy must be"),
        ({"chunk_sizes": ()}, "chunk_sizes must contain"),
        ({"chunk_sizes": (True,)}, "chunk_sizes must contain"),
        ({"chunk_overlaps": ()}, "chunk_overlaps must contain"),
        ({"chunk_sizes": (2,), "chunk_overlaps": (2,)}, "at least one chunk overlap"),
        ({"top_ks": ()}, "top_ks must contain"),
        ({"top_ks": (101,)}, "top_ks must contain"),
        (
            {
                "chunk_sizes": tuple(range(1, 10)),
                "chunk_overlaps": (0,),
                "top_ks": tuple(range(1, 9)),
            },
            "candidate grid exceeds",
        ),
    ],
)
async def test_optimize_chunking_validates_grid_and_strategy(
    tmp_path: Path, kwargs: dict[str, object], message: str
) -> None:
    await asyncio.to_thread((tmp_path / "guide.md").write_text, "Guidance.", encoding="utf-8")
    case = RetrievalEvaluationCase("case", "query", ("guide.md",))
    with pytest.raises(ValueError, match=message):
        await optimize_chunking(tmp_path, (case,), **kwargs)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_optimize_chunking_rejects_empty_case_sets_and_empty_corpora(tmp_path: Path) -> None:
    case = RetrievalEvaluationCase("case", "query", ("guide.md",))
    with pytest.raises(ValueError, match="at least one retrieval evaluation case"):
        await optimize_chunking(tmp_path, ())

    await asyncio.to_thread((tmp_path / "unsupported.bin").write_bytes, b"no supported document")
    with pytest.raises(ValueError, match="contains no supported files"):
        await optimize_chunking(tmp_path, (case,))
