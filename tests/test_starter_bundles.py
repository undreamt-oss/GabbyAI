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

import base64
import filecmp
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from gabby import Agent, Environment, ModelResponse, ToolError, ToolRegistry, sqlite_query_tool
from gabby.cli import main as cli_main
from gabby.config import ConfigError, load_agent, load_skill
from gabby.skill_packages import inspect_skill_package
from gabby.skill_trust import SkillTrustPolicy
from gabby.tools import PolicyEngine
from scripts import build_starter_bundles
from scripts.build_starter_bundles import STARTER_NAMES, build

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("bundle_name", STARTER_NAMES)
def test_starter_bundle_agent_and_skill_configs_load(bundle_name: str) -> None:
    bundle = ROOT / "bundles" / "starter-packs" / bundle_name

    agent = load_agent(bundle / "agent.yaml")
    skill = load_skill(bundle / "skills" / bundle_name / "skill.yaml")

    assert agent.skills == [f"{bundle_name}@1.0.0"]
    assert skill.name == bundle_name
    assert skill.version == "1.0.0"
    assert set(skill.tools).issubset(agent.tools)
    assert set(agent.policies["allowed_tools"]).issubset(agent.tools)


@pytest.mark.asyncio
@pytest.mark.parametrize("bundle_name", STARTER_NAMES)
async def test_starter_bundle_prerequisites_and_policy(bundle_name: str, tmp_path: Path) -> None:
    bundle = ROOT / "bundles" / "starter-packs" / bundle_name
    definition = load_agent(bundle / "agent.yaml")
    expected_permissions = {
        "customer-support-triage": set(),
        "read-only-sql-analyst": {"database:read"},
        "sandboxed-git-assistant": {"shell.execute"},
        "sandboxed-coding-agent": {"shell.execute"},
    }
    assert (
        set(definition.policies.get("allowed_permissions", ())) == expected_permissions[bundle_name]
    )
    if bundle_name == "read-only-sql-analyst":
        with pytest.raises(ConfigError, match="unregistered tool"):
            Agent.from_file(bundle / "agent.yaml")
        tools = ToolRegistry()
        tools.register(sqlite_query_tool(name="sql_read_only_query"))
        with pytest.raises(ConfigError, match="requires unavailable environment resources"):
            Agent.from_file(
                bundle / "agent.yaml", environment=Environment(type="data", tools=tools)
            )
        database = tmp_path / "approved.sqlite3"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE approved (value TEXT)")
        environment = Environment(
            type="data",
            resources={"sqlite_database": database},
            tools=tools,
            allowed_tools=["sql_read_only_query"],
        )
        agent = Agent.from_file(bundle / "agent.yaml", environment=environment)
        assert agent.tools.get("sql_read_only_query").execution == "host_trusted"
        assert definition.policies["require_sandbox"] is False
    else:
        agent = Agent.from_file(bundle / "agent.yaml")
    policy = PolicyEngine(definition.tools, definition.policies)
    for tool_name in definition.tools:
        tool = agent.tools.get(tool_name)
        await policy.authorize_tool(tool_name)
        await policy.authorize_permissions(tool_name, list(tool.permissions or ()))
        assert not definition.policies.get("require_sandbox", True) or tool.execution == "sandboxed"
    if bundle_name in {"sandboxed-git-assistant", "sandboxed-coding-agent"}:
        assert agent.definition.sandbox is not None
        assert agent.definition.sandbox.require_image_digest
        assert agent.definition.sandbox.workspace is not None
        expected_access = "read_only" if bundle_name == "sandboxed-git-assistant" else "read_write"
        assert agent.definition.sandbox.workspace.access == expected_access
    await agent.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bundle_name, tool_name, permission",
    [
        ("read-only-sql-analyst", "sql_read_only_query", "database:read"),
        ("sandboxed-git-assistant", "shell_run", "shell.execute"),
        ("sandboxed-coding-agent", "shell_run", "shell.execute"),
    ],
)
async def test_starter_tool_permissions_remain_deny_by_default(
    bundle_name: str, tool_name: str, permission: str
) -> None:
    definition = load_agent(ROOT / "bundles" / "starter-packs" / bundle_name / "agent.yaml")
    policy = PolicyEngine(definition.tools, {"allowed_tools": [tool_name]})
    with pytest.raises(ToolError, match="missing permissions"):
        await policy.authorize_permissions(tool_name, [permission])


def test_starter_bundle_build_requires_publisher_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GABBY_STARTER_SIGNING_KEY", raising=False)
    monkeypatch.delenv("GABBY_STARTER_SIGNING_KEY_ID", raising=False)

    with pytest.raises(ValueError, match="GABBY_STARTER_SIGNING_KEY_ID"):
        build(tmp_path / "starter-output")

    assert not (tmp_path / "starter-output").exists()


