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

"""Opt-in acceptance test for profile drafting, review, and runtime persona verification."""

from __future__ import annotations

import os
from typing import Any

import pytest

from gabby.agent import Agent
from gabby.config import AgentDefinition


@pytest.mark.integration
@pytest.mark.asyncio
async def test_live_persona_drafting_review_and_runtime_check() -> None:
    if os.environ.get("GABBY_RUN_PERSONA_INTEGRATION") != "1":
        pytest.skip("set GABBY_RUN_PERSONA_INTEGRATION=1 to call the configured model")

    provider = os.environ.get("GABBY_PERSONA_PROVIDER", "openai_compatible")
    model_id = os.environ.get("GABBY_PERSONA_MODEL")
    if not model_id:
        pytest.fail("set GABBY_PERSONA_MODEL to a model available to the configured provider")
    config: dict[str, Any] = {"provider": provider, "model": model_id}
    if base_url := os.environ.get("GABBY_PERSONA_BASE_URL"):
        config["base_url"] = base_url
    if api_key_env := os.environ.get("GABBY_PERSONA_API_KEY_ENV"):
        config["api_key_env"] = api_key_env
    else:
        default_key_env = {
            "openai": "OPENAI_API_KEY",
            "openai_compatible": "OPENAI_API_KEY",
            "huggingface": "HF_TOKEN",
            "anthropic": "ANTHROPIC_API_KEY",
            "gemini": "GEMINI_API_KEY",
        }.get(provider)
        if default_key_env and not os.environ.get(default_key_env):
            pytest.fail(f"set {default_key_env} before calling the configured model provider")

    template = AgentDefinition(
        name="persona-builder-live-test",
        model=config,
        instructions="Answer greetings politely. Do not claim external actions have occurred.",
        policies={"max_steps": 1, "timeout_seconds": 90},
    )
    async with Agent(template) as builder_agent:
        draft = await builder_agent.create_persona_draft(
            "Create a concise, friendly greeting assistant that answers greetings and "
            "does not claim external actions. This is text-only: do not request tools or skills.",
            organization_guidance=["Keep responses brief and professional."],
            timeout_seconds=90,
        )
    assert draft.description
    assert draft.persona.role
    assert draft.review.passed, draft.review.as_dict()
    assert not draft.blocked_tools
    assert not draft.blocked_skills
    assert not draft.tools
    assert not draft.skills

    candidate = draft.to_agent_definition(
        template,
        name="live-greeting-assistant",
        approved=True,
    )
    async with Agent(candidate) as runtime_agent:
        result = await runtime_agent.arun("Hello there.")
    assert result.output.strip()
    assert result.metadata["persona_verification"]["passed"] is True
