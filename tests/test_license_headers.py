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

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_documentation, check_license_headers


@pytest.mark.parametrize(
    ("filename", "first_line", "last_line"),
    [
        ("guide.md", "<!--", "-->"),
        (
            "test.py",
            '# Licensed under the Apache License, Version 2.0 (the "License");',
            "# Copyright 2026-present Gabby Contributors.",
        ),
        (
            "agent.yaml",
            '# Licensed under the Apache License, Version 2.0 (the "License");',
            "# Copyright 2026-present Gabby Contributors.",
        ),
        (
            "settings.toml",
            '# Licensed under the Apache License, Version 2.0 (the "License");',
            "# Copyright 2026-present Gabby Contributors.",
        ),
        (
            "runtime.ts",
            '// Licensed under the Apache License, Version 2.0 (the "License");',
            "// Copyright 2026-present Gabby Contributors.",
        ),
        ("style.css", "/*", " */"),
        (
            "query.sql",
            '-- Licensed under the Apache License, Version 2.0 (the "License");',
            "-- Copyright 2026-present Gabby Contributors.",
        ),
    ],
)
def test_header_uses_native_comment_syntax(filename: str, first_line: str, last_line: str) -> None:
    header = check_license_headers.header_for(Path(filename))

    assert header is not None
    assert header[0] == first_line
    assert header[-1] == last_line


def test_markdown_header_is_validated_after_front_matter(tmp_path: Path) -> None:
    path = tmp_path / "index.md"
    header = check_license_headers.header_for(path)
    assert header is not None
    path.write_text("---\nlayout: home\n---\n" + "\n".join(header) + "\n\n# Home\n")

    assert check_license_headers.validate(path) is None


def test_python_header_is_validated_after_shebang(tmp_path: Path) -> None:
    path = tmp_path / "script.py"
    header = check_license_headers.header_for(path)
    assert header is not None
    path.write_text("#!/usr/bin/env python3\n" + "\n".join(header) + "\n\nprint('ok')\n")

    assert check_license_headers.validate(path) is None


def test_documentation_checker_skips_header_after_front_matter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    path = docs / "index.md"
    header = check_license_headers.header_for(path)
    assert header is not None
    path.write_text(
        "---\nlayout: home\nhero:\n  name: Example\n  text: Start\n---\n"
        + "\n".join(header)
        + "\n\n## More to explore\n"
    )
    monkeypatch.setattr(check_documentation, "ROOT", tmp_path)

    assert check_documentation.markdown_errors(path) == []


@pytest.mark.parametrize("filename", ["data.json", "events.jsonl", "uv.lock", "Procfile"])
def test_formats_without_header_comment_syntax_are_excluded(filename: str) -> None:
    assert check_license_headers.header_for(Path(filename)) is None
