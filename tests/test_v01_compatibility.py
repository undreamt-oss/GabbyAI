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

"""Critical contracts named in the v0.1.x beta stability policy."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any, get_args

import httpx
import pytest
from fastapi.routing import APIRoute

import gabby
from gabby.config import ConfigError, load_agent, load_skill
from gabby.models import ModelResponse

_BETA_EXPORTS = {
    "Agent",
    "AgentDefinition",
    "SkillDefinition",
    "RunRequest",
    "ExecutionResult",
    "AgentStreamEvent",
    "ModelProvider",
    "ModelResponse",
    "Tool",
    "ToolRegistry",
    "create_app",
    "GabbyClient",
    "RunResult",
    "StreamEvent",
    "GabbyAPIError",
}


class _Model:
    name = "contract-model"

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        temperature: float | None = None,
        timeout_seconds: float = 120,
    ) -> ModelResponse:
        return ModelResponse(content="ready")


def test_beta_supported_python_exports_match_the_policy() -> None:
    policy = (Path(__file__).resolve().parents[1] / "docs" / "API_STABILITY.md").read_text(
        encoding="utf-8"
    )
    assert set(gabby.__all__) >= _BETA_EXPORTS
    assert all(
        any(f"`{name}{suffix}" in policy for suffix in ("`", ".", "(")) for name in _BETA_EXPORTS
    )
    assert all(getattr(gabby, name) is not None for name in _BETA_EXPORTS)
    assert {
        "name",
        "model",
        "description",
        "skills",
        "skill_paths",
        "tools",
        "instructions",
        "policies",
    } <= set(gabby.AgentDefinition.__dataclass_fields__)
    assert {"name", "version", "description", "instructions", "tools", "dependencies"} <= set(
        gabby.SkillDefinition.__dataclass_fields__
    )


def test_beta_supported_yaml_fields_and_unknown_key_failure(tmp_path: Path) -> None:
    agent_path = tmp_path / "agent.yaml"
    agent_path.write_text(
        "name: helper\nmodel:\n  provider: openai_compatible\n  model: example\n"
        "description: Contract example\nskills: []\nskill_paths: []\ntools: []\n"
        "instructions: Answer clearly\npolicies:\n  max_steps: 1\n"
        "  max_tool_calls: 1\n  timeout_seconds: 5\n  require_sandbox: false\n"
        "  allowed_tools: []\n  allowed_permissions: []\n"
        "  max_model_request_bytes: 8192\n  max_model_response_bytes: 8192\n",
        encoding="utf-8",
    )
    agent = load_agent(agent_path)
    assert agent.name == "helper"
    assert agent.policies["max_steps"] == 1

    skill_path = tmp_path / "skill.yaml"
    skill_path.write_text(
        "name: summary\nversion: 1.0.0\ndescription: Summarize text\n"
        "instructions: Use supplied evidence\nexamples: One example\n"
        "tools: []\ndependencies: []\n",
        encoding="utf-8",
    )
    assert load_skill(skill_path).name == "summary"

    agent_path.write_text(
        agent_path.read_text(encoding="utf-8") + "unexpected: true\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="unknown"):
        load_agent(agent_path)


def test_beta_supported_skill_package_manifest(tmp_path: Path) -> None:
    source = tmp_path / "skill"
    source.mkdir()
    (source / "skill.yaml").write_text(
        "name: summary\nversion: 1.0.0\ninstructions: Use supplied evidence\n",
        encoding="utf-8",
    )
    archive = tmp_path / "summary.gabskill"
    gabby.pack_skill(source, archive)
    with zipfile.ZipFile(archive) as package:
        manifest = json.loads(package.read(".gabby-skill.json"))
    assert manifest["format"] == "gabby-skill-package"
    assert manifest["format_version"] == 1
    assert manifest["skill"] == {"name": "summary", "version": "1.0.0"}
    assert manifest["files"][0]["path"] == "skill.yaml"
    assert set(manifest["files"][0]) == {"path", "size", "sha256"}


def test_beta_supported_stream_event_types_remain_available() -> None:
    assert {"text_delta", "completed", "error"} <= set(get_args(gabby.StreamEventType))


@pytest.mark.asyncio
async def test_beta_supported_http_run_contract() -> None:
    agent = gabby.Agent(
        gabby.AgentDefinition(
            name="contract-agent",
            model={"provider": "example", "model": "example"},
            policies={"max_steps": 1, "timeout_seconds": 5, "require_sandbox": False},
        ),
        model=_Model(),
    )
    app = gabby.create_app(agent, allow_unauthenticated=True)
    routes = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods or set()
    }
    assert ("GET", "/health") in routes
    assert ("POST", "/v1/agents/{agent_name}/run") in routes
    assert ("POST", "/v1/agents/{agent_name}/stream") in routes

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/health")).json() == {"status": "ok"}
        response = await client.post(
            "/v1/agents/contract-agent/run",
            json={
                "input": "status",
                "context": {},
                "memory": {},
                "metadata": {},
                "include_trace": False,
            },
        )
        unknown = await client.post(
            "/v1/agents/contract-agent/run", json={"input": "status", "unknown": True}
        )
    assert response.status_code == 200
    assert set(response.json()) == {"output", "metadata", "trace_id", "trace"}
    assert response.json()["output"] == "ready"
    assert response.json()["trace"] is None
    assert unknown.status_code == 422
