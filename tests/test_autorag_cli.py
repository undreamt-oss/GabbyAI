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

"""Tests for bounded AutoRAG command arguments and summary parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

import gabby.autorag_cli as autorag_cli
from gabby.config import ConfigError


def test_autorag_argument_builders_resolve_inputs_and_refuse_overwrite(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    qa = tmp_path / "qa.csv"
    corpus = tmp_path / "corpus.csv"
    for path in (config, qa, corpus):
        path.write_text("input", encoding="utf-8")
    project = tmp_path / "project"

    arguments = autorag_cli.autorag_evaluate_arguments(
        config=config, qa_data=qa, corpus_data=corpus, project_dir=project
    )
    assert arguments[0] == "evaluate"
    assert str(config.resolve()) in arguments
    assert str(project.resolve()) in arguments
    project.write_text("not directory", encoding="utf-8")
    with pytest.raises(ConfigError, match="project_dir must be a directory"):
        autorag_cli.autorag_evaluate_arguments(
            config=config, qa_data=qa, corpus_data=corpus, project_dir=project
        )

    trial = tmp_path / "trial"
    trial.mkdir()
    extract = autorag_cli.autorag_extract_arguments(
        trial_path=trial, output_path=tmp_path / "best.yaml"
    )
    assert extract[:3] == ["extract_best_config", "--trial_path", str(trial.resolve())]
    with pytest.raises(ConfigError, match="refusing to overwrite"):
        autorag_cli.autorag_extract_arguments(trial_path=trial, output_path=config)


@pytest.mark.parametrize("missing", ["config", "qa", "corpus"])
def test_autorag_evaluate_requires_regular_input_files(tmp_path: Path, missing: str) -> None:
    paths = {name: tmp_path / f"{name}.csv" for name in ("config", "qa", "corpus")}
    for name, path in paths.items():
        if name != missing:
            path.write_text("data", encoding="utf-8")
    with pytest.raises(ConfigError, match="regular, non-symlink file"):
        autorag_cli.autorag_evaluate_arguments(
            config=paths["config"],
            qa_data=paths["qa"],
            corpus_data=paths["corpus"],
            project_dir=tmp_path / "output",
        )


def test_autorag_summary_preserves_strings_and_rejects_malformed_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "summary.csv"
    path.write_text("metric,score\nrecall,0.91\n", encoding="utf-8-sig")
    report = autorag_cli.read_autorag_summary(path)
    assert report["columns"] == ["metric", "score"]
    assert report["rows"] == [{"metric": "recall", "score": "0.91"}]

    path.write_text("metric,metric\nrecall,0.91\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="repeat CSV column"):
        autorag_cli.read_autorag_summary(path)
    path.write_text("metric\nrecall,extra\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="more fields"):
        autorag_cli.read_autorag_summary(path)
    path.write_text("", encoding="utf-8")
    with pytest.raises(ConfigError, match="CSV header"):
        autorag_cli.read_autorag_summary(path)

    monkeypatch.setattr(autorag_cli, "MAX_AUTORAG_SUMMARY_ROWS", 1)
    path.write_text("metric\na\nb\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="10000-row limit"):
        autorag_cli.read_autorag_summary(path)


def test_autorag_summary_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.csv"
    target.write_text("metric\nvalue\n", encoding="utf-8")
    link = tmp_path / "link.csv"
    try:
        link.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlinks unavailable (enable Developer Mode or run elevated)")
        raise
    with pytest.raises(ConfigError, match="regular, non-symlink"):
        autorag_cli.read_autorag_summary(link)


def test_autorag_summary_rejects_oversized_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target.csv"
    target.write_text("metric\nvalue\n", encoding="utf-8")
    monkeypatch.setattr(autorag_cli, "MAX_AUTORAG_SUMMARY_BYTES", 2)
    with pytest.raises(ConfigError, match="10 MiB size limit"):
        autorag_cli.read_autorag_summary(target)
