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

# Public API stability and compatibility for v0.1.x

This policy applies when a GabbyAI release explicitly adopts it in its release notes. It is not
retroactive to earlier beta builds. **Beta-supported** means the named contract is intended to
remain compatible through the v0.1.x line. It is not a claim that every provider, operating
system, or deployment has been verified. The [proposed v1.0 policy](COMPATIBILITY.md) is separate.

## Classes and Python inventory

| Class | Meaning |
|---|---|
| Beta-supported | Named shape and documented behavior follow the v0.1.x change rules below. |
| Experimental | Implemented and public, but may change within v0.1.x with release notes and migration guidance. |
| Internal | No consumer compatibility promise. |

`gabby.__all__` is the inventory of intentional package-root Python entry points. The
beta-supported subset is named here. **Every other `gabby.__all__` name is experimental** until
promoted here. Documented imports from submodules that are absent from `__all__` are also
experimental. Underscore-prefixed members, undocumented submodule names, and implementation
details are internal. Importability alone is not a stability guarantee.

| Class | Python entry points and covered members |
|---|---|
| Beta-supported | `Agent(definition, model=..., tools=...)` and `from_file`, `arun`, `astream`, `run`, `aclose`, `close`; `AgentDefinition` fields `name`, `model`, `description`, `skills`, `skill_paths`, `tools`, `instructions`, `policies`; `SkillDefinition` fields `name`, `version`, `description`, `instructions`, `tools`, `dependencies`. |
| Beta-supported | `RunRequest` fields `input`, `context`, `memory`, `metadata`; `ExecutionResult.output`, `.metadata`, `.as_dict`; `AgentStreamEvent.type` and `.data`; `ModelProvider.complete`, `ModelResponse` fields `content`, `tool_calls`, `usage`, `raw`; `Tool` fields `name`, `description`, `parameters`, `handler`, `output_schema`, `permissions`, `execution`, `requires_approval`; `ToolRegistry.register`, `.get`, `.names`; `create_app(agent)` for the single-agent run and stream routes. |
| Beta-supported | `GabbyClient(base_url, agent_name, bearer_token=...)` and `arun`, `astream`, `run`, `stream`, `aclose`, `close`; `RunResult` fields `output`, `metadata`, `trace_id`, `trace`; `StreamEvent.type` and `.data`; `GabbyAPIError.status_code` and `.error_type`. |
| Experimental | Other fields and methods on those classes; `Agent.from_file_mcp`, `Runtime`, `ResolvedAgentDefinition`, `ResolvedSkillDefinition`, `HostContext`, `create_multi_tenant_app`, `TenantRoute`, `StreamJournal`, and all other package-root exports not listed above. |

Beta-supported execution is stateless per request. Callers provide context explicitly; GabbyAI
enforces declared tool grants, schema validation, configured limits, cancellation, and sanitized
remote errors. The host owns injected dependencies and persistent state. Provider-specific models,
other extension protocols, planning, approval, verification, tracing, knowledge, sandbox, signing,
MCP, and routing adapters remain experimental interfaces. Their current behavior and security
requirements are documented in [extension contracts](EXTENSION_CONTRACTS.md).

## Agent YAML, skills, and runtime configuration

The accepted key inventory comes from the loaders in `gabby.config`. Unknown GabbyAI-owned keys
fail validation. Accepted keys absent from a beta-supported column are experimental.

| Surface | Beta-supported keys | Experimental accepted keys |
|---|---|---|
| Agent top level | `name`, `description`, `model`, `skills`, `skill_paths`, `tools`, `instructions`, `policies` | `greeting_message`, `environment`, `knowledge`, `persona`, `verification`, `mcp`, `output_schema`, `sandbox` |
| `model` | `provider`, `model` | Provider-specific options and endpoints; credentials remain host-owned. |
| `policies` | `max_steps`, `max_tool_calls`, `timeout_seconds`, `require_sandbox`, `allowed_tools`, `allowed_permissions`, `max_model_request_bytes`, `max_model_response_bytes` | `max_parallel_tool_calls`, `max_model_retries`, `max_replans`, `scope_rules`, `max_total_tokens`, `max_cost_usd`, `input_cost_per_1m_tokens`, `output_cost_per_1m_tokens` |
| Skill `skill.yaml` | `name`, `version`, `description`, `instructions`, `instructions_file`, `examples`, `examples_file`, `tools`, `dependencies` | `knowledge`, `constraints`, `verification`, `triggers`, `style`, `input_schema`, `output_schema` |

