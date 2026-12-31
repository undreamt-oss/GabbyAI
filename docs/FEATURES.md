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

# GabbyAI feature catalog

This catalog maps the capabilities implemented in the current GabbyAI release to the guides that
explain how to configure and operate them. GabbyAI is a pre-1.0, stateless agent runtime: it validates
an agent definition, applies configured runtime controls, executes a task, and returns a result.
The host application owns identity, conversation history, persistent memory, application data, and
deployment boundaries.

For a guided setup, start with the [user guide](README_GUIDE.md). For implementation details, see
the [architecture](ARCHITECTURE.md), [extension contracts](EXTENSION_CONTRACTS.md),
[threat model](THREAT_MODEL.md), and [operations guide](OPERATIONS.md).

## Capability classification

This is an ownership and maturity map for the v0.1.x beta line. **Core** means implemented in GabbyAI;
it does not mean every public interface is covered by the [v0.1.x compatibility policy](API_STABILITY.md).
**Optional** means an implemented capability that needs explicit configuration, an extra, or a host
service. **Experimental** means implemented but outside that named compatibility promise or without
complete deployment evidence. Some optional capabilities also have experimental public interfaces.

| Classification | Capabilities |
|---|---|
| Core | Stateless agent construction and runs; immutable resolved definitions; bounded model/tool loop, declared grants, cancellation, result and trace; versioned source skills and deterministic selection; Python embedding/client; FastAPI run/SSE API; in-memory BM25, local SQLite FTS5/vector retrieval, and bounded UTF-8 text/Markdown ingestion. |
| Optional | Structured personas and greetings; model-assisted persona drafts; planning, retries, parallel-safe host tools, approvals, output verification, structured output; optional session persistence and context assembly; versioned execution checkpoints with a SQLite adapter; explicit multi-agent context scopes, validated shared task state, and dependency records; signed package registry and revocation; JWT/OIDC authentication, request-rate controls, resumable stream journals, embedded fixed tenant/model routes; Docker/Podman sandboxing and warm pool; MCP, OpenTelemetry, LF TRACE, signed audit, orchestration adapters, and host-provided retrieval/embedding/reranking. |
| Experimental | Provider-specific adapters and model combinations; public extension, sandbox, registry, and routing interfaces outside the named beta-supported set; stream replay details; generated TypeScript/Go/Rust SDK APIs; source starter packs and optional signed release assets; warm pool and platform/engine combinations without live acceptance. |
| Host-owned | Identity and tenant authorization; per-tenant tool/data isolation and retrieval scope; conversations, memory, and durable application state; model accounts and credentials; custom tool handlers, approval decisions, shared quotas and journals, publisher trust keys, deployment, TLS, monitoring, and evidence retention. |

The sections below describe current behavior and prerequisites. Optional and experimental features
may require additional dependencies, host services, or deployment-specific validation. Follow each
feature's guide and the [operations](OPERATIONS.md) and [threat model](THREAT_MODEL.md) guidance.

## Agents, personas, and host context

- **Declarative and programmatic agents.** Define an agent in YAML or with Python objects. GabbyAI
  validates the configuration and resolves it into an immutable plan at construction. Agent
  definitions combine a model, instructions, persona, environment, tools, skills, knowledge,
  policies, and output contracts.
- **Personas and response profiles.** Set a persona's role, tone, communication style, escalation
  rules, and forbidden behaviors. The persona shapes model instructions; runtime policies continue
  to control actual capabilities and tool execution.
- **Persona builder.** `Agent.create_persona_draft()` uses the configured model to draft and review a
  persona from a plain-language request. It can only choose tools and skills already allowed by the
  host template. A person must approve the draft before it can become an agent definition.
- **Optional persona compliance review.** Configure `verification.persona_compliance` and use the
  built-in model verifier or a host-injected verifier to check generated output. This is an
  additional model-based check and can reject output; it is not a hard guarantee of behavior.
