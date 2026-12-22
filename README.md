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

<div align="center">

<img width="180" height="180" alt="Background=No Fill" src="https://github.com/user-attachments/assets/6cc20793-6a6a-406e-adee-2e0855a90b44" />

# GabbyAI

**A governed execution runtime for AI agents**

GabbyAI turns model-driven agent workflows into controlled, inspectable executions. Define an agent’s capabilities, connect it to approved tools and skills, and apply runtime policies, approvals, execution limits, and optional verification around every run. Use the same runtime from Python or through an HTTP API, with the host application retaining ownership of identity, conversation history, and durable state.

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100%2B-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/15741/badge)](https://www.bestpractices.dev/projects/15741)

[Documentation](docs/index.md) · [Feature catalog](docs/FEATURES.md) · [Architecture](docs/ARCHITECTURE.md) · [Quick Start](#quick-start) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

</div>

---

## About

GabbyAI gives developers a clear runtime boundary for agent execution. A host application supplies a request and the context or memory it chooses to use. GabbyAI resolves the agent definition, enforces configured policies, runs model and tool calls within defined limits, and returns a result with an optional execution trace. This lets teams build agent workflows around explicit capabilities and observable controls while keeping application state in the host.

Shape an agent’s role and response style through its instructions, skills, and host-provided preferences or reference material. GabbyAI carries that context into each run and applies configured controls to tool access and execution. The model generates the response; GabbyAI supplies the governed runtime around it. It works with existing models and does not train them or modify their weights.

The custom persona builder uses the configured model provider to draft and review a role, behavior profile, and requested capabilities. Drafts require human approval, and tool and skill selections stay within the template's configured allowlists. See the [persona builder guide](docs/PERSONA_BUILDER.md).

GabbyAI is complementary to agent orchestration frameworks such as LangChain, CrewAI, and IBM BeeAI. Those frameworks help developers compose agents and workflows; GabbyAI focuses on the runtime boundary for a configured agent: enforcing tool permissions and policies, applying approvals and verification, bounding execution, and returning traceable results. GabbyAI does not aim to replace an application's orchestration layer. It can serve as the governed execution runtime for an agent or workflow selected and coordinated by the host application.

The runtime is asynchronous first, with synchronous convenience methods and a FastAPI service. The same agent definition can be used from Python or through the versioned HTTP API. Model providers, tools, retrieval, policy engines, verification, and tracing are replaceable through Python interfaces.

Embedded applications can use `create_multi_tenant_app()` to serve named tenant routes, each with
host-configured model aliases selected per request. The router requires a verified tenant claim and
does not provision tenants or isolate host-owned tools and data stores. See the
[multi-tenant routing guide](docs/MULTI_TENANT_ROUTING.md) for setup and security boundaries.

GabbyAI governs agent execution inside the runtime. It is not a hosted multi-tenant control plane, an identity-management system, or the owner of application conversations and durable memory. Host applications remain responsible for caller identity, long-term state, and deployment-level isolation. See the [architecture](docs/ARCHITECTURE.md) and [threat model](docs/THREAT_MODEL.md) for these boundaries.

## Architecture

```text
Host application
  ├── owns conversation history and durable state
  └── sends request + selected context
        ↓
GabbyAI governance and execution runtime
  ├── resolved agent definition and skills
  ├── model provider and knowledge retrieval
  ├── policy checks and bounded tool execution
  ├── optional approvals and verification
  └── bounded result and optional trace
        ↓
Host application
```

An agent definition composes a model, environment, skills, tools, knowledge sources, instructions, policies, and verification. At construction, GabbyAI validates and resolves configuration into an immutable execution plan. Each run receives its own transient state and ends with a result; it does not implicitly create a chat session or persistent memory. Stateless execution is the runtime's state-ownership model; governance and controlled tool execution are the product's central purpose.

## Runtime capabilities

| Classification | Capabilities and responsibility |
|---|---|
| Core | Stateless Python agent execution; validated definitions; bounded model and tool calls; declared tool grants and policies; versioned skills; Python client; FastAPI run and SSE routes; local BM25/SQLite retrieval and bounded text/Markdown ingestion. |
| Optional | Structured personas and greetings, approval and verification hooks, planning and retries, package signing and revocation, Docker/Podman isolation, SQLite journals, fixed embedded tenant/model routes, MCP, OpenTelemetry, signed audit, LF TRACE, and orchestration helpers. These require configuration, extras, or host-provided services. |
| Experimental | Public interfaces outside the named beta-supported v0.1.x contract, including provider-specific adapters, sandbox and registry interfaces, resumable streams, the embedded tenant router, starter packs, warm sandbox pool, and generated TypeScript, Go, and Rust client APIs. Implemented does not mean verified on every provider or host. |
| Host-owned | Caller identity, tenant authorization and data separation, conversation history, durable application state, credentials, provider accounts, tool handlers, fleet-wide limits, deployment, and monitoring. |

The [feature catalog](docs/FEATURES.md) maps the implemented capability set to setup guides,
including optional extras, built-in tools, starter bundles, CLI commands, and host responsibilities.

Review the [starter bundle pack](bundles/README.md) for source-reviewed support, SQL analyst, and
sandboxed Git examples. Signed release artifacts require a maintainer-provisioned signing key.
Optional prewarmed single-use containers are described in the
[scaling guide](docs/SCALING_AND_OPERATIONS.md#prewarmed-sandbox-pools). Lightweight TypeScript,
Go, and Rust HTTP/SSE clients are available under [sdks/](sdks/README.md).

Controls are configurable to fit the deployment. Publisher signatures are required by default when installing or inspecting skill packages; Ed25519 operations need the optional `skill-signing` extra and trusted public keys. Sandboxing requires explicit configuration, and host-provided tool handlers are trusted code unless a sandboxed implementation is supplied. The effective security boundary depends on the selected controls and target environment. See the [threat model](docs/THREAT_MODEL.md), [scaling and operational tradeoffs](docs/SCALING_AND_OPERATIONS.md), and [current limitations](docs/PROJECT_SCORECARD.md).

## Quick start

Install the published package from PyPI with:

```sh
pip install gabby-ai
```

The PyPI distribution is named `gabby-ai`; the Python import and command-line tool remain
`gabby`. Add an extra when you need optional functionality, for example
`pip install "gabby-ai[server,auth]"` to run the HTTP server with JWT authentication.

To work on GabbyAI's source code, clone the repository and install the checkout in editable mode.
Changes made in the checkout will then be used immediately:

```sh
git clone https://github.com/undreamt-oss/gabby.git
cd gabby
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[server,auth]"
```

On Windows PowerShell, activate the environment with `.\.venv\Scripts\Activate.ps1` instead of
`source .venv/bin/activate`.

To install the full contributor environment and run the checks, use the locked development setup:

```sh
uv sync --frozen --group dev --extra server --extra auth
uv run pytest
```

Create a starter agent and inspect its configuration:

```sh
gabby init --template customer-support ./agent.yaml
gabby validate ./agent.yaml
```

Edit `agent.yaml` to choose a model and configure the agent’s instructions, skills, tools, and policies. Keep credentials outside the file. For example, set the configured provider’s API key in the environment, then run:

```sh
export MODEL_API_KEY="..."
gabby run ./agent.yaml "Summarize this request"
```

In Windows PowerShell, set the variable with `$env:MODEL_API_KEY = "..."` before running GabbyAI.

The generated starter uses a placeholder model and grants no tools by default. Add the correct provider credential variable and explicitly register tools in the consuming application before granting them to an agent. See the [complete user guide](docs/README_GUIDE.md) for provider-specific setup, configuration, tools, skills, knowledge, Python embedding, API serving, and deployment.

## Project status

The declared package version in this tree is `0.1.0b7`; **this is an unpublished beta-release
candidate**, not a published or production-certified release. The [v0.1.x API stability policy](docs/API_STABILITY.md)
names a beta-supported subset; other public extension APIs remain experimental. Local tests and
static checks establish only the behaviors they exercise; they do not certify a hosted deployment,
every provider/model pairing, or every container host and engine combination. Review the
[release notes](CHANGELOG.md), [readiness scorecard](docs/PROJECT_SCORECARD.md), and
[threat model](docs/THREAT_MODEL.md) before evaluating it for sensitive or production workloads.

## Open source and contributing

See the [runtime integrations guide](docs/INTEGRATIONS.md) for MCP, OpenTelemetry, signed audit,
and orchestration adapters.

GabbyAI is maintained in the [undreamt-oss](https://github.com/undreamt-oss) organization. Contributions are welcome across runtime behavior, providers, documentation, examples, accessibility, security, and developer experience.

Before contributing, read the [contributing guide](CONTRIBUTING.md), [governance](GOVERNANCE.md), and [security policy](SECURITY.md). See the [documentation index](docs/index.md) for architecture, extension contracts, operations, and release guidance.

## Featured On

[![GabbyAI on OSSDrop](https://ossdrop.com/badge/gabby)](https://ossdrop.com/tool/gabby)