def test_starter_bundle_build_rejects_unsafe_key_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY_ID", "../../outside")
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY", base64.b64encode(b"0" * 32).decode())

    with pytest.raises(ValueError, match="key ID"):
        build(tmp_path / "starter-output")

    assert not (tmp_path / "starter-output").exists()


def test_starter_bundle_build_signs_and_verifies_all_packages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cryptography = pytest.importorskip("cryptography")
    del cryptography
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private_key = Ed25519PrivateKey.generate()
    raw_private_key = private_key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY_ID", "test-starter-key")
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY", base64.b64encode(raw_private_key).decode())
    output = tmp_path / "starter-output"

    build(output)

    public_key = (output / "trusted-publishers" / "test-starter-key.pub").read_bytes()
    for bundle_name in STARTER_NAMES:
        archive = output / f"{bundle_name}-1.0.0.gabskill"
        inspection = inspect_skill_package(archive, trusted_keys={"test-starter-key": public_key})
        assert inspection.signature_verified
        assert inspection.name == bundle_name
        assert (output / f"{bundle_name}.agent.yaml").is_file()
        assert (output / f"{bundle_name}.AUDIT.md").is_file()
        assert (
            cli_main(
                [
                    "skill",
                    "verify",
                    str(archive),
                    "--trusted-key-dir",
                    str(output / "trusted-publishers"),
                ]
            )
            == 0
        )
        assert (
            cli_main(
                [
                    "skill",
                    "install",
                    str(archive),
                    "--registry",
                    str(output / "skills"),
                    "--trusted-key-dir",
                    str(output / "trusted-publishers"),
                ]
            )
            == 0
        )
        agent_path = output / f"{bundle_name}.agent.yaml"
        options: dict[str, Any] = {}
        if bundle_name == "read-only-sql-analyst":
            database = tmp_path / "approved.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE approved (value TEXT)")
            tools = ToolRegistry()
            tools.register(sqlite_query_tool(name="sql_read_only_query"))
            options["environment"] = Environment(
                type="data",
                resources={"sqlite_database": database},
                tools=tools,
                allowed_tools=["sql_read_only_query"],
            )
        with pytest.raises(ConfigError, match="SkillTrustPolicy"):
            Agent.from_file(agent_path, **options)
        agent = Agent.from_file(
            agent_path,
            skill_trust_policy=SkillTrustPolicy.from_directory(output / "trusted-publishers"),
            **options,
        )
        assert [skill.name for skill in agent.skills] == [bundle_name]
        agent.close()
        if bundle_name != "read-only-sql-analyst":
            assert (
                cli_main(
                    [
                        "validate",
                        str(agent_path),
                        "--trusted-key-dir",
                        str(output / "trusted-publishers"),
                    ]
                )
                == 0
            )
    assert (
        cli_main(
            [
                "skill",
                "audit",
                "--registry",
                str(output / "skills"),
                "--trusted-key-dir",
                str(output / "trusted-publishers"),
            ]
        )
        == 0
    )
    assert (output / "workspace" / ".gitkeep").is_file()
    assert all("private" not in path.name for path in output.rglob("*"))


def test_starter_bundle_build_rejects_mismatched_skill_pin_before_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "starter-packs"
    shutil.copytree(ROOT / "bundles" / "starter-packs", source)
    agent_path = source / "customer-support-triage" / "agent.yaml"
    agent_path.write_text(agent_path.read_text().replace("@1.0.0", "@2.0.0"))
    monkeypatch.setattr(build_starter_bundles, "SOURCE", source)
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY_ID", "test-starter-key")
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY", base64.b64encode(b"0" * 32).decode())
    output = tmp_path / "starter-output"

    with pytest.raises(ValueError, match="pin its matching skill version"):
        build(output)
    assert not output.exists()


