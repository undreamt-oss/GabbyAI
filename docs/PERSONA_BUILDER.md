<!--
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

     https://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
Copyright 2026-present Gabby Contributors.
-->

# Custom persona builder

`Agent.create_persona_draft()` turns a plain-language job request into a structured draft using the model already configured on that agent. It makes two primary model calls: one to draft the job and persona, and one to review their fit, consistency, boundaries, and capability choices. If a model response does not match the required JSON schema, GabbyAI makes one bounded repair call for that response and validates it again.

See [`examples/persona_builder.py`](https://github.com/undreamt-oss/gabby/blob/main/examples/persona_builder.py) for a runnable host-side example. In brief:

```python
draft = await agent.create_persona_draft(
    "Triage support requests. Be calm and concise, explain the next step, and escalate suspected account compromise."
)
print(draft.as_dict())

# After a person reviews the displayed profile and model review:
candidate = draft.to_agent_definition(
    template,
    name="customer-support-triage",
    approved=True,
)
```

The identifiers passed to `Agent.create_persona_draft()` can only narrow the tools and skills already declared in the definition and permitted by its static environment and policy allowlists. The model receives their IDs and descriptions; it cannot execute them while creating or reviewing a draft. Any capability ID it invents is reported in `blocked_tools` or `blocked_skills` and prevents activation.

`to_agent_definition()` requires explicit approval, a passing model review, and no blocked capability requests. It returns a copy of the supplied template, replacing only the agent name, description, persona, and selected declared tools and skills. The model, instructions, environment, and organization policies remain from the host template. It also enables `verification.persona_compliance` on the candidate; unless a custom `PersonaVerifier` is injected, GabbyAI uses the same configured provider to review each generated response. A failed or unavailable runtime review blocks that response. This adds another model call per run and can reject a response; it is a probabilistic check, not a guarantee of perfect persona consistency.

The configured provider is reused for drafting, review, and optional runtime checks. For example, `ollama` can use a local Ollama endpoint, `huggingface` uses the configured Hugging Face Inference Providers endpoint, and `openai_compatible`, `anthropic`, and `gemini` use their configured API adapters. Provider credentials continue to come from host environment variables or injected providers, not from the persona request.

The `organization_guidance` argument adds model-visible guidance for the draft and its review. It does not create a runtime policy. Concrete permission enforcement remains in the existing tool policy engine, per-run approval checks, sandbox, skill trust checks, output schemas, and other configured runtime controls. Persona text is guidance; it does not change those controls.

## Opt-in live model check

The integration test is skipped unless explicitly enabled and configured. For an OpenAI-compatible provider, set `OPENAI_API_KEY`, `GABBY_PERSONA_MODEL`, and `GABBY_RUN_PERSONA_INTEGRATION=1`, then run:

```sh
uv run --no-sync pytest -m integration tests/integration/test_persona_builder_live.py
```
