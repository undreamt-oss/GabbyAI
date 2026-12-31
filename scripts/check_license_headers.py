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

"""Check ordered Apache license headers on maintained source and documentation files."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HASH_SUFFIXES = {
    ".py",
    ".yaml",
    ".yml",
    ".toml",
    ".conf",
    ".sh",
    ".bash",
}
HASH_FILENAMES = {
    "Dockerfile",
    ".dockerignore",
    ".editorconfig",
    ".gitignore",
    "CODEOWNERS",
    "post_compile",
}
SLASH_SUFFIXES = {
    ".go",
    ".rs",
    ".js",
    ".mjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".java",
    ".c",
    ".h",
}
COPYRIGHT = "Copyright 2026-present Gabby Contributors."
LICENSE_TEXT = (
    'Licensed under the Apache License, Version 2.0 (the "License");',
    "you may not use this file except in compliance with the License.",
    "You may obtain a copy of the License at",
    "",
    "     https://www.apache.org/licenses/LICENSE-2.0",
    "",
    "Unless required by applicable law or agreed to in writing, software",
    'distributed under the License is distributed on an "AS IS" BASIS,',
    "WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.",
    "See the License for the specific language governing permissions and",
    "limitations under the License.",
)
NON_COMMENTABLE_EXCEPTIONS = (
    "LICENSE contains the license text and does not receive a recursive header",
    "JSON, JSONL, and lockfiles do not support portable comments",
    "src/gabby/py.typed must remain empty for PEP 561",
    "binary and generated build artifacts are excluded",
    "Procfile process declarations and empty workspace marker files are excluded",
)


def header_for(path: Path) -> list[str] | None:
    """Return the exact comment block for one supported file format."""
    if path.suffix in HASH_SUFFIXES or path.name in HASH_FILENAMES:
        return [
            *(f"# {line}" if line else "#" for line in LICENSE_TEXT),
            "#",
            f"# {COPYRIGHT}",
        ]
    elif path.suffix in SLASH_SUFFIXES:
        return [
            *(f"// {line}" if line else "//" for line in LICENSE_TEXT),
            "//",
            f"// {COPYRIGHT}",
        ]
    elif path.suffix == ".sql":
        return [
            *(f"-- {line}" if line else "--" for line in LICENSE_TEXT),
            "--",
            f"-- {COPYRIGHT}",
        ]
    elif path.suffix in {".md", ".mdx"}:
        return ["<!--", *LICENSE_TEXT, COPYRIGHT, "-->"]
    elif path.suffix == ".css":
        return [
            "/*",
            *(f" * {line}" if line else " *" for line in LICENSE_TEXT),
            f" * {COPYRIGHT}",
            " */",
        ]
    elif path.name == "Makefile":
        return [
            *(f"# {line}" if line else "#" for line in LICENSE_TEXT),
            "#",
            f"# {COPYRIGHT}",
        ]
    else:
        return None


def eligible_paths() -> list[Path]:
    """Find Git-tracked files covered by the repository's header policy."""
    tracked = (
        subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
        .stdout.decode("utf-8")
        .split("\0")
    )
    result: list[Path] = []
    for relative_name in tracked:
        if not relative_name:
            continue
        relative = Path(relative_name)
        path = ROOT / relative
        if relative.as_posix() in {
            "LICENSE",
            "src/gabby/py.typed",
            ".github/PULL_REQUEST_TEMPLATE.md",
        } or relative.as_posix().startswith(".github/ISSUE_TEMPLATE/"):
            continue
        if header_for(path) is not None:
            result.append(path)
    return sorted(result)


def content_start(lines: list[str], path: Path) -> int:
    """Skip required directives or Markdown front matter before a file header."""
    if path.suffix in {".md", ".mdx"} and lines and lines[0].strip() == "---":
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                return index + 1
        return 0
    if path.suffix not in {".py", ".sh", ".bash"} and path.name != "post_compile":
        return 0
    start = 1 if lines and lines[0].startswith("#!") else 0
    if path.suffix == ".py":
        for index, line in enumerate(lines[:2]):
            if re.match(r"#.*coding[:=]\s*[-\w.]+", line):
                start = max(start, index + 1)
    return start


def validate(path: Path) -> str | None:
    expected_lines = header_for(path)
    assert expected_lines is not None
    lines = path.read_text(encoding="utf-8").splitlines()
    start = content_start(lines, path)
    actual = lines[start : start + len(expected_lines)]
    if actual != expected_lines:
        return "header missing, malformed, or not in the requested Apache-then-copyright order"
    separator = start + len(expected_lines)
    if separator >= len(lines) or lines[separator] != "":
        return "header must be followed by one blank line"
    return None


def main() -> int:
    failures: list[tuple[Path, str]] = []
    for path in eligible_paths():
        error = validate(path)
        if error is not None:
            failures.append((path, error))
    if failures:
        for path, error in failures:
            print(f"{path.relative_to(ROOT)}: {error}")
        return 1
    print(
        f"All {len(eligible_paths())} maintained source, test, configuration, and Markdown files "
        "have ordered Apache-2.0 headers."
    )
    for exception in NON_COMMENTABLE_EXCEPTIONS:
        print(f"Excluded by file-format contract: {exception}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
