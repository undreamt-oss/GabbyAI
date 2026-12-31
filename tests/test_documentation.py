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

"""Tests for repository documentation policy checks."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import check_documentation
from scripts.check_documentation import architecture_decision_errors, markdown_errors


def test_markdown_heading_check_rejects_legacy_license_comment_terminator(
    tmp_path: Path,
) -> None:
    document = tmp_path / "example.md"
    document.write_text("-->\n\n# Example\n", encoding="utf-8")

    errors = markdown_errors(document)

    assert any("must begin with an H1 heading" in error for error in errors)


def test_repository_homepages_keep_h1_inside_their_layout_wrappers() -> None:
    root = Path(__file__).resolve().parents[1]

    for document in (root / "README.md", root / "docs" / "index.md"):
        errors = markdown_errors(document)

        assert not any("must begin with an H1 heading" in error for error in errors)


def test_markdown_files_only_include_tracked_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracked = tmp_path / "docs" / "guide.md"
    untracked = tmp_path / ".agents" / "skills" / "local.md"
    tracked.parent.mkdir(parents=True)
    untracked.parent.mkdir(parents=True)
    tracked.touch()
    untracked.touch()
    monkeypatch.setattr(check_documentation, "ROOT", tmp_path)
    monkeypatch.setattr(
        check_documentation.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=b"docs/guide.md\0"),
    )

    assert check_documentation.markdown_files() == [tracked]


def test_vitepress_home_requires_a_nonempty_hero_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    document = docs / "index.md"
    monkeypatch.setattr(check_documentation, "ROOT", tmp_path)

    document.write_text(
        "---\nlayout: home\nhero:\n  name: GabbyAI\n  text: Build agents\n---\n\n## Status\n",
        encoding="utf-8",
    )
    assert not any("must begin with an H1 heading" in error for error in markdown_errors(document))

    document.write_text(
        "---\nlayout: home\nhero:\n  name: GabbyAI\n  text:\n---\n\n## Status\n",
        encoding="utf-8",
    )
    assert any("must begin with an H1 heading" in error for error in markdown_errors(document))


def test_root_relative_site_routes_and_relative_links_resolve(tmp_path: Path) -> None:
    related = tmp_path / "related.md"
    related.write_text("# Related\n", encoding="utf-8")
    document = tmp_path / "page.md"
    document.write_text(
        "# Page\n\n[Feature](/FEATURES)\n[Related](related.md)\n",
        encoding="utf-8",
    )

    errors = markdown_errors(document)

    assert not any("local link does not exist" in error for error in errors)
    assert not any("must begin with an H1 heading" in error for error in errors)


def test_architecture_decisions_require_unique_numbered_index_entries(tmp_path: Path) -> None:
    (tmp_path / "0001-first.md").write_text("# ADR 0001: First\n", encoding="utf-8")
    (tmp_path / "0001-second.md").write_text("# ADR 0001: Second\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Architecture Decision Records\n\n- [First](0001-first.md)\n- [Second](0001-second.md)\n",
        encoding="utf-8",
    )

    errors = architecture_decision_errors(tmp_path)

    assert any("duplicate ADR ID 0001" in error for error in errors)


def test_architecture_decisions_require_filename_heading_and_index_agreement(
    tmp_path: Path,
) -> None:
    (tmp_path / "0001-first.md").write_text("# ADR 0002: First\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Architecture Decision Records\n\n- [Stale](0002-stale.md)\n",
        encoding="utf-8",
    )

    errors = architecture_decision_errors(tmp_path)

    assert any("heading ID must match filename ID 0001" in error for error in errors)
    assert any("missing from index: 0001-first.md" in error for error in errors)
    assert any("index references missing ADR: 0002-stale.md" in error for error in errors)


def test_architecture_decisions_accept_consistent_index(tmp_path: Path) -> None:
    (tmp_path / "0001-first.md").write_text("# ADR 0001: First\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "# Architecture Decision Records\n\n- [First](0001-first.md)\n",
        encoding="utf-8",
    )

    assert architecture_decision_errors(tmp_path) == []
