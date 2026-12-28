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

"""Measured local optimization of retrieval pipeline parameters."""

from __future__ import annotations

import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from .ingestion import FileIngestor, LlamaIndexSentenceChunker, ParagraphChunker
from .knowledge import SQLiteFTS5Store
from .retrieval_evaluation import RetrievalEvaluationCase, evaluate_retriever

ChunkingStrategy = Literal["paragraph", "llamaindex"]
MAX_CHUNKING_CANDIDATES = 64
MAX_CHUNK_SIZE = 100_000


@dataclass(frozen=True)
class ChunkingCandidateResult:
    """Indexing and measured retrieval scores for one local pipeline candidate."""

    strategy: ChunkingStrategy
    chunk_size: int
    chunk_overlap: int
    source_count: int
    document_count: int
    case_count: int
    passed_count: int
    mean_precision: float
    mean_recall: float
    mean_reciprocal_rank: float
    mean_ndcg: float
    ingestion_duration_ms: float
    evaluation_duration_ms: float
    top_k: int | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready candidate report with explicit chunk-size units."""
        unit = "tokens" if self.strategy == "llamaindex" else "characters"
        return {
            "strategy": self.strategy,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "top_k": self.top_k,
            "unit": unit,
            "source_count": self.source_count,
            "document_count": self.document_count,
            "case_count": self.case_count,
            "passed_count": self.passed_count,
            "mean_precision": self.mean_precision,
            "mean_recall": self.mean_recall,
            "mean_reciprocal_rank": self.mean_reciprocal_rank,
            "mean_ndcg": self.mean_ndcg,
            "ingestion_duration_ms": self.ingestion_duration_ms,
            "evaluation_duration_ms": self.evaluation_duration_ms,
        }


@dataclass(frozen=True)
class ChunkingOptimizationReport:
    """Deterministic ranking of measured local retrieval pipeline candidates."""

    candidates: tuple[ChunkingCandidateResult, ...]
    selected: ChunkingCandidateResult

    def as_dict(self) -> dict[str, Any]:
        """Return the complete experiment and its selected pipeline configuration."""
        return {
            "version": 1,
            "objective": [
                "passed_count",
                "mean_ndcg",
                "mean_reciprocal_rank",
                "mean_recall",
                "mean_precision",
                "lower_evaluation_duration_ms",
                "lower_top_k",
            ],
            "selected_config": self.selected.as_dict(),
            "candidates": [candidate.as_dict() for candidate in self.candidates],
        }


async def optimize_chunking(
    root: str | Path,
    cases: Sequence[RetrievalEvaluationCase],
    *,
    strategy: ChunkingStrategy = "paragraph",
    chunk_sizes: Sequence[int] = (256, 512, 1024),
    chunk_overlaps: Sequence[int] = (0, 64),
    top_ks: Sequence[int] | None = None,
) -> ChunkingOptimizationReport:
    """Compare chunking and retrieval-depth choices using isolated indexes and labeled queries.

    Each candidate is ingested into a temporary SQLite database, so an experiment never
    changes a developer's active knowledge store. Selection prioritizes successful cases,
    then nDCG, reciprocal rank, recall, precision, and evaluation time.
    """
    if not isinstance(strategy, str) or strategy not in {"paragraph", "llamaindex"}:
        raise ValueError("strategy must be 'paragraph' or 'llamaindex'")
    if not isinstance(cases, Sequence) or not cases:
        raise ValueError("cases must contain at least one retrieval evaluation case")
    if not chunk_sizes or any(
        isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= MAX_CHUNK_SIZE
        for size in chunk_sizes
    ):
        raise ValueError(f"chunk_sizes must contain integers from 1 through {MAX_CHUNK_SIZE}")
    if not chunk_overlaps or any(
        isinstance(overlap, bool)
        or not isinstance(overlap, int)
        or not 0 <= overlap < MAX_CHUNK_SIZE
        for overlap in chunk_overlaps
    ):
        raise ValueError(
            f"chunk_overlaps must contain integers from 0 through {MAX_CHUNK_SIZE - 1}"
        )

    configurations = tuple(
        dict.fromkeys(
            (size, overlap) for size in chunk_sizes for overlap in chunk_overlaps if overlap < size
        )
    )
    if not configurations:
        raise ValueError("at least one chunk overlap must be smaller than a chunk size")
    if top_ks is not None:
        if not top_ks or any(
            isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 100
            for top_k in top_ks
        ):
            raise ValueError("top_ks must contain integers from 1 through 100")
        top_ks = tuple(dict.fromkeys(top_ks))
    retrieval_depths: tuple[int | None, ...] = tuple(top_ks) if top_ks is not None else (None,)
    if len(configurations) * len(retrieval_depths) > MAX_CHUNKING_CANDIDATES:
        raise ValueError(
            f"combined candidate grid exceeds {MAX_CHUNKING_CANDIDATES} configurations"
        )

    results: list[ChunkingCandidateResult] = []
    with tempfile.TemporaryDirectory(prefix="gabby-chunk-optimization-") as temporary:
        for index, (chunk_size, chunk_overlap) in enumerate(configurations):
            store = SQLiteFTS5Store(Path(temporary) / f"candidate-{index}.db")
            chunker = (
                LlamaIndexSentenceChunker(
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                )
                if strategy == "llamaindex"
                else ParagraphChunker(
                    max_chars=chunk_size,
                    overlap_chars=chunk_overlap,
                )
            )
            ingestion_started = time.perf_counter()
            ingestion = await FileIngestor(store, root, chunker=chunker).ingest_directory()
            ingestion_duration_ms = (time.perf_counter() - ingestion_started) * 1000
            if ingestion.source_count == 0:
                raise ValueError("knowledge root contains no supported files to optimize")
            for top_k in retrieval_depths:
                candidate_cases = (
                    tuple(replace(case, limit=top_k) for case in cases)
                    if top_k is not None
                    else cases
                )
                evaluation = await evaluate_retriever(store, candidate_cases)
                results.append(
                    ChunkingCandidateResult(
                        strategy=strategy,
                        chunk_size=chunk_size,
                        chunk_overlap=chunk_overlap,
                        source_count=ingestion.source_count,
                        document_count=ingestion.document_count,
                        case_count=len(evaluation.results),
                        passed_count=evaluation.passed_count,
                        mean_precision=evaluation.mean_precision,
                        mean_recall=evaluation.mean_recall,
                        mean_reciprocal_rank=evaluation.mean_reciprocal_rank,
                        mean_ndcg=evaluation.mean_ndcg,
                        ingestion_duration_ms=ingestion_duration_ms,
                        evaluation_duration_ms=evaluation.duration_ms,
                        top_k=top_k,
                    )
                )

    ordered = tuple(
        sorted(
            results,
            key=lambda result: (
                -result.passed_count,
                -result.mean_ndcg,
                -result.mean_reciprocal_rank,
                -result.mean_recall,
                -result.mean_precision,
                result.evaluation_duration_ms,
                result.top_k if result.top_k is not None else 0,
                result.chunk_size,
                result.chunk_overlap,
            ),
        )
    )
    return ChunkingOptimizationReport(candidates=ordered, selected=ordered[0])