@pytest.mark.parametrize(
    ("bundle_name", "image_name"),
    [
        ("sandboxed-git-assistant", "replace-with-approved-git-image"),
        ("sandboxed-coding-agent", "replace-with-approved-coding-image"),
    ],
)
def test_starter_bundle_build_rejects_mutable_image_before_output(
    bundle_name: str, image_name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "starter-packs"
    shutil.copytree(ROOT / "bundles" / "starter-packs", source)
    agent_path = source / bundle_name / "agent.yaml"
    contents = agent_path.read_text()
    agent_path.write_text(
        contents.replace(
            f"{image_name}@sha256:" + "0" * 64,
            f"{image_name}:latest",
        )
    )
    monkeypatch.setattr(build_starter_bundles, "SOURCE", source)
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY_ID", "test-starter-key")
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY", base64.b64encode(b"0" * 32).decode())
    output = tmp_path / "starter-output"

    with pytest.raises(ConfigError, match="must end with @sha256"):
        build(output)
    assert not output.exists()


def test_starter_bundle_build_requires_writable_coding_workspace_before_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "starter-packs"
    shutil.copytree(ROOT / "bundles" / "starter-packs", source)
    agent_path = source / "sandboxed-coding-agent" / "agent.yaml"
    agent_path.write_text(agent_path.read_text().replace("access: read_write", "access: read_only"))
    monkeypatch.setattr(build_starter_bundles, "SOURCE", source)
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY_ID", "test-starter-key")
    monkeypatch.setenv("GABBY_STARTER_SIGNING_KEY", base64.b64encode(b"0" * 32).decode())
    output = tmp_path / "starter-output"

    with pytest.raises(ValueError, match="requires a digest-pinned read_write sandbox"):
        build(output)
    assert not output.exists()


class _StarterModel:
    name = "starter-test-model"

    def __init__(self, responses: list[ModelResponse]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> ModelResponse:
        self.calls.append(kwargs)
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_source_support_starter_executes_with_injected_model() -> None:
    model = _StarterModel([ModelResponse(content="Ask the support team to review the ticket.")])
    agent = Agent.from_file(
        ROOT / "bundles/starter-packs/customer-support-triage/agent.yaml", model=model
    )
    try:
        result = await agent.arun("My order is missing")
        assert result.output == "Ask the support team to review the ticket."
        assert len(model.calls) == 1
    finally:
        await agent.aclose()


@pytest.mark.asyncio
async def test_source_sql_starter_executes_with_approved_database(tmp_path: Path) -> None:
    database = tmp_path / "approved.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE approved (value TEXT)")
        connection.execute("INSERT INTO approved VALUES ('ready')")
    tools = ToolRegistry()
    tools.register(sqlite_query_tool(name="sql_read_only_query"))
    environment = Environment(
        type="data",
        resources={"sqlite_database": database},
        tools=tools,
        allowed_tools=["sql_read_only_query"],
    )
    model = _StarterModel(
        [
            ModelResponse(
                tool_calls=[
                    {
                        "id": "query-1",
                        "type": "function",
                        "function": {
                            "name": "sql_read_only_query",
                            "arguments": '{"sql":"SELECT value FROM approved"}',
                        },
                    }
                ]
            ),
            ModelResponse(content="The approved table contains ready."),
        ]
    )
    agent = Agent.from_file(
        ROOT / "bundles/starter-packs/read-only-sql-analyst/agent.yaml",
        model=model,
        environment=environment,
    )
    try:
        result = await agent.arun("What is in the approved table?")
        assert result.output == "The approved table contains ready."
        assert len(model.calls) == 2
    finally:
        await agent.aclose()


@pytest.mark.parametrize("language", ["typescript", "go", "rust"])
def test_generated_sdks_match_repository_templates(language: str) -> None:
    template_root = ROOT / "sdks" / "templates" / language
    generated_root = ROOT / "sdks" / language
    expected_files = sorted(
        path.relative_to(template_root)
        for path in template_root.rglob("*")
        if path.is_file()
        and not {"target", "node_modules", "dist"}.intersection(
            path.relative_to(template_root).parts
        )
        and path.name != "Cargo.lock"
    )
    fixture_path = Path("testdata/wire-contract.json")
    expected_files = sorted([*expected_files, fixture_path])
    generated_files = sorted(
        path.relative_to(generated_root)
        for path in generated_root.rglob("*")
        if path.is_file()
        and not {"target", "node_modules", "dist"}.intersection(
            path.relative_to(generated_root).parts
        )
        and path.name != "Cargo.lock"
    )
    assert generated_files == expected_files
    template_files_match = all(
        filecmp.cmp(template_root / path, generated_root / path, shallow=False)
        for path in expected_files
        if path != fixture_path
    )
    assert template_files_match
    assert filecmp.cmp(
        ROOT / "sdks" / "fixtures" / "wire-contract.json",
        generated_root / fixture_path,
        shallow=False,
    )


def test_generated_sdk_sources_implement_run_sse_and_resume_contracts() -> None:
    typescript = (ROOT / "sdks/typescript/src/index.ts").read_text(encoding="utf-8")
    go = (ROOT / "sdks/go/client.go").read_text(encoding="utf-8")
    rust = (ROOT / "sdks/rust/src/lib.rs").read_text(encoding="utf-8")
    for source in (typescript, go):
        assert "/v1/agents/" in source
        assert "run" in source and "stream" in source
        assert "Idempotency-Key" in source
        assert "Last-Event-ID" in source
    rust_without_whitespace = "".join(rust.split())
    assert '"v1").push("agents' in rust_without_whitespace
    assert "run" in rust and "stream" in rust
    assert "Idempotency-Key" in rust
    assert "Last-Event-ID" in rust
