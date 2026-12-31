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

# Roadmap

GabbyAI is a **governed execution runtime for AI agents**. It connects model-driven tasks to explicit
capabilities and applies policies, approvals, verification, and bounded execution around each run.
It complements orchestration frameworks by providing a controlled runtime for the agent work they
coordinate. See the [project overview](index.md) and [architecture](ARCHITECTURE.md) for the current
product boundary.

## Available today

- Async-first Python runtime with synchronous wrappers, a versioned FastAPI service, and a stateless
  HTTP client. The host owns conversation history, user identity, and durable application state.
- Optional embedded `create_multi_tenant_app()` routing for fixed tenant/route bindings with
  host-configured model aliases. Selection is limited to registered agents; the host still owns
  identity, tenant-specific resources, quotas, and workflow orchestration. See the
  [multi-tenant routing guide](MULTI_TENANT_ROUTING.md).
- Hosted model integrations for OpenAI-compatible endpoints, Ollama, Hugging Face Inference
  Providers, Anthropic Messages, and Gemini GenerateContent, plus optional local SFT LoRA/QLoRA
  training and text-only inference for compatible PEFT adapters. Training applies to one existing
  foundation model per run; it does not train a model from scratch.
- Agent definitions and reusable skill packages, with deterministic or optional model-based skill
  selection, optional bounded planning, typed tool contracts, structured output validation, and
  explicit runtime policies.
- Governed tool execution with bounded calls, deadlines, cancellation, optional host approval,
  verification, tracing, and optional per-run container isolation for supported tools.
- Optional MCP client/server integration, OpenTelemetry spans, signed audit records, LF TRACE
  evidence, and lightweight HTTP adapters for LangGraph, CrewAI, and n8n. These integrations remain
  optional and do not replace the host application's orchestration or deployment responsibilities.
- Knowledge retrieval through injected retrievers, SQLite FTS5 lexical search and SQLite vector
  search, replaceable embedding and reranking providers, and built-in UTF-8 plain-text and Markdown
  ingestion. Specialized formats require a host-provided parser.
- Explicit, stateless child-agent delegation through `AgentTool`. The host still owns workflow
  orchestration, shared state, and coordination among agents; the optional router dispatches only
  fixed route/model bindings.
- Reviewed source starter packs for support, read-only SQL, sandboxed Git inspection, and sandboxed
  coding in disposable writable checkouts; a release job can publish signed packages when a
  publisher key is configured. Generated TypeScript, Go, and Rust HTTP/SSE clients and an opt-in
  warm Linux sandbox pool are also implemented.

The [feature catalog](FEATURES.md#capability-classification) classifies these as core, optional,
experimental, or host-owned. Availability in the repository is separate from the v0.1.x
compatibility promise and from deployment acceptance.

## Product boundaries

- Fine-tuning workflows target one existing foundation model per run. GabbyAI provides bounded SFT
  dataset preparation and validation, optional local LoRA/QLoRA training, adapter inspection, and
  local text inference for compatible adapters. It does not train foundation models from scratch or
  change their architecture. Knowledge stores remain independent of model providers and can be
  connected to any compatible agent through the host's configured retrieval integration.
- Built-in file ingestion accepts `.txt`, `.log`, `.md`, and `.markdown`. It does not include PDF,
  OCR, office-document, email, archive, or structured-data parsers. See
  [ADR 0125](architecture/adr/0125-plain-text-markdown-ingestion.md).
- Instructions, skills, and retrieved references shape model responses. Runtime policies and
  capability checks enforce tool access and execution controls; optional verifiers can reject outputs
  that fail configured checks.
- `gabby serve` and `create_app()` serve one agent per instance. The optional embedded
  `create_multi_tenant_app()` binds several fixed routes to verified tenant claims and model
  aliases; the host still owns identity, tenant-specific tools, retrieval, storage, and quotas.
- Built-in persistence is SQLite and is intended for local or single-service use. GabbyAI does not
  ship PostgreSQL storage adapters.
- MCP, OpenTelemetry, signed audit, and orchestrator adapters are optional integrations. They do not
  make GabbyAI a multi-agent workflow orchestrator or replace host ownership of identity, state,
  credentials, deployment, and telemetry retention.
- Source starter packs are reviewed examples; signed release assets exist only when the protected
  signing job runs with a publisher key. The warm pool and generated client APIs remain experimental.
  Repository code and release workflow configuration do not establish production acceptance.

## Areas for future development

The project prioritizes improvements to the supported runtime, provider and knowledge integrations,
deployment references, and developer experience. Compatibility, security, and operational changes
are documented with the interfaces they affect. Integrations that require external services or
platform-specific guarantees remain optional until their behavior is validated in the target
environment. The roadmap is directional; release notes and API policies define what is available in
each version.

New capabilities should state their owner, trust boundary, lifecycle, limits, and failure behavior.
Update the relevant user guide and architecture decision record whenever a change alters a public
contract. Avoid implying that a model instruction, skill, or retrieved document can override
runtime-enforced governance.
