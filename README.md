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

The host application supplies a request and selected context. GabbyAI resolves the agent definition,
enforces configured policies, runs model and tool calls within defined limits, and returns a result
with an optional execution trace. The host retains caller identity, conversation history, and durable
application state.

Define an agent's role and response style through instructions, skills, and host-provided preferences
or reference material. The runtime uses configured models for inference and applies controls to
tool access and execution. A separate specialist workflow supports local SFT LoRA/QLoRA training
for one existing foundation model per run; it does not train a foundation model from scratch.

The custom persona builder uses the configured model provider to draft and review a role, behavior profile, and requested capabilities. Drafts require human approval, and tool and skill selections stay within the template's configured allowlists. See the [persona builder guide](docs/PERSONA_BUILDER.md).

GabbyAI complements orchestration frameworks such as LangChain, CrewAI, and IBM BeeAI. Those tools
help developers compose agents and workflows. GabbyAI provides governed execution for agents selected
and coordinated by the host application.

The runtime is asynchronous first, with synchronous convenience methods and a FastAPI service. The same agent definition can be used from Python or through the versioned HTTP API. Model providers, tools, retrieval, policy engines, verification, and tracing are replaceable through Python interfaces.

Embedded applications can use `create_multi_tenant_app()` to serve named tenant routes, each with
host-configured model aliases selected per request. The router requires a verified tenant claim and
does not provision tenants or isolate host-owned tools and data stores. See the
[multi-tenant routing guide](docs/MULTI_TENANT_ROUTING.md) for setup and security boundaries.

GabbyAI does not provide a hosted tenant control plane. Host applications configure tenant isolation
and deployment controls. See the [architecture](docs/ARCHITECTURE.md) and [threat model](docs/THREAT_MODEL.md)
for these boundaries.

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

An agent definition combines a model, environment, skills, tools, knowledge sources, instructions,
policies, and verification. GabbyAI validates the definition at construction and resolves it into an
immutable execution plan. Each run has transient state and returns a result. GabbyAI does not create
a chat session or persistent memory. It keeps execution stateless and enforces configured governance
and tool controls.

## Runtime capabilities

| Classification | Capabilities and responsibility |
|---|---|
| Core | Stateless Python execution, validated definitions, bounded model and tool calls, declared tool grants and policies, versioned skills, a Python client, FastAPI run and SSE routes, and local BM25 and SQLite retrieval with bounded text and Markdown ingestion. |
| Optional | Structured personas and greetings, approval and verification hooks, planning and retries, package signing and revocation, Docker and Podman isolation, SQLite journals, embedded tenant and model routes, MCP, OpenTelemetry, signed audit, LF TRACE, and orchestration helpers. These require configuration, optional extras, or host-provided services. |
| Experimental | Public interfaces outside the named beta-supported v0.1.x contract. These include provider-specific adapters, sandbox and registry interfaces, resumable streams, the embedded tenant router, starter packs, the warm sandbox pool, and generated TypeScript, Go, and Rust clients. Availability does not mean verification on every provider or host. |
| Host-owned | Caller identity, tenant authorization and data separation, conversation history, durable application state, credentials, provider accounts, tool handlers, fleet-wide limits, deployment, and monitoring. |

The [feature catalog](docs/FEATURES.md) maps supported capabilities to setup guides, including
optional extras, built-in tools, starter bundles, CLI commands, and host responsibilities.

Review the [starter bundle pack](bundles/README.md) for source-reviewed support, SQL analyst, and
sandboxed Git examples. Signed release artifacts require a maintainer-provisioned signing key.
Optional prewarmed single-use containers are described in the
[scaling guide](docs/SCALING_AND_OPERATIONS.md#prewarmed-sandbox-pools). Lightweight TypeScript,
Go, and Rust HTTP/SSE clients are available under [sdks/](sdks/README.md).

Controls are configurable for each deployment. Skill package installation and inspection require
publisher signatures by default. Signature operations need the optional `skill-signing` extra and
trusted public keys. Sandboxing also requires explicit configuration. Host-provided tool handlers
remain trusted code unless the application supplies a sandboxed implementation. The security
boundary depends on the selected controls and target environment. See the [threat model](docs/THREAT_MODEL.md),
[scaling and operational tradeoffs](docs/SCALING_AND_OPERATIONS.md), and
[operations guide](docs/OPERATIONS.md).

## Quick start

Install the published package from PyPI with:

```sh
pip install gabby-ai
```

The PyPI distribution is named `gabby-ai`. The Python import and command-line tool remain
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

## Release and compatibility

GabbyAI is pre-1.0 beta software. The version in this source tree is declared in `pyproject.toml`;
published distributions and release notes are listed on [PyPI](https://pypi.org/project/gabby-ai/)
and in the [changelog](CHANGELOG.md). The [v0.1.x API stability policy](docs/API_STABILITY.md)
identifies the supported beta interfaces; other public extension APIs may change. Automated checks
cover their stated scope and do not certify a deployment, provider/model pairing, or host and
container-engine combination. Review the [threat model](docs/THREAT_MODEL.md),
[operations guide](docs/OPERATIONS.md), and [release validation](docs/CI.md) before deployment.

## Open source and contributing

See the [runtime integrations guide](docs/INTEGRATIONS.md) for MCP, OpenTelemetry, signed audit,
and orchestration adapters.

GabbyAI is maintained in the [undreamt-oss](https://github.com/undreamt-oss) organization. Contributions are welcome across runtime behavior, providers, documentation, examples, accessibility, security, and developer experience.

Before contributing, read the [contributing guide](CONTRIBUTING.md), [governance](GOVERNANCE.md), and [security policy](SECURITY.md). See the [documentation index](docs/index.md) for architecture, extension contracts, operations, and release guidance.

## Featured On

[![GabbyAI on OSSDrop](https://ossdrop.com/badge/gabby)](https://ossdrop.com/tool/gabby)

