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

"""Persona drafting, review, capability allowlisting, and runtime verification."""

from __future__ import annotations

import asyncio
import json
from typing import Any, cast

import pytest

from gabby.agent import Agent
from gabby.config import AgentDefinition, ConfigError, SkillDefinition
from gabby.models import ModelError, ModelResponse
from gabby.persona import (
    ModelPersonaVerifier,
    PersonaBuilder,
    PersonaBuildError,
    PersonaDraft,
    PersonaProfile,
    PersonaReview,
)
from gabby.runtime import AgentRuntimeError
from gabby.tools import Tool, ToolRegistry


def _profile(*, tools: list[str] | None = None, skills: list[str] | None = None) -> dict[str, Any]:
    return {
        "description": "Triage customer order questions and prepare a safe next step.",
        "persona": {
            "role": "Customer support triage assistant",
            "goals": ["Identify the customer's issue", "Recommend the next support step"],
            "tone": "Calm and professional",
            "communication_style": "Concise, empathetic, and direct",
            "boundaries": ["Do not claim an order was changed"],
            "escalation_rules": ["Escalate suspected account compromise"],
            "forbidden_behaviors": ["Never ask for a password"],
        },
        "tools": tools or [],
        "skills": skills or [],
    }


def _review(*, passed: bool = True, issues: list[str] | None = None) -> dict[str, Any]:
    return {
        "passed": passed,
        "summary": "The role fits the request and respects the supplied limits.",
        "issues": issues or [],
        "suggestions": [],
    }