- **Optional greeting.** Set `greeting_message` for text the host can display when opening a chat.
  The greeting is returned by the greeting API and Python/SDK clients; GabbyAI does not add it to the
  model prompt or to run results.
- **Explicit per-run context.** Pass `context`, `memory`, `metadata`, a verified principal, and typed
  `HostContext` when a run needs them. Host context can carry preferences, session summaries, and
  reference snippets. These values are transient inputs; GabbyAI does not persist them between runs.
- **Optional multi-agent state coordination.** Assign participants, record execution IDs and
  dependencies, distribute explicitly addressed session/task context, and validate shared task
  state updates against a host-supplied JSON Schema and per-agent writable fields.

See the [persona builder](PERSONA_BUILDER.md), [host-context and personalization sections in the
user guide](README_GUIDE.md#host-context-for-personalization), and the [stateless execution model](ARCHITECTURE.md).

## Models and execution

- **Built-in chat providers:** OpenAI-compatible APIs (including the `openai` configuration alias),
  Ollama, Hugging Face Inference Providers, local Hugging Face PEFT adapters, Anthropic Messages,
  and Google Gemini. Hosted providers support normalized tool calls; the local PEFT provider is
  text-only and requires the optional `finetuning` dependencies. Streaming is available through the
  runtime and HTTP interfaces for providers that implement it. Provider credentials come from the
  host environment or injected providers.
- **Model boundary controls:** built-in remote provider endpoints require HTTPS; loopback HTTP is
  allowed for local inference. Model request and response sizes are bounded. The default payload
  filter redacts common email, phone, token, and cloud-key patterns and blocks a small set of direct
  instruction-override phrases. It is a guardrail, not a semantic prompt-injection detector.
- **Asynchronous and synchronous use:** the primary Python API is async (`arun` and `astream`),
  with synchronous wrappers (`run` and `stream`) for conventional applications.
- **Bounded execution:** configure step and tool-call limits, deadlines, cancellation, model request
  and response byte limits, tool input/result limits, retrieval-context limits, and per-run token
  and estimated-cost circuit breakers. Cost is calculated from configured rates and provider
  reported usage; it is not a provider billing cap.
- **Optional execution recovery:** `ExecutionManager` and `CheckpointStore` record progress, pauses,
  approvals, step results, and configuration identity for another worker to resume. The SQLite
  reference adapter uses versioned compare-and-swap updates. Uncertain external effects require host
  reconciliation before replay; checkpoints do not make non-idempotent operations exactly once.
- **Results and errors:** Python runs return output, metadata, usage, and an execution trace. Tool
  and HTTP failures use bounded, sanitized error details and stable error categories.
- **Optional planning and revisions:** inject a planner to create an advisory structured plan.
  Replanning can be enabled for up to three bounded revisions after tool observations. A plan
  cannot grant tools or override policy.
- **Skill selection:** the default selector uses configured activation triggers and dependencies.
  An optional model selector can choose among configured skills; its output cannot add capabilities.
- **Retries and parallel tools:** transient model retries and parallel dispatch are opt-in. Parallel
  calls require each host tool to be explicitly marked safe for parallel execution; sequential
  dispatch is the default.
- **Agent composition:** expose a child agent as an explicitly permitted parent tool with
  `AgentTool`. Delegation is bounded by cycle/depth, timeout, and payload limits. Context, memory,
  metadata, and principal are not forwarded by default.
- **Built-in safety defaults:** configuration and skill files are size-bounded and validated;
  provider credentials are not accepted inside agent configuration; built-in remote providers and
  remote container APIs require HTTPS. The default model payload filter redacts common sensitive
  strings and rejects a narrow set of direct override phrases.

See the [user guide](README_GUIDE.md),
[agent composition](README_GUIDE.md#compose-specialized-agents), and
[extension guide](EXTENSIONS.md).

## Tools, policies, and output contracts

- **Host-registered tools** declare JSON Schema input and output contracts, named permissions,
  execution bounds, and optional host resources. GabbyAI validates arguments and results, checks the
  configured policy, and can pass a cooperative cancellation token to context-aware handlers.
- **Policy enforcement** includes declared tool allowlists, permission grants, injectable policy
  engines, and JWT-scope-to-capability mapping. A model response or skill cannot grant its own
  permissions.
- **Human approval hooks** let a host pause marked tool calls for an approval decision. The host
  owns the review UI and reviewer identity. The optional SQLite audit helper records the decision
  and a digest of arguments rather than raw arguments; failures are closed before tool execution.
- **Bounded host callbacks** use a fixed worker pool and queue for synchronous tools. Saturation
  rejects new callbacks; a running synchronous callback cannot be forcibly stopped by cancellation.
- **Run identity and scopes** can be attached by the HTTP authenticator. Scope rules can restrict
  tool and permission grants and add scoped persona instructions; instructions do not replace
  runtime authorization.
- **Structured agent output** validates final JSON against a local JSON Schema Draft 2020-12 schema.
  The validated value is included in result metadata. Structured streams are buffered until the
  output passes validation.
- **Verifiers** can check output with host-defined rules. Persona checks and general verification
  are separate contracts.
- **Built-in tool helpers** include read-only SQLite queries, shell and workspace file tools backed
  by a configured sandbox, sandboxed Python execution, and sandboxed importable Python handlers.

Read [approvals and audit](APPROVALS.md), [structured output](STRUCTURED_OUTPUT.md),
[SQLite data](SQLITE_DATA.md), [sandboxed Python](PYTHON_TOOL.md), and the
[tool contract](EXTENSIONS.md).

## Skills and starter bundles

- **Reusable skills** package instructions, examples, dependency references, activation triggers,
  declared tools, and optional input/output schemas. Skills may be file-backed or supplied from a
  host registry. Configured triggers and dependencies are resolved without granting undeclared
  tools.
- **Versioned packages and registries** support exact SemVer pins, checksummed `.gabskill` archives,
  package inspection, install, uninstall, local audit, static HTTPS catalog search, version
  discovery, and signed dependency fetching. The CLI can build a static signed registry catalog.
- **Publisher trust and revocation** use detached Ed25519 signatures and host-managed public keys.
  Package installation and inspection require signatures by default; unsigned use is an explicit
  local-development override. A host can recheck installed content and publisher revocations before
  and during runs, using SQLite or a host-owned Redis client. SQLite token revocation is also
  available for JWT request authentication.
- **Starter bundles** include customer-support triage, a read-only SQL analyst, a read-only
  sandboxed Git assistant, and a writable sandboxed coding agent for disposable checkouts. The
  checked-in source templates are reviewed examples, not signed packages. Release artifacts are
  signed only when maintainers configure the release signing key.

See [skills and the registry](SKILL_REGISTRY.md), [starter bundles](STARTER_BUNDLES.md), and
the [bundle source directory](https://github.com/undreamt-oss/gabby/tree/main/bundles).

## Knowledge, retrieval, and evaluation

- **Lexical retrieval:** an in-memory BM25 retriever and a persistent SQLite FTS5 store support
  ranked text search and metadata filters.
- **Vector and hybrid retrieval:** SQLite provides exact cosine vector search. `HybridRetriever`
  combines lexical and vector results with reciprocal-rank fusion; `RerankingRetriever` can add a
  second-stage reranker.
- **Embedding providers:** OpenAI-compatible embeddings, Hugging Face feature-extraction
  embeddings, and Gemini embeddings are available as adapters. Embedding providers and vector
  stores remain independently replaceable.
- **Reranking providers:** optional Cohere, Jina, NVIDIA, and Voyage adapters are available.
  Hosted rerankers receive candidate text, so choose them with the deployment's data-handling rules
  in mind.
- **Coordinated indexing:** `HybridIndexCoordinator` and a SQLite generation manifest support
  staged writes, leases, active-generation changes, and recovery for paired lexical/vector indexes.
- **File ingestion:** the built-in root-confined ingestor reads bounded UTF-8 `.txt`, `.log`, `.md`,
  and `.markdown` files, chunks them deterministically, and replaces each source atomically.
  Parsers and chunkers are replaceable; format-specific extraction beyond these built-ins belongs
  to a host-supplied parser.
- **Named knowledge bases:** the CLI and Python API maintain independent indexes with SQLite FTS5
  built in and remote stores available through installed `gabby.knowledge_backends` plugins. Each
  base can be ingested, searched, inspected, source-deleted, and retrieval-evaluated independently
  of the selected model; plugins can use their own remote connector clients.
  Optional LlamaIndex sentence chunking can be configured per base.
- **AutoRAG retrieval:** the optional `AutoRAGRetriever` uses AutoRAG's model-free MCP search for
  broader file formats and configured connected sources. Tenant-specific AutoRAG endpoints and
  indexes remain host-managed; see [runtime integrations](INTEGRATIONS.md#autorag-knowledge-retrieval).
- **RAG optimization:** local chunking/top-k sweeps are available without external model calls.
  An optional CLI bridge runs the upstream AutoRAG search-space evaluator, exports its selected
  config, and reads its bounded summary without adding its dependencies to Gabby's core install.
- **Evaluation:** the CLI and Python APIs support agent regression datasets, retrieval ranking
  evaluation (precision, recall, reciprocal rank, and nDCG), and embedding evaluation. These tools
  report measured behavior for the supplied dataset; they do not certify a model or production
  deployment.

See [knowledge retrieval in the user guide](README_GUIDE.md#knowledge-retrieval),
[SQLite data](SQLITE_DATA.md), [extension contracts](EXTENSION_CONTRACTS.md),
and [examples](EXAMPLES.md).

## APIs, clients, and integrations

- **Python embedding:** construct `Agent` directly, or use the FastAPI `create_app()` factory.
- **HTTP API:** `GET /health`, `GET /v1/agents/{name}/greeting`,
  `POST /v1/agents/{name}/run`, and `POST /v1/agents/{name}/stream`. The SSE API returns typed
  progress, text, completion, and error events.
- **Stream resumption:** keyed streams support idempotent reattachment and event replay while the
  configured journal retains the session. The default in-memory journal requires reconnecting to
  the same process; a local SQLite journal supports same-host multi-worker and restart replay.
  A host can supply another journal implementation. Resumption still ends when the session expires
  or its retained events are unavailable.
- **Authentication and routing:** a service can use bearer tokens or host-injected authentication;
  the optional auth extra provides JWT/OIDC validation, scope mapping, and route-specific run and
  stream authorization. Per-request token revocation checks and a SQLite token-revocation store are
  available. Embedded hosts can bind fixed tenant routes to preconstructed agents and model aliases,
  with optional per-tenant concurrency caps inside the process-wide cap. This router is not a tenant
  control plane or a host-data isolation mechanism.
- **HTTP clients:** `GabbyClient` provides async and sync Python clients. Generated TypeScript/Node,
  Go, and Rust clients support greeting, run, and SSE operations with bearer auth and stream resume.
  The language clients are source archives and repository packages, not separately published
  package-registry releases.
- **MCP:** GabbyAI can discover allowlisted tools from configured Streamable HTTP MCP servers and can
  expose an agent as one `run_agent(task)` MCP tool.
- **Telemetry and signed evidence:** injectable event tracing, OpenTelemetry/OTLP spans, a
  SHA-256-linked Ed25519 signed audit exporter, and an LF TRACE v0.2 Trust Record exporter are
  available. Exporters omit prompts and tool arguments by design; signed claims still depend on
  trusted deployment evidence. LF TRACE v0.2 is a draft; signing proves the origin and integrity of
  claims, not that the claims are independently true or hardware-attested.
- **Orchestration adapters:** thin CrewAI and LangGraph helpers and an n8n HTTP-node example call a
  GabbyAI service. Host applications continue to own workflow state and orchestration decisions.

See the [HTTP client](CLIENT.md), [language SDKs](https://github.com/undreamt-oss/gabby/tree/main/sdks),
[multi-tenant routing](MULTI_TENANT_ROUTING.md),
[runtime integrations](INTEGRATIONS.md), and
[host-orchestrated pipelines](HOST_ORCHESTRATED_PIPELINES.md).

## Operations and optional installation extras

The HTTP service bounds request bodies, receive time, serialized responses, per-process execution
concurrency, and per-caller request rates. It adds standard response security headers, disables
interactive API documentation by default, supports graceful shutdown, and can retain resumable
stream events. An opt-in warm sandbox pool prestarts single-use Linux containers for eligible
workspace-free sandbox profiles.

When configured, Docker or Podman sandboxes run each agent execution in a single-use container with
network access disabled, resource limits, a non-root Linux identity, and an explicitly configured
workspace mount. Docker/Podman CLI and API adapters are included; custom `EngineAdapter`
implementations are injectable. These controls do not isolate ordinary host-registered Python
handlers, the container engine, the host kernel, or an unsafe image. Hosts can inject a scoped
credential provider to pass short-lived credentials to sandbox processes without placing them in
model context or traces.

Use the optional package extras only for the integrations you deploy:

| Extra | Adds |
|---|---|
| `server` | Uvicorn for the `gabby serve` process command |
| `auth` | JWT/OIDC authentication support |
| `windows-sandbox` | Docker Desktop named-pipe API transport on Windows |
| `skill-signing` | Ed25519 skill package signing and verification |
| `mcp` | MCP client and server support |
| `opentelemetry` | OpenTelemetry SDK and OTLP HTTP exporter |
| `trace` | LF TRACE v0.2 Trust Record export |
| `crewai` | CrewAI tool adapter |

The in-process FastAPI factory, model and retrieval contracts, and LangGraph/n8n HTTP usage are
available without a separate hosted control plane. For deployment choices, limits, and host-owned
responsibilities, see [operations](OPERATIONS.md), [scaling](SCALING_AND_OPERATIONS.md),
[container deployment](DEPLOYMENT_CONTAINER.md), and [Kubernetes deployment](DEPLOYMENT_KUBERNETES.md).

## Extension points

Hosts can replace or inject model providers, tools and environments, policy engines, authenticators,
credential providers, approval handlers and audit sinks, verifiers, skill selectors, planners,
retrievers, parsers and chunkers, embedding providers, vector stores, rerankers, tracers, sandbox
engine adapters, skill registries and trust/revocation stores, and resumable-stream journals. The
[extension guide](EXTENSIONS.md) and [extension contracts](EXTENSION_CONTRACTS.md) describe lifecycle,
validation, ownership, and compatibility expectations for these interfaces.

## CLI coverage

The `gabby` command provides:

- Agent initialization, validation, inspection, skill listing, local execution, and HTTP serving.
  `gabby init` includes generic, research, data-analysis, and customer-support templates.
- Knowledge ingestion, deletion, search, named-base lifecycle, retrieval evaluation, local
  optimization, and optional upstream AutoRAG experiment commands.
- Skill initialization, packaging, installation, signing, verification, inspection, audit,
  uninstall, remote search, version listing, signed fetch, and static catalog generation.
- Agent regression evaluation and embedding evaluation.
- Guided terminal workflows for agent setup, validation, execution, knowledge operations, and
  evaluation, with existing command syntax retained.

Run `gabby --help` or see the [CLI section of the user guide](README_GUIDE.md#cli-and-api).

## Scope and limitations

GabbyAI does not host user accounts, retain chats or memory, provision tenant resources, or replace an
application's workflow orchestrator. The host selects the agent and its scoped resources, supplies
credentials, retains durable state, and configures deployment-level isolation. Host-registered
Python handlers are trusted application code unless the tool is explicitly configured to execute in
a sandbox. Persona guidance, payload filtering, model-based verification, and signed records have
specific limits described in the [threat model](THREAT_MODEL.md) and [operations guide](OPERATIONS.md).
