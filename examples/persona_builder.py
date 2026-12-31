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

"""Create, review, and explicitly approve a custom agent persona with a configured model."""

from __future__ import annotations

import asyncio
import json
import os

from gabby import Agent, AgentDefinition, SkillDefinition, Tool, ToolRegistry


def _model_config() -> dict[str, str]:
    provider = os.environ.get("GABBY_PERSONA_PROVIDER", "ollama")
    model = os.environ.get("GABBY_PERSONA_MODEL")
    if not model:
        raise SystemExit("Set GABBY_PERSONA_MODEL to a model available to the chosen provider")
    config = {"provider": provider, "model": model}
    if base_url := os.environ.get("GABBY_PERSONA_BASE_URL"):
        config["base_url"] = base_url
    if api_key_env := os.environ.get("GABBY_PERSONA_API_KEY_ENV"):
        config["api_key_env"] = api_key_env
    return config


async def main() -> None:
    tools = ToolRegistry()
    tools.register(
        Tool(
            name="lookup_order",
            description="Read the status of an order from the host application.",
            parameters={
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
                "additionalProperties": False,
            },
            handler=lambda order_id: {"order_id": order_id, "status": "sample only"},
            output_schema={"type": "object"},
        )
    )
    skills = {
        "customer-support-triage": SkillDefinition(
            name="customer-support-triage",
            version="1.0.0",
            description="Classify a support request and suggest a safe next step.",
            instructions="Separate customer-provided facts from assumptions.",
        )
    }
    template = AgentDefinition(
        name="persona-builder-template",
        model=_model_config(),
        description="Template for user-defined support agents.",
        instructions="Never claim an external action happened without trusted tool evidence.",
        tools=["lookup_order"],
        skills=["customer-support-triage"],
        environment={"allowed_tools": ["lookup_order"]},
        policies={
            "allowed_tools": ["lookup_order"],
            "max_steps": 3,
            "timeout_seconds": 120,
        },
    )
    async with Agent(template, tools=tools, skill_registry=skills) as agent:
        request = input("Describe the job and character for this agent: ").strip()
        draft = await agent.create_persona_draft(
            request,
            organization_guidance=[
                "Order lookup is read-only. Never issue refunds or change account data.",
            ],
        )
        print(json.dumps(draft.as_dict(), indent=2, ensure_ascii=False))

        if not draft.review.passed:
            print("The model review found issues; revise the request before activation.")
            return
        if draft.blocked_tools or draft.blocked_skills:
            print("The request needs capabilities outside the configured allowlists.")
            return
        if input("Type APPROVE after reviewing the draft: ").strip() != "APPROVE":
            print("Draft left inactive.")
            return

        candidate = draft.to_agent_definition(
            template,
            name="custom-support-agent",
            approved=True,
        )
        print("Approved candidate configuration:")
        print(
            json.dumps(
                {
                    "name": candidate.name,
                    "description": candidate.description,
                    "persona": candidate.persona,
                    "tools": candidate.tools,
                    "skills": candidate.skills,
                    "verification": candidate.verification,
                },
                indent=2,
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
