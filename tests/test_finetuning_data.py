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

"""Tests for bounded supervised fine-tuning data validation and splitting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gabby.finetuning_data import SFTDatasetError, load_sft_dataset, split_sft_dataset


def _example(user: str, assistant: str, *, identifier: str | None = None) -> str:
    value: dict[str, object] = {
        "messages": [
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ]
    }
    if identifier is not None:
        value["id"] = identifier
    return json.dumps(value, ensure_ascii=False)


def test_load_sft_dataset_reports_counts_digest_and_accepts_bom(tmp_path: Path) -> None:
    path = tmp_path / "train.jsonl"
    path.write_text(
        "\ufeff"
        + _example("question", "answer", identifier="one")
        + "\n"
        + _example("follow up", "response")
        + "\n",
        encoding="utf-8",
    )

    report = load_sft_dataset(path)

    assert report.example_count == 2
    assert report.message_count == 4
    assert report.user_message_count == 2
    assert report.assistant_message_count == 2
    assert report.system_message_count == 0
    assert report.total_content_characters == len("questionanswerfollow upresponse")
    assert report.dataset_bytes == path.stat().st_size
    assert len(report.sha256) == 64
    assert report.as_dict()["sha256"] == report.sha256


@pytest.mark.parametrize(
    "content, message",
    [
        ("", "at least one conversation"),
        (
            json.dumps(
                {
                    "messages": [
                        {"role": "assistant", "content": "x"},
                        {"role": "user", "content": "y"},
                    ]
                }
            )
            + "\n",
            "start with user",
        ),
        (
            json.dumps(
                {
                    "messages": [
                        {"role": "user", "content": "x"},
                        {"role": "assistant", "content": "y"},
                        {"role": "assistant", "content": "extra"},
                        {"role": "user", "content": "z"},
                        {"role": "assistant", "content": "w"},
                    ]
                }
            )
            + "\n",
            "alternate",
        ),
        (
            json.dumps(
                {
                    "messages": [
                        {"role": "system", "content": "x"},
                        {"role": "assistant", "content": "y"},
                    ]
                }
            )
            + "\n",
            "system message must precede",
        ),
        (
            json.dumps(
                {
                    "messages": [
                        {"role": "system", "content": "system"},
                        {"role": "user", "content": "x"},
                        {"role": "assistant", "content": "y"},
                        {"role": "system", "content": "z"},
                        {"role": "assistant", "content": "w"},
                    ]
                }
            )
            + "\n",
            "system message may appear only first",
        ),
        (
            json.dumps(
                {
                    "messages": [
                        {"role": "user", "content": "x"},
                        {"role": "assistant", "content": "y"},
                    ],
                    "extra": 1,
                }
            )
            + "\n",
            "only optional id and required messages",
        ),
        (
            '{"messages": [{"role": "user", "content": "x"}, '
            ' {"role": "assistant", "content": "y"}], "id": "x", "id": "y"}\n',
            "repeat keys",
        ),
        (
            '{"messages": [{"role": "user", "content": "x"}, '
            '{"role": "assistant", "content": NaN}]}\n',
            "NaN or Infinity",
        ),
        (
            _example("x", "y", identifier="same")
            + "\n"
            + _example("z", "w", identifier="same")
            + "\n",
            "repeats an example id",
        ),
    ],
)
def test_load_sft_dataset_rejects_malformed_records(
    tmp_path: Path, content: str, message: str
) -> None:
    path = tmp_path / "invalid.jsonl"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SFTDatasetError, match=message):
        load_sft_dataset(path)


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "user", "content": "question"}],
        [{"role": "user", "content": "question"}, {"role": "assistant", "content": " "}],
        [{"role": "user", "content": "question"}, {"role": "tool", "content": "result"}],
        [
            {"role": "user", "content": "question", "name": "client"},
            {"role": "assistant", "content": "answer"},
        ],
    ],
)
def test_load_sft_dataset_rejects_invalid_message_shapes(
    tmp_path: Path, messages: list[dict[str, str]]
) -> None:
    path = tmp_path / "invalid.jsonl"
    path.write_text(json.dumps({"messages": messages}) + "\n", encoding="utf-8")
    with pytest.raises(SFTDatasetError):
        load_sft_dataset(path)


def test_split_sft_dataset_is_reproducible_and_keeps_duplicate_content_together(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text(
        "\n".join(
            [
                _example("same", "reply", identifier="same-a"),
                _example("same", "reply", identifier="same-b"),
                _example("other one", "reply one"),
                _example("other two", "reply two"),
                _example("other three", "reply three"),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"

    first = split_sft_dataset(source, first_dir, validation_fraction=0.4, seed=13)
    second = split_sft_dataset(source, second_dir, validation_fraction=0.4, seed=13)

    assert first == second
    first_train = (first_dir / "train.jsonl").read_text(encoding="utf-8")
    first_validation = (first_dir / "validation.jsonl").read_text(encoding="utf-8")
    assert ("same-a" in first_train) == ("same-b" in first_train)
    assert ("same-a" in first_validation) == ("same-b" in first_validation)
    assert first.train_example_count + first.validation_example_count == 5
    assert json.loads((first_dir / "manifest.json").read_text(encoding="utf-8"))["seed"] == 13
    assert load_sft_dataset(first_dir / "train.jsonl").example_count == first.train_example_count
    assert (
        load_sft_dataset(first_dir / "validation.jsonl").example_count
        == first.validation_example_count
    )


@pytest.mark.parametrize(
    "fraction, seed, message",
    [
        (0, 1, "validation_fraction"),
        (1, 1, "validation_fraction"),
        (float("nan"), 1, "validation_fraction"),
        (True, 1, "validation_fraction"),
        (0.2, True, "seed must be an integer"),
        (0.2, -1, "seed must be an integer"),
    ],
)
def test_split_sft_dataset_validates_options(
    tmp_path: Path, fraction: float, seed: int, message: str
) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text(_example("one", "answer") + "\n", encoding="utf-8")
    with pytest.raises(SFTDatasetError, match=message):
        split_sft_dataset(source, tmp_path / "split", validation_fraction=fraction, seed=seed)


def test_split_sft_dataset_rejects_single_group_and_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "source.jsonl"
    source.write_text(_example("same", "reply") + "\n" + _example("same", "reply") + "\n")
    with pytest.raises(SFTDatasetError, match="two distinct conversations"):
        split_sft_dataset(source, tmp_path / "single")

    source.write_text(_example("one", "answer") + "\n" + _example("two", "answer") + "\n")
    destination = tmp_path / "exists"
    destination.mkdir()
    with pytest.raises(SFTDatasetError, match="already exists"):
        split_sft_dataset(source, destination)


def test_load_sft_dataset_rejects_unavailable_invalid_utf8_and_oversized_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gabby import finetuning_data

    with pytest.raises(SFTDatasetError, match="unavailable"):
        load_sft_dataset(tmp_path / "missing.jsonl")

    path = tmp_path / "invalid.jsonl"
    path.write_bytes(b"\xff\xfe\n")
    with pytest.raises(SFTDatasetError, match="must use UTF-8"):
        load_sft_dataset(path)

    monkeypatch.setattr(finetuning_data, "MAX_SFT_EXAMPLE_BYTES", 8)
    path.write_bytes(b"x" * 10 + b"\n")
    with pytest.raises(SFTDatasetError, match="1 MiB example limit"):
        load_sft_dataset(path)


def test_load_sft_dataset_rejects_identifier_limits_and_example_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gabby import finetuning_data

    path = tmp_path / "invalid.jsonl"
    path.write_text(_example("question", "answer", identifier=" ") + "\n", encoding="utf-8")
    with pytest.raises(SFTDatasetError, match="id must be a non-empty"):
        load_sft_dataset(path)

    path.write_text(_example("question", "answer", identifier="x" * 257) + "\n", encoding="utf-8")
    with pytest.raises(SFTDatasetError, match="at most 256 characters"):
        load_sft_dataset(path)

    monkeypatch.setattr(finetuning_data, "MAX_SFT_EXAMPLES", 1)
    path.write_text(_example("one", "answer") + "\n" + _example("two", "answer") + "\n")
    with pytest.raises(SFTDatasetError, match="exceeds 1 examples"):
        load_sft_dataset(path)


def test_split_sft_dataset_requires_existing_parent_and_cleans_failed_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gabby import finetuning_data

    source = tmp_path / "source.jsonl"
    source.write_text(_example("one", "answer") + "\n" + _example("two", "answer") + "\n")
    with pytest.raises(SFTDatasetError, match="parent must already exist"):
        split_sft_dataset(source, tmp_path / "missing" / "split")

    destination = tmp_path / "split"

    def fail_write(*_args: object, **_kwargs: object) -> tuple[int, str, int, str]:
        raise OSError("simulated write failure")

    monkeypatch.setattr(finetuning_data, "_write_sft_split", fail_write)
    with pytest.raises(OSError, match="simulated write failure"):
        split_sft_dataset(source, destination)
    assert not destination.exists()