class QueuedModel:
    name = "queued"

    def __init__(self, responses: list[dict[str, Any] | str]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> ModelResponse:
        self.calls.append(kwargs)
        content = self.responses.pop(0)
        if isinstance(content, str):
            return ModelResponse(content=content)
        return ModelResponse(content=json.dumps(content))


def _tool(name: str) -> Tool:
    return Tool(
        name=name,
        description=f"Look up {name.replace('_', ' ')} data.",
        parameters={"type": "object", "properties": {}},
        handler=lambda: "fixture",
        output_schema={"type": "string"},
    )


def _tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(_tool("lookup_order"))
    registry.register(_tool("send_email"))
    return registry


def _template() -> AgentDefinition:
    return AgentDefinition(
        name="template",
        model={"provider": "openai_compatible", "model": "configured-model"},
        instructions="Never claim a support action has been completed without tool evidence.",
        environment={"allowed_tools": ["lookup_order"]},
        skills=["ticket-triage"],
        tools=["lookup_order", "send_email"],
        policies={
            "allowed_tools": ["lookup_order"],
            "max_steps": 2,
            "timeout_seconds": 20,
        },
    )


def _agent(model: QueuedModel) -> Agent:
    return Agent(
        _template(),
        model=model,
        tools=_tool_registry(),
        skill_registry={
            "ticket-triage": SkillDefinition(
                name="ticket-triage",
                description="Classify a support ticket and suggest a safe next step.",
                version="1.0.0",
            )
        },
    )


@pytest.mark.asyncio
async def test_agent_drafts_and_reviews_persona_with_its_configured_model() -> None:
    model = QueuedModel(
        [
            _profile(
                tools=["lookup_order"],
                skills=["ticket-triage"],
            ),
            _review(),
        ]
    )
    agent = _agent(model)

    draft = await agent.create_persona_draft(
        "Triage support requests. Be calm, concise, and never promise actions.",
        organization_guidance=["Escalate suspected account compromise."],
    )

    assert draft.persona.role == "Customer support triage assistant"
    assert draft.tools == ("lookup_order",)
    assert draft.skills == ("ticket-triage",)
    assert draft.blocked_tools == ()
    assert draft.review.passed is True
    assert draft.requires_human_approval is True
    assert len(model.calls) == 2
    assert all(call["model"] == "configured-model" for call in model.calls)
    assert all(call["tools"] == [] for call in model.calls)
    first_request = json.loads(model.calls[0]["messages"][1]["content"])
    assert set(first_request["available_tools"]) == {"lookup_order"}
    assert first_request["required_output_schema"]["properties"]["tools"]["items"]["enum"] == [
        "lookup_order"
    ]
    assert "Never claim a support action" in first_request["organization_guidance"][0]


@pytest.mark.asyncio
async def test_persona_builder_fails_closed_on_malformed_or_unknown_profile_fields() -> None:
    for content in (
        "not-json",
        {**_profile(), "policies": {"allowed_tools": ["anything"]}},
    ):
        builder = PersonaBuilder(
            QueuedModel([content]),
            model="fixture",
            max_request_bytes=16_000,
            max_response_bytes=16_000,
        )
        with pytest.raises(PersonaBuildError):
            await builder.create_draft("Make an assistant", timeout_seconds=2)


@pytest.mark.asyncio
async def test_persona_builder_rejects_invalid_inputs_before_calling_the_model() -> None:
    model = QueuedModel([])
    builder = PersonaBuilder(
        model,
        model="fixture",
        max_request_bytes=16_000,
        max_response_bytes=16_000,
    )
    invalid_calls: list[tuple[str, dict[str, Any]]] = [
        ("", {}),
        ("Make an assistant", {"timeout_seconds": 0}),
        ("Make an assistant", {"timeout_seconds": True}),
        ("Make an assistant", {"available_tools": []}),
        ("Make an assistant", {"available_tools": {"": "description"}}),
        ("Make an assistant", {"available_tools": {"tool": 42}}),
        (
            "Make an assistant",
            {"available_tools": {"tool": "x" * 2_001}},
        ),
        (
            "Make an assistant",
            {"available_tools": {"tool": "one", " tool ": "two"}},
        ),
        ("Make an assistant", {"organization_guidance": "not a list"}),
        ("Make an assistant", {"organization_guidance": [""]}),
        (
            "Make an assistant",
            {"organization_guidance": ["guidance"] * 33},
        ),
    ]

    for request, kwargs in invalid_calls:
        with pytest.raises(ValueError):
            await builder.create_draft(request, **kwargs)
    assert not model.calls


@pytest.mark.asyncio
async def test_persona_builder_rejects_duplicate_profile_entries_and_capabilities() -> None:
    duplicate_goal = _profile()
    duplicate_goal["persona"]["goals"] = ["same", "same"]
    duplicate_tool = _profile(tools=["lookup_order", "lookup_order"])
    for profile in (duplicate_goal, duplicate_tool):
        builder = PersonaBuilder(
            QueuedModel([profile, _review()]),
            model="fixture",
            max_request_bytes=16_000,
            max_response_bytes=16_000,
        )
        with pytest.raises(PersonaBuildError):
            await builder.create_draft(
                "Make an assistant", available_tools={"lookup_order": "Read order status"}
            )


@pytest.mark.asyncio
async def test_persona_builder_explains_empty_capability_catalogs_to_the_model() -> None:
    model = QueuedModel([_profile(), _review()])
    builder = PersonaBuilder(
        model,
        model="fixture",
        max_request_bytes=16_000,
        max_response_bytes=16_000,
    )

    await builder.create_draft("Make a text-only greeting assistant")

    request = json.loads(model.calls[0]["messages"][1]["content"])
    assert request["capability_selection_rules"] == {
        "tools": "Return an empty list; no tools are allowlisted.",
        "skills": "Return an empty list; no skills are allowlisted.",
    }
    assert request["required_output_schema"]["properties"]["tools"]["maxItems"] == 0
    assert request["required_output_schema"]["properties"]["skills"]["maxItems"] == 0


@pytest.mark.asyncio
async def test_persona_builder_repairs_model_output_once_to_match_the_schema() -> None:
    model = QueuedModel(["not-json", _profile(), _review()])
    builder = PersonaBuilder(
        model,
        model="fixture",
        max_request_bytes=16_000,
        max_response_bytes=16_000,
    )

    draft = await builder.create_draft("Make a text-only greeting assistant")

    assert draft.persona.role == "Customer support triage assistant"
    assert draft.review.passed
    assert len(model.calls) == 3
    repair_request = json.loads(model.calls[1]["messages"][1]["content"])
    assert repair_request["previous_response"] == "not-json"


@pytest.mark.asyncio
async def test_persona_builder_falls_back_when_provider_rejects_json_schema() -> None:
    class PromptOnlyModel:
        name = "prompt-only"

        def __init__(self) -> None:
            self.responses = [_profile(), _review()]
            self.structured_requests = 0

        async def complete(
            self, *, response_format: dict[str, Any] | None = None, **_: Any
        ) -> ModelResponse:
            if response_format is not None:
                self.structured_requests += 1
                raise ModelError("Model returned HTTP 400")
            return ModelResponse(content=json.dumps(self.responses.pop(0)))

    model = PromptOnlyModel()
    agent = _agent(model)  # type: ignore[arg-type]

    draft = await agent.create_persona_draft("Triage customer tickets")

    assert draft.review.passed
    assert model.structured_requests == 2


@pytest.mark.asyncio
async def test_persona_builder_sanitizes_provider_failures_and_deadlines() -> None:
    class FailingModel:
        name = "failing"

        async def complete(self, **_: Any) -> ModelResponse:
            raise RuntimeError("secret provider response")

    class WaitingModel:
        name = "waiting"

        async def complete(self, **_: Any) -> ModelResponse:
            await asyncio.Event().wait()
            return ModelResponse(content="{}")

    for model, timeout in ((FailingModel(), 2), (WaitingModel(), 0.001)):
        builder = PersonaBuilder(
            model,
            model="fixture",
            max_request_bytes=16_000,
            max_response_bytes=16_000,
        )
        with pytest.raises(PersonaBuildError) as failure:
            await builder.create_draft("Make an assistant", timeout_seconds=timeout)
        assert "secret provider response" not in str(failure.value)


def test_persona_builder_and_model_verifier_validate_constructor_options() -> None:
    class MissingComplete:
        pass

    invalid_options: tuple[tuple[Any, Any, Any], ...] = (
        (MissingComplete(), 1, 1),
        (QueuedModel([]), "fixture", 1),
        (QueuedModel([]), 0, 1),
        (QueuedModel([]), 1, True),
    )
    for model, request_limit, response_limit in invalid_options:
        with pytest.raises(ValueError):
            PersonaBuilder(
                model,
                model="fixture",
                max_request_bytes=request_limit,
                max_response_bytes=response_limit,
            )
    with pytest.raises(ValueError, match="timeout_seconds"):
        ModelPersonaVerifier(
            QueuedModel([]),
            model="fixture",
            max_request_bytes=1,
            max_response_bytes=1,
            timeout_seconds=0,
        )


def test_persona_draft_activation_rejects_blocked_or_mismatched_capabilities() -> None:
    draft = PersonaDraft(
        description="A support triage assistant.",
        persona=PersonaProfile(
            role="Support assistant",
            goals=("Triage the request",),
            tone="Calm",
            communication_style="Concise",
            boundaries=("Do not change orders",),
            escalation_rules=(),
            forbidden_behaviors=(),
        ),
        tools=("lookup_order",),
        skills=("ticket-triage",),
        review=PersonaReview(passed=True, summary="No issues found."),
        _available_tools=("lookup_order",),
        _available_skills=("ticket-triage",),
    )
    assert draft.as_dict()["requires_human_approval"] is True
    with pytest.raises(PersonaBuildError, match="allowlist"):
        PersonaDraft(
            **{
                **draft.__dict__,
                "blocked_tools": ("send_email",),
            }
        ).to_agent_definition(_template(), name="safe-agent", approved=True)
    with pytest.raises(PersonaBuildError, match="AgentDefinition template"):
        draft.to_agent_definition(object(), name="safe-agent", approved=True)  # type: ignore[arg-type]
    with pytest.raises(PersonaBuildError, match="non-empty string"):
        draft.to_agent_definition(_template(), name=" ", approved=True)

    invalid_template = _template()
    invalid_template.name = ""
    with pytest.raises(PersonaBuildError, match="template is invalid"):
        draft.to_agent_definition(invalid_template, name="safe-agent", approved=True)

    mismatched_tools = _template()
    mismatched_tools.tools = ["send_email"]
    with pytest.raises(PersonaBuildError, match="tool allowlist"):
        draft.to_agent_definition(mismatched_tools, name="safe-agent", approved=True)

    mismatched_skills = _template()
    mismatched_skills.skills = ["another-skill"]
    with pytest.raises(PersonaBuildError, match="skill allowlist"):
        draft.to_agent_definition(mismatched_skills, name="safe-agent", approved=True)

    out_of_template_tool = PersonaDraft(
        **{
            **draft.__dict__,
            "tools": ("send_email",),
        }
    )
    tool_restricted_template = _template()
    tool_restricted_template.tools = ["lookup_order"]
    with pytest.raises(PersonaBuildError, match="selected a tool"):
        out_of_template_tool.to_agent_definition(
            tool_restricted_template, name="safe-agent", approved=True
        )

    out_of_template_skill = PersonaDraft(
        **{
            **draft.__dict__,
            "skills": ("another-skill",),
        }
    )
    with pytest.raises(PersonaBuildError, match="selected a skill"):
        out_of_template_skill.to_agent_definition(_template(), name="safe-agent", approved=True)

    invalid_profile = PersonaDraft(
        **{
            **draft.__dict__,
            "persona": PersonaProfile(
                role=123,  # type: ignore[arg-type]
                goals=(),
                tone="Calm",
                communication_style="Concise",
                boundaries=(),
                escalation_rules=(),
                forbidden_behaviors=(),
            ),
        }
    )
    with pytest.raises(PersonaBuildError, match="Generated agent definition"):
        invalid_profile.to_agent_definition(_template(), name="safe-agent", approved=True)


@pytest.mark.asyncio
async def test_agent_persona_allowlist_cannot_expand_configured_capabilities() -> None:
    agent = _agent(QueuedModel([]))

    with pytest.raises(ConfigError, match="cannot grant undeclared capabilities"):
        await agent.create_persona_draft("Triage", allowed_tools=["delete_customer"])

    with pytest.raises(ConfigError, match="cannot grant undeclared capabilities"):
        await agent.create_persona_draft("Triage", allowed_skills=["new-skill"])

    with pytest.raises(ConfigError, match="organization_guidance"):
        await agent.create_persona_draft("Triage", organization_guidance="not-a-sequence")


@pytest.mark.asyncio
async def test_failed_model_review_remains_an_unapproved_draft() -> None:
    model = QueuedModel(
        [_profile(), _review(passed=True, issues=["The role conflicts with policy."])]
    )
    agent = _agent(model)
    draft = await agent.create_persona_draft("Triage customer tickets")

    assert not draft.review.passed
    assert draft.review.issues == ("The role conflicts with policy.",)
    with pytest.raises(PersonaBuildError, match="reported issues"):
        draft.to_agent_definition(_template(), name="support-triage", approved=True)


@pytest.mark.asyncio
async def test_persona_review_ignores_no_issue_sentinel_but_keeps_failed_verdict() -> None:
    model = QueuedModel([_profile(), _review(passed=False, issues=["No issues identified."])])
    draft = await _agent(model).create_persona_draft("Triage customer tickets")

    assert not draft.review.passed
    assert not draft.review.issues


@pytest.mark.asyncio
async def test_approved_draft_changes_only_persona_job_and_selected_capabilities() -> None:
    agent = _agent(
        QueuedModel([_profile(tools=["lookup_order"], skills=["ticket-triage"]), _review()])
    )
    draft = await agent.create_persona_draft("Triage customer tickets")

    with pytest.raises(PersonaBuildError, match="must approve"):
        draft.to_agent_definition(_template(), name="support-triage")
    candidate = draft.to_agent_definition(_template(), name="support-triage", approved=True)

    assert candidate.name == "support-triage"
    assert candidate.description == draft.description
    assert candidate.persona == draft.persona.as_dict()
    assert candidate.tools == ["lookup_order"]
    assert candidate.skills == ["ticket-triage"]
    assert candidate.model == _template().model
    assert candidate.instructions == _template().instructions
    assert candidate.policies == _template().policies
    assert candidate.environment == _template().environment
    assert candidate.verification == {"persona_compliance": True}
    assert _template().verification == {}


def test_persona_config_compilation_includes_goals_and_boundaries() -> None:
    definition = _template()
    definition.persona = _profile()["persona"]
    agent = Agent(
        definition,
        model=QueuedModel([]),
        tools=_tool_registry(),
        skill_registry={"ticket-triage": SkillDefinition(name="ticket-triage", version="1.0.0")},
    )

    assert "Goals:" in agent.definition.persona_prompt
    assert "Boundaries:" in agent.definition.persona_prompt
    assert "Do not claim an order was changed" in agent.definition.persona_prompt


@pytest.mark.asyncio
async def test_persona_compliance_uses_configured_model_by_default_and_fails_closed() -> None:
    model = QueuedModel(["I cannot check that order.", "not-json"])
    definition = _template()
    definition.persona = _profile()["persona"]
    definition.verification["persona_compliance"] = True
    definition.tools = []
    definition.skills = []
    definition.policies["allowed_tools"] = []
    definition.environment["allowed_tools"] = []
    agent = Agent(
        definition,
        model=model,
    )

    assert isinstance(agent.persona_verifier, ModelPersonaVerifier)
    with pytest.raises(AgentRuntimeError, match="persona compliance verification did not pass"):
        await agent.arun("What is the status of my order?")
    assert model.calls[1]["tools"] == []


@pytest.mark.asyncio
async def test_model_persona_verifier_returns_advisory_structured_result() -> None:
    model = QueuedModel([_review()])
    verifier = ModelPersonaVerifier(
        model,
        model="fixture",
        max_request_bytes=16_000,
        max_response_bytes=16_000,
    )
    result = await verifier.verify_persona(
        request=type("Request", (), {"input": "Help me with an order."})(),
        output="I can look that up for you.",
        persona={"role": "Support assistant", "tone": "calm"},
        trace=cast(Any, object()),
    )

    assert result.passed
    assert result.method == "model_persona_review"
    assert result.details["model"] == "fixture"
    assert model.calls[0]["tools"] == []


def test_persona_profile_as_dict_uses_configurable_fields() -> None:
    profile = PersonaProfile(
        role="Support assistant",
        goals=("Resolve the request",),
        tone="Calm",
        communication_style="Concise",
        boundaries=("Do not make changes",),
        escalation_rules=("Escalate account compromise",),
        forbidden_behaviors=("Do not request passwords",),
    )
    review = PersonaReview(passed=True, summary="Looks coherent.")

    assert profile.as_dict()["goals"] == ["Resolve the request"]
    assert review.as_dict() == {
        "passed": True,
        "summary": "Looks coherent.",
        "issues": [],
        "suggestions": [],
    }
