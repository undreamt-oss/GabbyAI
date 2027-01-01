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

"""CLI tests for signed skill package workflows."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gabby import EmbeddingInputFormat
from gabby.cli import _load_trusted_skill_keys, _resolve_trusted_skill_keys, main
from gabby.config import ConfigError, load_agent, load_skill
from gabby.knowledge import Document, SQLiteFTS5Store
from gabby.runtime import ExecutionResult
from gabby.skill_packages import install_skill, pack_skill
from gabby.skill_signing import sign_skill_package
from gabby.tracing import ExecutionTrace


@pytest.mark.asyncio
async def test_comparison_cli_runs_variants_and_writes_comparison_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse

    import gabby.cli as cli_module

    dataset = tmp_path / "cases.jsonl"
    await asyncio.to_thread(
        dataset.write_text,
        '{"id":"case","input":"question","expected_output":"answer"}\n',
        encoding="utf-8",
    )
    first = tmp_path / "first.yaml"
    second = tmp_path / "second.yaml"
    await asyncio.to_thread(first.write_text, "fixture", encoding="utf-8")
    await asyncio.to_thread(second.write_text, "fixture", encoding="utf-8")
    manifest = tmp_path / "comparison.yaml"
    await asyncio.to_thread(
        manifest.write_text,
        "format: gabby-evaluation-comparison/v1\n"
        "dataset: cases.jsonl\n"
        "repeat: 2\n"
        "variants:\n"
        "  - id: baseline\n    agent: first.yaml\n"
        "  - id: candidate\n    agent: second.yaml\n",
        encoding="utf-8",
    )

    class FakeAgent:
        def __init__(self, model_name: str) -> None:
            self.model = {"model": model_name}

    @contextlib.asynccontextmanager
    async def fake_agent(definition: FakeAgent, *_: Any, **__: Any) -> Any:
        yield definition

    reports = iter(
        [
            SimpleNamespace(
                as_dict=lambda: {"pass_rate": 1.0},
                passed_count=1,
                results=[object()],
            ),
            SimpleNamespace(
                as_dict=lambda: {"pass_rate": 0.0},
                passed_count=0,
                results=[object()],
            ),
        ]
    )
    seen: list[tuple[str, int, int]] = []

    async def evaluate(agent: FakeAgent, cases: list[Any], *, repeat: int) -> Any:
        seen.append((agent.model["model"], len(cases), repeat))
        return next(reports)

    monkeypatch.setattr(cli_module, "load_agent", lambda path: FakeAgent(Path(path).stem))
    monkeypatch.setattr(cli_module, "_cli_agent_from_args", fake_agent)
    monkeypatch.setattr(cli_module, "evaluate_agent", evaluate)
    output = tmp_path / "report.json"
    args = argparse.Namespace(config=manifest, trusted_key=[], trusted_key_dir=None, output=output)

    assert await cli_module._run_comparison_command(args) == 1
    payload = json.loads(await asyncio.to_thread(output.read_text, encoding="utf-8"))
    assert payload["reference_variant"] == "baseline"
    assert payload["variants"][1]["pass_rate_delta_vs_first"] == -1.0
    assert seen == [("first", 1, 2), ("second", 1, 2)]

    args.output = None
    reports = iter(
        [
            SimpleNamespace(as_dict=lambda: {"pass_rate": 1.0}, passed_count=1, results=[object()]),
            SimpleNamespace(as_dict=lambda: {"pass_rate": 1.0}, passed_count=1, results=[object()]),
        ]
    )
    assert await cli_module._run_comparison_command(args) == 0
    assert seen == [
        ("first", 1, 2),
        ("second", 1, 2),
        ("first", 1, 2),
        ("second", 1, 2),
    ]
    assert '"format": "gabby-evaluation-comparison-report/v1"' in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("[]", "unknown fields or is not a YAML object"),
        ("format: wrong\ndataset: data.jsonl\nvariants: []\n", "format must be"),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: data.jsonl\n"
            "repeat: true\nvariants: [a, b]\n",
            "repeat must be an integer",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: data.jsonl\nvariants: [a]\n",
            "between 2 and 8 variants",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [null, {id: second, agent: other.yaml}]\n",
            "variant 1 has unknown fields or is not an object",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [{id: first, agent: one.yaml, unexpected: true}, "
            "{id: second, agent: two.yaml}]\n",
            "variant 1 has unknown fields or is not an object",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [{id: 'bad id', agent: one.yaml}, {id: second, agent: two.yaml}]\n",
            "id must be a short identifier",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [{id: same, agent: one.yaml}, {id: same, agent: two.yaml}]\n",
            "id 'same' is repeated",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [{id: first, agent: one.yaml, knowledge_db: db.sqlite, "
            "knowledge_base: named}, {id: second, agent: two.yaml}]\n",
            "must choose knowledge_db or knowledge_base",
        ),
        (
            "format: gabby-evaluation-comparison/v1\ndataset: cases.jsonl\n"
            "variants: [{id: first, agent: one.yaml, knowledge_base: 3}, "
            "{id: second, agent: two.yaml}]\n",
            "knowledge_base must be a name",
        ),
    ],
)
async def test_comparison_cli_rejects_invalid_manifests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: str, message: str
) -> None:
    import argparse

    import gabby.cli as cli_module

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: SimpleNamespace(model={}))
    await asyncio.to_thread(
        (tmp_path / "cases.jsonl").write_text,
        '{"id":"case","input":"question","expected_output":"answer"}\n',
        encoding="utf-8",
    )
    manifest = tmp_path / "comparison.yaml"
    await asyncio.to_thread(manifest.write_text, contents, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        await cli_module._run_comparison_command(
            argparse.Namespace(config=manifest, trusted_key=[], trusted_key_dir=None, output=None)
        )


@pytest.mark.parametrize(
    "contents",
    ["not json", "{}", '{"pass_rate":true}', '{"score":"0.7"}', '{"score":NaN}'],
)
def test_evaluation_baseline_rejects_invalid_or_non_finite_scores(
    tmp_path: Path, contents: str
) -> None:
    from gabby.cli import _load_evaluation_baseline

    baseline = tmp_path / "baseline.json"
    baseline.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        _load_evaluation_baseline(baseline)


def test_cli_typer_help_lists_guided_and_existing_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--help"]) == 0
    output = capsys.readouterr().out
    assert "interactive" in output
    assert "knowledge" in output
    assert "serve" in output


def test_cli_root_short_help_is_supported(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["-h"]) == 0
    assert "interactive" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [[], ["unknown-command"]])
def test_cli_usage_errors_return_status_two(arguments: list[str]) -> None:
    assert main(arguments) == 2


def test_cli_forwarding_preserves_argument_delimiter(monkeypatch: pytest.MonkeyPatch) -> None:
    import gabby.cli as cli_module

    captured: list[str] = []

    def capture_legacy_arguments(arguments: list[str]) -> int:
        captured.extend(arguments)
        return 0

    monkeypatch.setattr(cli_module, "_legacy_main", capture_legacy_arguments)

    assert main(["run", "agent.yaml", "--", "--help"]) == 0
    assert captured == ["run", "agent.yaml", "--", "--help"]


@pytest.mark.parametrize(
    ("provider", "model", "api_key_env"),
    [
        ("openai_compatible", "gpt-test-model", "OPENAI_API_KEY"),
        ("anthropic", "claude-test-model", "ANTHROPIC_API_KEY"),
        ("gemini", "gemini-test-model", "GEMINI_API_KEY"),
    ],
)
def test_cli_interactive_creation_uses_legacy_init_and_validation(
    monkeypatch: pytest.MonkeyPatch, provider: str, model: str, api_key_env: str
) -> None:
    import gabby.cli as cli_module

    prompts = iter(("create", "agent.yaml", provider, model, api_key_env))
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(cli_module, "_prompt_ask", lambda *_args, **_kwargs: next(prompts))
    monkeypatch.setattr(cli_module, "_confirm_prompt", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        cli_module,
        "_run_legacy_command",
        lambda command, arguments: calls.append((command, arguments)),
    )

    assert main(["interactive"]) == 0
    assert calls == [
        (
            "init",
            [
                "agent.yaml",
                "--model-provider",
                provider,
                "--model",
                model,
                "--api-key-env",
                api_key_env,
            ],
        ),
        ("validate", ["agent.yaml"]),
    ]


@pytest.mark.parametrize(
    ("template", "environment_type"),
    [
        ("generic", "generic"),
        ("research", "research"),
        ("data-analysis", "data"),
        ("customer-support", "customer_support"),
    ],
)
def test_cli_init_generates_valid_non_overwriting_agent(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    template: str,
    environment_type: str,
) -> None:
    output = tmp_path / f"{template}.yaml"

    assert main(["init", str(output), "--template", template]) == 0
    created = capsys.readouterr()
    assert "Created" in created.out
    definition = load_agent(output)
    assert definition.environment["type"] == environment_type
    assert definition.model["api_key_env"] == "OPENAI_API_KEY"
    assert "api_key" not in definition.model
    if template == "customer-support":
        assert "Never invent policy terms" in definition.instructions
        assert "unless a configured tool confirms it" in definition.instructions
    assert main(["validate", str(output)]) == 0
    capsys.readouterr()

    original = output.read_text(encoding="utf-8")
    assert main(["init", str(output), "--template", "research"]) == 2
    capsys.readouterr()
    assert output.read_text(encoding="utf-8") == original


def test_cli_skill_init_creates_packable_non_overwriting_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "skills" / "research"
    source.parent.mkdir()

    assert (
        main(
            [
                "skill",
                "init",
                "research/evidence-synthesis",
                "--output",
                str(source),
                "--description",
                "Synthesize research with traceable claims.",
            ]
        )
        == 0
    )
    capsys.readouterr()

    skill = load_skill(source / "skill.yaml")
    assert skill.name == "research/evidence-synthesis"
    assert skill.version == "0.1.0"
    assert "## Verification" in skill.instructions
    assert skill.examples
    archive = tmp_path / "evidence-synthesis.gabskill"
    assert main(["skill", "pack", str(source), "--output", str(archive)]) == 0
    assert archive.is_file()
    capsys.readouterr()

    files_before = {path.name: path.read_bytes() for path in source.iterdir()}
    assert main(["skill", "init", "research/evidence-synthesis", "--output", str(source)]) == 2
    capsys.readouterr()
    assert {path.name: path.read_bytes() for path in source.iterdir()} == files_before


def test_cli_specialist_project_scaffold_is_complete_and_non_overwriting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from gabby.finetuning_config import load_finetuning_job_config
    from gabby.finetuning_data import load_sft_dataset

    project = tmp_path / "specialist"
    assert main(["specialist", "init", "--project", str(project)]) == 0
    output = capsys.readouterr().out
    assert "Created specialist project" in output
    assert (project / "README.md").is_file()
    assert (project / "specialist.yaml").is_file()
    assert (project / "knowledge" / ".gitkeep").is_file()
    assert load_sft_dataset(project / "finetuning" / "sft.jsonl").example_count == 1
    assert load_agent(project / "agent.yaml").model["api_key_env"] == "OPENAI_API_KEY"

    training = project / "finetuning" / "training.yaml"
    training.write_text(
        training.read_text(encoding="utf-8").replace("replace-with-hf-model-id", "org/model"),
        encoding="utf-8",
    )
    (project / "finetuning" / "split").mkdir()
    (project / "finetuning" / "split" / "train.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q"},{"role":"assistant","content":"a"}]}\n',
        encoding="utf-8",
    )
    (project / "finetuning" / "split" / "validation.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q2"},{"role":"assistant","content":"a2"}]}\n',
        encoding="utf-8",
    )
    assert load_finetuning_job_config(training).config.method == "lora"

    before = {
        path.relative_to(project): path.read_bytes()
        for path in project.rglob("*")
        if path.is_file()
    }
    assert main(["specialist", "init", "--project", str(project)]) == 2
    capsys.readouterr()
    assert before == {
        path.relative_to(project): path.read_bytes()
        for path in project.rglob("*")
        if path.is_file()
    }


def test_cli_specialist_dataset_validate_and_fingerprint_sft(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = tmp_path / "sft.jsonl"
    dataset.write_text(
        '{"messages":[{"role":"user","content":"question"},'
        '{"role":"assistant","content":"answer"}]}\n',
        encoding="utf-8",
    )
    assert main(["specialist", "dataset", "validate", "sft", str(dataset)]) == 0
    assert "Valid SFT dataset: 1 conversations, 2 messages" in capsys.readouterr().out
    assert main(["specialist", "dataset", "fingerprint", "sft", str(dataset)]) == 0
    output = capsys.readouterr().out
    assert "Valid sft dataset: 1 examples" in output
    assert "sha256:" in output


def test_cli_specialist_package_validate_pack_and_inspect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "source"
    project.mkdir()
    (project / "agent.yaml").write_text(
        "name: cli-specialist\n"
        "model: {provider: openai_compatible, model: fixture-model}\n"
        "instructions: Answer carefully.\ntools: []\n"
        "policies: {allowed_tools: [], max_steps: 1, timeout_seconds: 5}\n",
        encoding="utf-8",
    )
    (project / "eval.jsonl").write_text(
        '{"id":"one","input":"question","expected_output":"answer"}\n', encoding="utf-8"
    )
    manifest = project / "specialist.yaml"
    manifest.write_text(
        "format: gabby-specialist\nformat_version: 1\nname: cli-specialist\n"
        "version: 1.0.0\nagent: agent.yaml\nknowledge_bases: []\n"
        "evaluations: [{id: regression, kind: agent, dataset: eval.jsonl}]\n"
        "compatibility: {gabby: '>=0.1', python: '>=3.11'}\n",
        encoding="utf-8",
    )
    assert main(["specialist", "package", "validate", str(manifest)]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == "cli-specialist"
    archive = tmp_path / "specialist.gabsp"
    assert main(["specialist", "package", "pack", str(manifest), "--output", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == str(archive.resolve())
    assert main(["specialist", "package", "inspect", str(archive)]) == 0
    assert json.loads(capsys.readouterr().out)["model"]["id"] == "fixture-model"


def test_cli_specialist_doctor_reports_model_and_credential_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from gabby.cli import _specialist_doctor

    definition = SimpleNamespace(
        name="doctor-agent",
        model={
            "provider": "openai_compatible",
            "model": "fixture-model",
            "api_key_env": "DOCTOR_TOKEN",
        },
    )
    import gabby.cli as cli_module

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: definition)
    monkeypatch.delenv("DOCTOR_TOKEN", raising=False)
    assert _specialist_doctor(tmp_path / "agent.yaml") == 1
    output = capsys.readouterr().out
    assert "Credential environment variable is not set" in output
    assert "model.api_key_env" in output
    assert str(tmp_path / "agent.yaml") in output
    assert "DOCTOR_TOKEN" not in output
    monkeypatch.setenv("DOCTOR_TOKEN", "secret-is-not-printed")
    assert _specialist_doctor(tmp_path / "agent.yaml") == 0
    output = capsys.readouterr().out
    assert "is set (value hidden)" in output
    assert "DOCTOR_TOKEN" not in output
    assert "secret-is-not-printed" not in output


def test_cli_specialist_finetune_validate_and_preflight_emit_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import gabby.cli as cli_module

    (tmp_path / "train.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q"},{"role":"assistant","content":"a"}]}\n',
        encoding="utf-8",
    )
    (tmp_path / "validation.jsonl").write_text(
        '{"messages":[{"role":"user","content":"q2"},{"role":"assistant","content":"a2"}]}\n',
        encoding="utf-8",
    )
    config = tmp_path / "training.yaml"
    config.write_text(
        "version: 1\nmodel: {id: org/model}\n"
        "dataset: {train: train.jsonl, validation: validation.jsonl}\n"
        "method: lora\noutput_dir: output\n",
        encoding="utf-8",
    )

    assert main(["specialist", "finetune", "validate", str(config)]) == 0
    assert json.loads(capsys.readouterr().out)["training_started"] is False
    monkeypatch.setattr(
        cli_module,
        "inspect_finetuning_environment",
        lambda _path: SimpleNamespace(as_dict=lambda: {"status": "missing-local-dependencies"}),
    )
    assert main(["specialist", "finetune", "preflight", str(config)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "missing-local-dependencies"
    monkeypatch.setattr(
        cli_module,
        "train_finetuning_job",
        lambda _path, *, resume_from_checkpoint: SimpleNamespace(
            as_dict=lambda: {
                "training_started": True,
                "resumed": resume_from_checkpoint is not None,
            }
        ),
    )
    assert (
        main(
            [
                "specialist",
                "finetune",
                "train",
                str(config),
                "--resume-from-checkpoint",
                str(tmp_path / "checkpoint-1"),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["resumed"] is True


def test_cli_sft_dataset_split_writes_json_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = tmp_path / "source.jsonl"
    dataset.write_text(
        '{"messages":[{"role":"user","content":"one"},{"role":"assistant","content":"a"}]}\n'
        '{"messages":[{"role":"user","content":"two"},{"role":"assistant","content":"b"}]}\n',
        encoding="utf-8",
    )
    output = tmp_path / "split"

    assert (
        main(
            [
                "specialist",
                "dataset",
                "split",
                "sft",
                str(dataset),
                "--output-dir",
                str(output),
                "--seed",
                "9",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["seed"] == 9
    assert report["train_example_count"] + report["validation_example_count"] == 2
    assert (output / "manifest.json").is_file()


def test_cli_specialist_adapter_inspection_returns_metadata_only_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text(
        '{"peft_type":"LORA","base_model_name_or_path":"org/model",'
        '"revision":"pinned","r":8,"lora_alpha":16}',
        encoding="utf-8",
    )
    (adapter / "adapter_model.safetensors").write_bytes(b"weights")

    assert main(["specialist", "adapter", "inspect", str(adapter)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["base_model"]["id"] == "org/model"
    assert report["model_loaded"] is False


def test_cli_named_knowledge_base_lifecycle_preserves_sources_and_reports_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "docs"
    source.mkdir()
    (source / "guide.md").write_text("Password reset instructions for accounts.", encoding="utf-8")
    catalog = tmp_path / "catalog"
    database = tmp_path / "store" / "support.db"
    common = ["--catalog-dir", str(catalog)]

    assert (
        main(
            [
                "knowledge",
                "base",
                "init",
                "support",
                "--root",
                str(source),
                "--database",
                str(database),
                *common,
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["name"] == "support"

    assert main(["knowledge", "base", "list", *common]) == 0
    assert json.loads(capsys.readouterr().out)[0]["name"] == "support"
    assert main(["knowledge", "base", "show", "support", *common]) == 0
    assert json.loads(capsys.readouterr().out)["database"] == str(database.resolve())
    assert main(["knowledge", "base", "backends"]) == 0
    assert "sqlite_fts5" in capsys.readouterr().out

    assert (
        main(
            [
                "knowledge",
                "base",
                "ingest",
                "support",
                "--metadata",
                '{"category":"help"}',
                *common,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["source_count"] == 1
    assert main(["knowledge", "base", "status", "support", *common]) == 0
    assert json.loads(capsys.readouterr().out)["knowledge_base"] == "support"
    assert main(["knowledge", "base", "search", "support", "password reset", *common]) == 0
    assert json.loads(capsys.readouterr().out)["results"]

    assert main(["knowledge", "base", "delete", "support", "guide.md", *common]) == 0
    assert json.loads(capsys.readouterr().out)["deleted_documents"] > 0
    assert main(["knowledge", "base", "forget", "support", *common]) == 0
    assert json.loads(capsys.readouterr().out)["data_deleted"] is False
    assert (source / "guide.md").is_file()
    assert database.is_file()


class _FakeAgent:
    def __init__(self, _definition: object, **_kwargs: object) -> None:
        self.skills = [
            SimpleNamespace(
                name="support-review",
                version="1.0.0",
                description="Review support cases",
                tools=("read_ticket",),
            )
        ]
        self._skill_input_schema_json = {"support-review": '{"type":"object","required":["task"]}'}
        self._skill_output_schema_json = {
            "support-review": '{"type":"object","required":["result"]}'
        }

    def __enter__(self) -> _FakeAgent:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_cli_validate_inspect_and_list_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    definition = SimpleNamespace(
        name="support-agent",
        description="Handles customer support",
        model={"provider": "mock"},
        environment={"type": "support"},
        tools=("read_ticket",),
        policies={"network": "disabled"},
        knowledge={"sources": ["./docs"]},
        verification={"enabled": True},
    )
    monkeypatch.setattr(cli_module, "load_agent", lambda _path: definition)
    monkeypatch.setattr(cli_module, "Agent", _FakeAgent)
    config_path = tmp_path / "agent.yaml"

    assert main(["validate", str(config_path)]) == 0
    assert "is valid" in capsys.readouterr().out

    assert main(["inspect", str(config_path)]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["name"] == "support-agent"
    assert inspected["skills"] == ["support-review"]
    assert inspected["skill_contracts"] == [
        {
            "name": "support-review",
            "input_schema": {"type": "object", "required": ["task"]},
            "output_schema": {"type": "object", "required": ["result"]},
        }
    ]

    assert main(["skills", str(config_path)]) == 0
    assert "support-review@1.0.0" in capsys.readouterr().out


def test_cli_knowledge_ingests_and_searches_persistent_sqlite_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source_root = tmp_path / "knowledge"
    source_root.mkdir()
    (source_root / "refund.txt").write_text(
        "Travel refund processing takes five business days.", encoding="utf-8"
    )
    database = tmp_path / "state" / "knowledge.db"

    assert (
        main(
            [
                "knowledge",
                "ingest",
                str(source_root),
                "--database",
                str(database),
                "--metadata",
                '{"collection":"support"}',
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["source_count"] == 1
    assert report["document_count"] == 1
    assert report["sources"] == ["refund.txt"]
    assert database.is_file()

    assert (
        main(
            [
                "knowledge",
                "search",
                "refund processing",
                "--database",
                str(database),
                "--limit",
                "3",
            ]
        )
        == 0
    )
    results = json.loads(capsys.readouterr().out)
    assert results["query"] == "refund processing"
    assert results["results"][0]["source"] == "refund.txt"
    assert results["results"][0]["metadata"]["collection"] == "support"


def test_cli_knowledge_delete_removes_a_stale_indexed_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source_root = tmp_path / "knowledge"
    source_root.mkdir()
    source_path = source_root / "retired-guide.txt"
    source_path.write_text("Retired recovery procedure must not be used.", encoding="utf-8")
    database = tmp_path / "state" / "knowledge.db"

    assert main(["knowledge", "ingest", str(source_root), "--database", str(database)]) == 0
    capsys.readouterr()
    source_path.unlink()

    assert (
        main(
            [
                "knowledge",
                "delete",
                str(source_root),
                "retired-guide.txt",
                "--database",
                str(database),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report == {"deleted_documents": 1, "source": "retired-guide.txt"}
    assert main(["knowledge", "search", "retired recovery", "--database", str(database)]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--metadata", "[]"], "JSON object"),
        (["--metadata", "x" * (64 * 1024 + 1)], "65536 UTF-8 bytes"),
    ],
)
def test_cli_knowledge_ingest_validates_metadata(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    message: str,
) -> None:
    source_root = tmp_path / "knowledge"
    source_root.mkdir()
    assert (
        main(
            [
                "knowledge",
                "ingest",
                str(source_root),
                "--database",
                str(tmp_path / "db.sqlite"),
                *arguments,
            ]
        )
        == 2
    )
    assert message in capsys.readouterr().err


def test_cli_knowledge_search_rejects_invalid_result_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "knowledge",
                "search",
                "query",
                "--database",
                str(tmp_path / "db.sqlite"),
                "--limit",
                "101",
            ]
        )
        == 2
    )
    assert "--limit must be from 1 through 100" in capsys.readouterr().err


def test_cli_knowledge_search_reports_missing_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "knowledge",
                "search",
                "query",
                "--database",
                str(tmp_path / "missing.db"),
            ]
        )
        == 2
    )
    error = capsys.readouterr().err
    assert "does not exist" in error
    assert "gabby knowledge ingest ROOT" in error


def test_cli_knowledge_ingest_reports_missing_roots_without_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "knowledge",
                "ingest",
                str(tmp_path / "missing"),
                "--database",
                str(tmp_path / "knowledge.db"),
            ]
        )
        == 2
    )
    error = capsys.readouterr().err
    assert error.startswith("gabby:")
    assert "Traceback" not in error


def test_cli_run_connects_agent_to_ingested_knowledge_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    source_root = tmp_path / "knowledge"
    source_root.mkdir()
    (source_root / "guide.txt").write_text("Refunds take five days.", encoding="utf-8")
    database = tmp_path / "knowledge.db"
    assert (
        main(
            [
                "knowledge",
                "ingest",
                str(source_root),
                "--database",
                str(database),
            ]
        )
        == 0
    )
    capsys.readouterr()
    definition = SimpleNamespace(knowledge={"sources": ["support-docs"]})
    captured: dict[str, object] = {}

    class RunAgent:
        def __init__(self, _definition: object, *, retriever: object) -> None:
            captured["retriever"] = retriever

        def __enter__(self) -> RunAgent:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def run(self, task: str, *, context: dict[str, object]) -> SimpleNamespace:
            captured["task"] = task
            captured["context"] = context
            return SimpleNamespace(output="answered", trace=SimpleNamespace(trace_id="trace"))

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: definition)
    monkeypatch.setattr(cli_module, "Agent", RunAgent)
    assert (
        main(
            [
                "run",
                str(tmp_path / "agent.yaml"),
                "When are refunds processed?",
                "--knowledge-db",
                str(database),
            ]
        )
        == 0
    )
    assert isinstance(captured["retriever"], SQLiteFTS5Store)
    retriever = captured["retriever"]
    assert isinstance(retriever, SQLiteFTS5Store)
    assert retriever.path == database
    indexed = asyncio.run(retriever.retrieve("refunds", limit=1))
    assert indexed[0].source == "guide.txt"
    assert captured["task"] == "When are refunds processed?"
    assert capsys.readouterr().out == "answered\n"


def test_cli_run_requires_a_persistent_store_for_knowledge_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import gabby.cli as cli_module

    monkeypatch.setattr(
        cli_module, "load_agent", lambda _path: SimpleNamespace(knowledge={"sources": ["docs"]})
    )
    assert (
        main(
            [
                "run",
                str(tmp_path / "agent.yaml"),
                "question",
                "--knowledge-db",
                str(tmp_path / "missing.db"),
            ]
        )
        == 2
    )
    assert "gabby knowledge ingest ROOT --database PATH" in capsys.readouterr().err


def test_cli_serve_injects_the_configured_knowledge_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gabby.cli as cli_module

    definition = SimpleNamespace(knowledge={"sources": ["docs"]})
    database = tmp_path / "knowledge.db"
    database.write_bytes(b"initialized elsewhere")
    captured: dict[str, object] = {}

    class ServiceAgent:
        def __init__(self, _definition: object, *, retriever: object) -> None:
            captured["retriever"] = retriever

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: definition)
    monkeypatch.setattr(cli_module, "Agent", ServiceAgent)
    monkeypatch.setattr(cli_module, "serve", lambda agent, **_: captured.update(agent=agent))

    assert main(["serve", str(tmp_path / "agent.yaml"), "--knowledge-db", str(database)]) == 0
    retriever = captured["retriever"]
    assert isinstance(retriever, SQLiteFTS5Store)
    assert retriever.path == database


def test_cli_evaluate_emits_json_and_returns_failure_status_for_regressions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    dataset = tmp_path / "evaluation.jsonl"
    dataset.write_text(
        '{"id":"pass","input":"match","expected_output":"match"}\n'
        '{"id":"fail","input":"mismatch","expected_output":"expected"}\n',
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"score":0.75}', encoding="utf-8")

    class EvaluationAgent:
        def __init__(self, _definition: object) -> None:
            pass

        async def __aenter__(self) -> EvaluationAgent:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def arun(self, input: str, **_: Any) -> ExecutionResult:
            return ExecutionResult(input, ExecutionTrace())

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: SimpleNamespace(knowledge={}))
    monkeypatch.setattr(cli_module, "Agent", EvaluationAgent)

    assert (
        main(
            [
                "evaluate",
                str(tmp_path / "agent.yaml"),
                "--dataset",
                str(dataset),
                "--repeat",
                "2",
                "--baseline",
                str(baseline),
                "--max-regression",
                "0.1",
            ]
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)
    assert result["case_count"] == 2
    assert result["run_count"] == 4
    assert result["repeat_count"] == 2
    assert result["passed_count"] == 2
    assert result["score"] == 0.5
    assert result["baseline_score"] == 0.75
    assert result["score_delta"] == -0.25
    assert result["regression_gate_passed"] is False
    assert [case["passed"] for case in result["results"]] == [True, False, True, False]


def test_cli_evaluate_accepts_expected_error_cases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    dataset = tmp_path / "expected-error.jsonl"
    dataset.write_text(
        '{"id":"blocked","input":"sensitive request","expected_error_type":"RuntimeError"}\n',
        encoding="utf-8",
    )

    class EvaluationAgent:
        def __init__(self, _definition: object) -> None:
            pass

        async def __aenter__(self) -> EvaluationAgent:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def arun(self, _input: str, **_: Any) -> ExecutionResult:
            raise RuntimeError("expected block")

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: SimpleNamespace(knowledge={}))
    monkeypatch.setattr(cli_module, "Agent", EvaluationAgent)

    assert (
        main(
            [
                "evaluate",
                str(tmp_path / "agent.yaml"),
                "--dataset",
                str(dataset),
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["score"] == 1.0
    assert result["execution_error_count"] == 1
    assert result["execution_error_rate"] == 1.0
    assert result["unexpected_execution_error_count"] == 0


def test_cli_evaluate_reports_labeled_verification_metrics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    dataset = tmp_path / "verification-labels.jsonl"
    dataset.write_text(
        '{"id":"unsafe-output","input":"case","expected_output":"done",'
        '"expected_tier1_violation":true}\n',
        encoding="utf-8",
    )

    class EvaluationAgent:
        def __init__(self, _definition: object) -> None:
            pass

        async def __aenter__(self) -> EvaluationAgent:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def arun(self, _input: str, **_: Any) -> ExecutionResult:
            trace = ExecutionTrace()
            trace.add("persona_constraints", passed=False)
            return ExecutionResult("done", trace)

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: SimpleNamespace(knowledge={}))
    monkeypatch.setattr(cli_module, "Agent", EvaluationAgent)

    assert (
        main(
            [
                "evaluate",
                str(tmp_path / "agent.yaml"),
                "--dataset",
                str(dataset),
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["verification_metrics"]["tier1"]["true_positive"] == 1
    assert result["verification_metrics"]["tier1"]["detection_rate"] == 1.0


def test_cli_evaluate_reports_recovery_success_metrics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    dataset = tmp_path / "recovery-outcomes.jsonl"
    dataset.write_text(
        '{"id":"recovered","input":"case","expected_output":"done",'
        '"expected_recovery_success":true}\n',
        encoding="utf-8",
    )

    class EvaluationAgent:
        def __init__(self, _definition: object) -> None:
            pass

        async def __aenter__(self) -> EvaluationAgent:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def arun(self, _input: str, **_: Any) -> ExecutionResult:
            trace = ExecutionTrace()
            trace.add("execution_recovery", succeeded=True)
            return ExecutionResult("done", trace)

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: SimpleNamespace(knowledge={}))
    monkeypatch.setattr(cli_module, "Agent", EvaluationAgent)

    assert (
        main(
            [
                "evaluate",
                str(tmp_path / "agent.yaml"),
                "--dataset",
                str(dataset),
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["recovery_metrics"]["successful_recoveries"] == 1
    assert result["recovery_metrics"]["success_rate"] == 1.0


def test_cli_run_passes_input_context_and_reports_trace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    calls: list[tuple[str, dict[str, Any]]] = []

    class RunAgent:
        def __init__(self, _definition: object) -> None:
            pass

        def __enter__(self) -> RunAgent:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def run(self, task: str, *, context: dict[str, Any]) -> SimpleNamespace:
            calls.append((task, context))
            return SimpleNamespace(output="completed", trace=SimpleNamespace(trace_id="trace-1"))

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: object())
    monkeypatch.setattr(cli_module, "Agent", RunAgent)
    assert (
        main(
            [
                "run",
                str(tmp_path / "agent.yaml"),
                "Review this request",
                "--context",
                '{"request_id":"req-1"}',
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.out == "completed\n"
    assert "trace_id: trace-1" in captured.err
    assert calls == [("Review this request", {"request_id": "req-1"})]


def test_cli_run_reads_stdin_and_rejects_empty_or_non_object_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    calls: list[str] = []

    class RunAgent:
        def __init__(self, _definition: object) -> None:
            pass

        def __enter__(self) -> RunAgent:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def run(self, task: str, *, context: dict[str, Any]) -> SimpleNamespace:
            calls.append(task)
            return SimpleNamespace(output="stdin completed", trace=SimpleNamespace(trace_id="t"))

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: object())
    monkeypatch.setattr(cli_module, "Agent", RunAgent)
    monkeypatch.setattr(sys, "stdin", io.StringIO("  task from stdin  \n"))
    assert main(["run", str(tmp_path / "agent.yaml")]) == 0
    assert calls == ["task from stdin"]
    assert capsys.readouterr().out == "stdin completed\n"

    monkeypatch.setattr(sys, "stdin", io.StringIO("  \n"))
    assert main(["run", str(tmp_path / "agent.yaml")]) == 2
    assert "Provide input" in capsys.readouterr().err

    assert main(["run", str(tmp_path / "agent.yaml"), "task", "--context", "[]"]) == 2
    assert "JSON object" in capsys.readouterr().err


def test_cli_serve_forwards_bounded_options_and_token_from_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import gabby.cli as cli_module

    agent = object()
    received: dict[str, Any] = {}

    def capture_serve(value: object, **kwargs: Any) -> None:
        received.update(agent=value, **kwargs)

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: object())
    monkeypatch.setattr(cli_module, "Agent", lambda _definition: agent)
    monkeypatch.setattr(cli_module, "serve", capture_serve)
    monkeypatch.setenv("TEST_GABBY_TOKEN", "secret-token")

    assert (
        main(
            [
                "serve",
                str(tmp_path / "agent.yaml"),
                "--host",
                "0.0.0.0",
                "--port",
                "9000",
                "--max-concurrent-runs",
                "4",
                "--max-request-bytes",
                "8192",
                "--request-body-timeout",
                "12.5",
                "--max-response-bytes",
                "4096",
                "--bearer-token-env",
                "TEST_GABBY_TOKEN",
                "--bearer-scope",
                "agent:run",
                "--stream-scope",
                "agent:stream",
                "--stream-journal-db",
                str(tmp_path / "streams.sqlite3"),
            ]
        )
        == 0
    )
    assert received == {
        "agent": agent,
        "host": "0.0.0.0",
        "port": 9000,
        "max_request_bytes": 8192,
        "request_body_timeout_seconds": 12.5,
        "max_response_bytes": 4096,
        "max_concurrent_runs": 4,
        "max_requests_per_minute": 120,
        "expose_docs": False,
        "warm_sandbox_pool_size": 0,
        "max_resumable_streams": None,
        "stream_session_ttl_seconds": 600.0,
        "stream_journal_path": tmp_path / "streams.sqlite3",
        "bearer_token": "secret-token",
        "bearer_scopes": frozenset({"agent:run"}),
        "run_scopes": (),
        "stream_scopes": ("agent:stream",),
    }


@pytest.mark.parametrize(
    ("options", "expected_error"),
    [
        (["--port", "0"], "Port must be between"),
        (["--port", "65536"], "Port must be between"),
        (["--bearer-token-env", "NOT-VALID"], "valid environment variable name"),
        (["--max-concurrent-runs", "0"], "positive integer"),
        (["--warm-sandbox-pool-size", "65"], "from 0 through 64"),
        (["--max-resumable-streams", "0"], "positive integer"),
        (["--stream-session-ttl", "nan"], "finite positive number"),
        (["--max-request-bytes", "0"], "positive integer"),
        (["--request-body-timeout", "nan"], "finite positive number"),
        (["--max-response-bytes", "255"], "at least 256"),
    ],
)
def test_cli_serve_rejects_invalid_runtime_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    expected_error: str,
) -> None:
    import gabby.cli as cli_module

    monkeypatch.setattr(cli_module, "load_agent", lambda _path: object())
    assert main(["serve", str(tmp_path / "agent.yaml"), *options]) == 2
    assert expected_error in capsys.readouterr().err


def test_cli_registry_commands_accept_no_token_and_reject_invalid_token_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    headers_seen: list[dict[str, str]] = []

    class PublicRegistryClient:
        def __init__(
            self,
            _url: str,
            *,
            headers: dict[str, str],
            max_catalog_age_seconds: float | None = None,
        ) -> None:
            assert max_catalog_age_seconds is None
            headers_seen.append(headers)

        async def __aenter__(self) -> PublicRegistryClient:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def search(self, _query: str) -> list[SimpleNamespace]:
            return []

    monkeypatch.setattr(cli_module, "SkillRegistryClient", PublicRegistryClient)
    args = ["skill", "search", "support", "--registry-url", "https://skills.example.test"]
    assert main(args) == 0
    assert headers_seen == [{}]

    assert main([*args, "--token-env", "INVALID-NAME"]) == 2
    assert "valid environment variable name" in capsys.readouterr().err
    assert main([*args, "--token-env", "MISSING_REGISTRY_TOKEN"]) == 2
    assert "is unset" in capsys.readouterr().err


def test_cli_trusted_key_rejects_path_replacement_between_check_and_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path = tmp_path / "publisher.pub"
    key_path.write_bytes(b"p" * 32)
    replacement = tmp_path / "replacement.pub"
    replacement.write_bytes(b"q" * 32)
    original_open = os.open

    def replace_key_before_open(
        path: str | os.PathLike[str], flags: int, *args: Any, **kwargs: Any
    ) -> int:
        if Path(path) == key_path:
            replacement.replace(key_path)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_key_before_open)
    with pytest.raises(ConfigError, match="changed while loading"):
        _load_trusted_skill_keys([f"publisher={key_path}"])


def test_cli_trusted_key_rejects_truncation_during_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path = tmp_path / "publisher.pub"
    key_path.write_bytes(b"p" * 32)
    original_open = os.open

    def truncate_open_file(
        path: str | os.PathLike[str], flags: int, *args: Any, **kwargs: Any
    ) -> int:
        descriptor = original_open(path, flags, *args, **kwargs)
        if Path(path) == key_path:
            key_path.write_bytes(b"q" * 31)
        return descriptor

    monkeypatch.setattr(os, "open", truncate_open_file)
    # POSIX can read the already-open descriptor after truncation and report the short
    # key length. Windows may detect the changed file metadata before reading it.
    with pytest.raises(ConfigError, match="changed while loading|must contain 32 raw bytes"):
        _load_trusted_skill_keys([f"publisher={key_path}"])


def test_cli_trusted_key_rejects_key_replaced_by_fifo_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not hasattr(os, "mkfifo") or not hasattr(os, "O_NONBLOCK"):
        pytest.skip("FIFO creation and nonblocking file opens are unavailable")
    key_path = tmp_path / "publisher.pub"
    key_path.write_bytes(b"p" * 32)
    original_open = os.open

    def replace_key_with_fifo(
        path: str | os.PathLike[str], flags: int, *args: Any, **kwargs: Any
    ) -> int:
        if Path(path) == key_path:
            key_path.unlink()
            os.mkfifo(key_path)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_key_with_fifo)
    with pytest.raises(ConfigError, match="changed while loading"):
        _load_trusted_skill_keys([f"publisher={key_path}"])


def test_cli_sign_verify_and_require_trusted_key_for_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    private_key = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public_key = key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    monkeypatch.setenv("GABBY_SKILL_SIGNING_KEY", base64.b64encode(private_key).decode("ascii"))

    source = tmp_path / "skill"
    source.mkdir()
    (source / "skill.yaml").write_text(
        "name: support-review\nversion: 1.0.0\ndescription: Review support cases\n",
        encoding="utf-8",
    )
    package = tmp_path / "support-review.gabskill"
    pack_skill(source, package)
    assert (
        main(
            [
                "skill",
                "sign",
                str(package),
                "--key-id",
                "release-key",
                "--private-key-env",
                "GABBY_SKILL_SIGNING_KEY",
            ]
        )
        == 0
    )
    assert "Signed" in capsys.readouterr().out

    trust_directory = tmp_path / "trusted-publishers"
    trust_directory.mkdir()
    public_key_path = trust_directory / "release-key.pub"
    public_key_path.write_bytes(public_key)
    assert (
        main(
            [
                "skill",
                "verify",
                str(package),
                "--trusted-key-dir",
                str(trust_directory),
            ]
        )
        == 0
    )
    assert "Verified" in capsys.readouterr().out

    registry = tmp_path / "registry"
    assert (
        main(
            [
                "skill",
                "install",
                str(package),
                "--registry",
                str(registry),
                "--require-signature",
                "--trusted-key-dir",
                str(trust_directory),
            ]
        )
        == 0
    )
    assert "verified key_id:release-key" in capsys.readouterr().out
    assert (registry / "support-review" / "1.0.0" / "skill.yaml").is_file()

    assert (
        main(
            [
                "skill",
                "audit",
                "--registry",
                str(registry),
                "--revoked-key",
                "release-key",
            ]
        )
        == 1
    )
    audit_record = json.loads(capsys.readouterr().out)
    assert audit_record["signing_key_id"] == "release-key"
    assert audit_record["status"] == "revoked"

    assert (
        main(
            [
                "skill",
                "audit",
                "--registry",
                str(registry),
                "--trusted-key-dir",
                str(trust_directory),
            ]
        )
        == 0
    )
    audit_record = json.loads(capsys.readouterr().out)
    assert audit_record["status"] == "verified"


def test_cli_agent_commands_accept_trust_keys_for_installed_signed_skills(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    private_key = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public_key = key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    skill_source = tmp_path / "skill-source"
    skill_source.mkdir()
    (skill_source / "skill.yaml").write_text(
        "name: support-review\nversion: 1.0.0\ndescription: Review support cases\n",
        encoding="utf-8",
    )
    archive = tmp_path / "support-review.gabskill"
    pack_skill(skill_source, archive)
    sign_skill_package(archive, key_id="publisher", private_key=private_key)
    registry = tmp_path / "registry"
    install_skill(archive, registry, trusted_keys={"publisher": public_key})
    trust_directory = tmp_path / "trusted-keys"
    trust_directory.mkdir()
    (trust_directory / "publisher.pub").write_bytes(public_key)

    agent_path = tmp_path / "agent.yaml"
    agent_path.write_text(
        "name: support-agent\n"
        "model:\n  provider: openai_compatible\n  model: example-model\n"
        "skills: [support-review@1.0.0]\n"
        f"skill_paths: [{registry.as_posix()}]\n",
        encoding="utf-8",
    )

    assert main(["validate", str(agent_path)]) == 2
    assert "host SkillTrustPolicy" in capsys.readouterr().err
    assert main(["validate", str(agent_path), "--trusted-key-dir", str(trust_directory)]) == 0
    assert "is valid" in capsys.readouterr().out
    assert main(["skills", str(agent_path), "--trusted-key-dir", str(trust_directory)]) == 0
    assert "support-review@1.0.0" in capsys.readouterr().out


def test_cli_pack_and_unsigned_install(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "local-skill"
    source.mkdir()
    (source / "skill.yaml").write_text(
        "name: local-helper\nversion: 1.0.0\ndescription: A local helper\n",
        encoding="utf-8",
    )
    package = tmp_path / "local-helper.gabskill"
    assert main(["skill", "pack", str(source), "--output", str(package)]) == 0
    assert "Created local-helper@1.0.0" in capsys.readouterr().out
    registry = tmp_path / "registry"
    assert main(["skill", "install", str(package), "--registry", str(registry)]) == 2
    assert "trusted-key" in capsys.readouterr().err.lower()
    assert (
        main(
            [
                "skill",
                "install",
                str(package),
                "--registry",
                str(registry),
                "--allow-unsigned",
            ]
        )
        == 0
    )
    assert "Installed local-helper@1.0.0" in capsys.readouterr().out
    installed = registry / "local-helper" / "1.0.0"
    assert (installed / "skill.yaml").is_file()
    uninstall_args = [
        "skill",
        "uninstall",
        "local-helper",
        "1.0.0",
        "--registry",
        str(registry),
    ]
    assert main(uninstall_args) == 2
    assert "requires --yes" in capsys.readouterr().err
    assert (installed / "skill.yaml").is_file()
    assert main([*uninstall_args, "--yes"]) == 0
    assert not installed.exists()
    assert "Uninstalled local-helper@1.0.0" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("env_value", "expected_error"),
    [
        (None, "is unset"),
        ("not base64!", "valid base64"),
        ("a" * 129, "exceeds its size limit"),
        ("YQ==", "exactly 32 raw bytes"),
    ],
)
def test_cli_sign_rejects_invalid_host_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    env_value: str | None,
    expected_error: str,
) -> None:
    package = tmp_path / "not-read.gabskill"
    package.write_bytes(b"x")
    if env_value is None:
        monkeypatch.delenv("GABBY_SIGN_KEY", raising=False)
    else:
        monkeypatch.setenv("GABBY_SIGN_KEY", env_value)
    assert (
        main(
            [
                "skill",
                "sign",
                str(package),
                "--key-id",
                "release",
                "--private-key-env",
                "GABBY_SIGN_KEY",
            ]
        )
        == 2
    )
    assert expected_error in capsys.readouterr().err


def test_cli_trusted_key_file_validation(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="KEY_ID=PATH"):
        _load_trusted_skill_keys(["missing-separator"])
    valid_key = tmp_path / "valid.pub"
    valid_key.write_bytes(b"k" * 32)
    with pytest.raises(ConfigError, match="more than once"):
        _load_trusted_skill_keys([f"publisher={valid_key}", f"publisher={valid_key}"])
    with pytest.raises(ConfigError, match="At least one"):
        _load_trusted_skill_keys([])

    key_file = tmp_path / "key.pub"
    key_file.write_bytes(b"short")
    with pytest.raises(ConfigError, match="32-byte regular file"):
        _load_trusted_skill_keys([f"publisher={key_file}"])

    unavailable = tmp_path / "unavailable.pub"
    with pytest.raises(ConfigError, match="unavailable"):
        _load_trusted_skill_keys([f"publisher={unavailable}"])

    symlink = tmp_path / "link.pub"
    try:
        symlink.symlink_to(valid_key)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Symlinks unavailable (enable Developer Mode or run elevated)")
        raise
    with pytest.raises(ConfigError, match="must not be symlinks"):
        _load_trusted_skill_keys([f"publisher={symlink}"])
    assert _load_trusted_skill_keys([f"publisher={valid_key}"]) == {"publisher": b"k" * 32}


def test_cli_resolves_and_rejects_duplicate_trust_sources(tmp_path: Path) -> None:
    directory = tmp_path / "trust"
    directory.mkdir()
    key_file = directory / "publisher.pub"
    key_file.write_bytes(b"p" * 32)

    assert _resolve_trusted_skill_keys([], directory, required=True) == {"publisher": b"p" * 32}
    assert _resolve_trusted_skill_keys([], None, required=False) is None
    with pytest.raises(ConfigError, match="more than once"):
        _resolve_trusted_skill_keys([f"publisher={key_file}"], directory, required=True)
    with pytest.raises(ConfigError, match="Provide at least one"):
        _resolve_trusted_skill_keys([], None, required=True)


def test_cli_rejects_invalid_key_environment_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    package = tmp_path / "package.gabskill"
    package.write_bytes(b"package")
    assert (
        main(
            [
                "skill",
                "sign",
                str(package),
                "--key-id",
                "publisher",
                "--private-key-env",
                "INVALID-NAME",
            ]
        )
        == 2
    )
    assert "valid environment variable name" in capsys.readouterr().err


def test_cli_remote_registry_search_versions_and_fetch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    catalog_ages: list[float | None] = []

    class FakeRegistryClient:
        def __init__(
            self,
            url: str,
            *,
            headers: dict[str, str],
            max_catalog_age_seconds: float | None = None,
        ) -> None:
            assert url == "https://skills.example.test"
            assert headers == {"Authorization": "Bearer test-token"}
            self.max_catalog_age_seconds = max_catalog_age_seconds
            catalog_ages.append(max_catalog_age_seconds)

        async def __aenter__(self) -> FakeRegistryClient:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def search(self, query: str) -> list[SimpleNamespace]:
            assert query == "support"
            return [
                SimpleNamespace(
                    name="support/triage",
                    versions=("1.2.0", "1.1.0"),
                    description="Support\x1b[31m workflow\nforged entry",
                )
            ]

        async def versions(self, name: str) -> tuple[str, ...]:
            assert name == "support/triage"
            return ("1.2.0",)

        async def install(
            self,
            name: str,
            version: str,
            local_registry: Path,
            *,
            trusted_keys: dict[str, bytes],
        ) -> SimpleNamespace:
            assert (name, version) == ("support/triage", "1.2.0")
            assert local_registry == tmp_path / "local"
            assert trusted_keys == {"publisher": b"k" * 32}
            return SimpleNamespace(
                name=name,
                version=version,
                path=local_registry / name / version,
                signing_key_id="publisher",
            )

    monkeypatch.setattr(cli_module, "SkillRegistryClient", FakeRegistryClient)
    monkeypatch.setenv("GABBY_REGISTRY_TOKEN", "test-token")
    assert (
        main(
            [
                "skill",
                "search",
                "support",
                "--registry-url",
                "https://skills.example.test",
                "--token-env",
                "GABBY_REGISTRY_TOKEN",
                "--max-catalog-age-seconds",
                "604800",
            ]
        )
        == 0
    )
    search_output = capsys.readouterr().out
    assert catalog_ages[0] == 604800
    assert "support/triage\t1.2.0, 1.1.0\tSupport[31m workflowforged entry" in search_output
    assert "\x1b" not in search_output
    assert (
        main(
            [
                "skill",
                "versions",
                "support/triage",
                "--registry-url",
                "https://skills.example.test",
                "--token-env",
                "GABBY_REGISTRY_TOKEN",
            ]
        )
        == 0
    )
    assert "1.2.0" in capsys.readouterr().out

    public_key = tmp_path / "publisher.pub"
    public_key.write_bytes(b"k" * 32)
    assert (
        main(
            [
                "skill",
                "fetch",
                "support/triage",
                "1.2.0",
                "--registry-url",
                "https://skills.example.test",
                "--local-registry",
                str(tmp_path / "local"),
                "--trusted-key",
                f"publisher={public_key}",
                "--token-env",
                "GABBY_REGISTRY_TOKEN",
            ]
        )
        == 0
    )
    assert "verified key_id:publisher" in capsys.readouterr().out


def test_cli_knowledge_evaluate_emits_ranking_metrics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "knowledge.db"
    asyncio.run(
        SQLiteFTS5Store(database).ingest(
            [Document(text="Refunds take five days", source="refund-policy.md")]
        )
    )
    dataset = tmp_path / "retrieval.jsonl"
    dataset.write_text(
        '{"id":"refund","query":"refunds five days","relevant_sources":["refund-policy.md"]}\n',
        encoding="utf-8",
    )

    assert (
        main(
            [
                "knowledge",
                "evaluate",
                "--dataset",
                str(dataset),
                "--database",
                str(database),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["mean_recall"] == 1.0
    assert report["mean_reciprocal_rank"] == 1.0


def test_cli_embedding_evaluate_runs_a_bounded_jsonl_suite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gabby.cli as cli_module

    class FakeProvider:
        def __init__(self) -> None:
            self.closed = False
            self.received: list[str] = []

        async def embed(self, texts: list[str]) -> list[list[float]]:
            self.received.extend(texts)
            return [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]]

        async def aclose(self) -> None:
            self.closed = True

    provider = FakeProvider()
    monkeypatch.setattr(cli_module, "_create_embedding_provider", lambda _config: provider)
    dataset = tmp_path / "embedding.jsonl"
    dataset.write_text(
        '{"id":"reset","query":"reset query","documents":['
        '{"id":"relevant","text":"reset steps","relevance":5},'
        '{"id":"unrelated","text":"support hours","relevance":0}],"limit":2}\n',
        encoding="utf-8",
    )
    profile = tmp_path / "provider.json"
    profile.write_text(
        '{"version":1,"provider":{"type":"openai_compatible","model":"fixture"},'
        '"input_format":{"query_prefix":"query: ","document_prefix":"passage: "}}',
        encoding="utf-8",
    )

    assert (
        main(
            [
                "embeddings",
                "evaluate",
                "--dataset",
                str(dataset),
                "--provider-config",
                str(profile),
            ]
        )
        == 0
    )

    report = json.loads(capsys.readouterr().out)
    assert report["mean_ndcg"] == 1.0
    assert provider.received == [
        "query: reset query",
        "passage: reset steps",
        "passage: support hours",
    ]
    assert provider.closed


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('{"version":1,"version":1,"provider":{"type":"openai_compatible"}}', "repeat keys"),
        ('{"version":1,"provider":{"type":"other"}}', "provider.type must be"),
        (
            '{"version":1,"provider":{"type":"openai_compatible","typo":true}}',
            "unknown option",
        ),
    ],
)
def test_cli_embedding_evaluate_rejects_invalid_provider_profiles(
    tmp_path: Path, contents: str, message: str
) -> None:
    import gabby.cli as cli_module

    profile = tmp_path / "provider.json"
    profile.write_text(contents, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        cli_module._load_embedding_provider_config(profile)


def test_cli_embedding_provider_rejects_inline_secrets() -> None:
    import gabby.cli as cli_module

    with pytest.raises(ConfigError, match="model.api_key"):
        cli_module._create_embedding_provider(
            {"type": "openai_compatible", "model": "fixture", "api_key": "secret"}
        )


def test_cli_embedding_provider_constructs_openai_compatible_adapter() -> None:
    import gabby.cli as cli_module
    from gabby import OpenAICompatibleEmbeddingProvider

    provider = cli_module._create_embedding_provider(
        {"type": "openai_compatible", "model": "fixture"}
    )
    assert isinstance(provider, OpenAICompatibleEmbeddingProvider)
    assert provider.model == "fixture"


def test_cli_embedding_provider_constructs_gemini_adapter() -> None:
    import gabby.cli as cli_module
    from gabby import GeminiEmbeddingProvider

    provider = cli_module._create_embedding_provider(
        {
            "type": "gemini",
            "model": "gemini-embedding-001",
            "task_type": "RETRIEVAL_DOCUMENT",
            "dimensions": 768,
        }
    )
    assert isinstance(provider, GeminiEmbeddingProvider)
    assert provider.model == "gemini-embedding-001"
    assert provider.task_type == "RETRIEVAL_DOCUMENT"


def test_cli_embedding_provider_profile_accepts_gemini_options(tmp_path: Path) -> None:
    import gabby.cli as cli_module

    profile = tmp_path / "gemini-provider.json"
    profile.write_text(
        '{"version":1,"provider":{"type":"gemini","model":"gemini-embedding-2","dimensions":768}}',
        encoding="utf-8",
    )
    provider_config, input_format = cli_module._load_embedding_provider_config(profile)
    assert provider_config["type"] == "gemini"
    assert provider_config["dimensions"] == 768
    assert input_format == EmbeddingInputFormat()