Accepted experimental nested fields are
`environment.{type,description,capabilities,allowed_tools,resources}`,
`knowledge.{sources,top_k,max_context_bytes}`,
`persona.{role,goals,tone,communication_style,boundaries,escalation_rules,forbidden_behaviors}`,
`verification.{enabled,persona_compliance}`, `mcp.{servers,expose}` and each server's
`{url,allow_tools}`, `policies.scope_rules.<scope>.{allowed_tools,allowed_permissions,persona_instructions}`,
`sandbox.{engine,image,adapter,runtime,keepalive_argv,workspace,resources,require_image_digest,api,user}`,
`sandbox.workspace.{path,access,container_path}`, `sandbox.resources.{cpus,memory_bytes,process_limit}`,
and `sandbox.api.{base_url,unix_socket,named_pipe}`. `source_path` and resolved snapshots are
Python construction details, not YAML keys. The [user guide](README_GUIDE.md) covers values,
defaults, precedence, and security requirements.

The beta-supported `.gabskill` format is a ZIP archive containing `skill.yaml` and a
`.gabby-skill.json` manifest with `format: gabby-skill-package`, `format_version: 1`,
`skill.{name,version}`, and `files` entries with `path`, `size`, and `sha256`.
The contract includes exact skill identity/version, declared dependencies, checksum
validation, and rejection of invalid or oversized archives. Exact size limits are
implementation bounds and may tighten to address a security issue.
Signature verification and registry/distribution interfaces are experimental; their current
fail-closed security defaults remain mandatory. See [skill registry](SKILL_REGISTRY.md).

## HTTP, streaming, and SDKs

| Class | Routes and wire contract |
|---|---|
| Beta-supported | `GET /health` returns `{"status":"ok"}`. `POST /v1/agents/{agent_name}/run` and `/stream` accept `input`, `context`, `memory`, `metadata`, `include_trace`; unknown fields fail. Run returns `output`, `metadata`, `trace_id`, nullable `trace`. SSE frames carry JSON `type` and `data`; `text_delta`, `completed`, `error` are core event types. Configured auth, limits, and sanitized failures remain enforced. |
| Experimental | `GET /v1/agents/{agent_name}/greeting`; `host_context` request field; trace body and metadata details; other SSE event types and event payload details; resumable stream headers/journals; `/v1/tenants/{tenant_id}/routes/{route_name}/run` and `/stream`; `X-Gabby-Model`. |

The [client guide](CLIENT.md) and generated OpenAPI schema give current status codes and error
shapes. For beta-supported routes, status **classes** and the sanitized error envelope are
preserved, but exact error prose and optional diagnostic fields are not. Unknown agent names
continue to return 404. Exact non-core SSE event ordering and payloads are experimental.

CLI commands and flags, package extras (`server`, `auth`, `windows-sandbox`,
`skill-signing`, `mcp`, `opentelemetry`, `trace`, `crewai`), `create_app` tuning
parameters (`max_request_bytes`, `request_body_timeout_seconds`,
`authenticator_timeout_seconds`, `max_response_bytes`, `max_concurrent_runs`,
`max_requests_per_minute`, `warm_sandbox_pool_size`, `max_resumable_streams`,
`stream_session_ttl_seconds`, `stream_journal_path`, `stream_journal`, `authenticator`,
`run_scopes`, `stream_scopes`, `allow_unauthenticated`, `expose_docs`, `request_guard`,
`shared_run_capacity`, `shared_resumable_request_capacity`), provider option maps, and
non-core configuration are experimental. The generated TypeScript, Go, and Rust SDK language
APIs are experimental; their run/stream wire payloads must follow the beta-supported HTTP
fields above. These clients are source archives, not independently versioned packages.
See [SDKs](https://github.com/undreamt-oss/gabby/tree/main/sdks).

## Changes, deprecation, and migration within v0.1.x

- Compatible changes include new optional fields, new exports and routes, broader accepted input,
  and additional SSE event types clients can ignore. A required argument, removed field, changed
  field type/meaning, narrower input, or changed security or ownership behavior is breaking for a
  beta-supported contract.
- Planned breaking changes to beta-supported contracts require notice, a replacement, migration
  instructions, and contract tests. Python paths should emit a targeted `DeprecationWarning`
  when safe. YAML and HTTP paths use release notes and their owning guides. Retain the old form
  through the remaining v0.1.x line when safe; otherwise defer removal to the next minor line.
- Experimental changes still require release notes, migration guidance, and relevant tests.
  Internal changes need no migration notice.
- Security, privacy, or data-integrity fixes may require an earlier incompatible change. Release
  notes must name the reason, affected interfaces, and safest migration. Compatibility never
  justifies relaxing a security check.
- Do not silently drop a Python/OS/sandbox combination previously verified and claimed.
  Update the support matrix and migration guidance when verified support changes.

Record observable changes in the [changelog](CHANGELOG.md) and update the closest guide and
contract tests in the same branch. Architecture, lifecycle, security, or wire-boundary changes
also need an ADR. The proposed v1.0 policy has a different deprecation window.
