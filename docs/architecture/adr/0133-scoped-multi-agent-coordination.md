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

# ADR 0133: Scoped Multi-Agent Coordination

- **Status:** Accepted
- **Date:** 2026-12-20
- **Decision owners:** GabbyAI maintainers

## Context

`AgentTool` delegates a task string to one child and deliberately keeps parent context private.
Host-orchestrated pipelines may have several independently configured agents that need selected
session information, a shared task objective, separate local context, versioned shared state, and
execution dependencies. Those needs should not make an agent's private context implicit or turn the
runtime into a general workflow engine.

## Decision

Provide an optional `MultiAgentCoordinator` and `CoordinationStore` contract in
`src/gabby/coordination.py`, with a local `SQLiteCoordinationStore` reference adapter. A bounded
`MultiAgentTask` stores an objective reference and label, a host-supplied JSON Schema, validated
shared state, and assigned agent execution records. The coordinator does not select agents, dispatch
workers, or choose a workflow.

Context sharing is explicit by recipient. `ScopedContextItem` separates session and task context,
which name their authorized recipient agents, from agent-local context, which names exactly one owner.
The host authenticates session access before passing session context and maps each authenticated
worker to its assigned agent ID before calling update methods. `context_for_agent()` rejects
unassigned recipients, wrong scopes, and another agent's local context, then assembles the selected
items through `ContextAssembler`. It returns the shared objective reference and task version with a
content-versioned context snapshot.

An assigned agent can update only its declared top-level state fields while its execution is running.
Each patch is validated against both that field allowlist and the task JSON Schema, and it uses the
task's optimistic version. Concurrent agents therefore cannot silently overwrite a newer task
snapshot. Session context is read-only here; session writes remain under host authorization and the
separate `SessionManager` contract.

Agent records contain configuration version, execution ID, explicit dependencies, lifecycle status,
trace ID, and a result reference. Dependencies must form a directed acyclic graph and must complete
before a dependent agent can start. Failure blocks pending dependents. The coordinator stores no raw
agent output or private intermediate reasoning; a host may retain result content elsewhere and
provide a bounded reference.

## Consequences

- Hosts can distribute only the session, task, and agent-local context selected for a participant.
- Shared state updates are schema-checked and protected by per-task compare-and-swap versions.
- Execution dependencies and references are visible without exposing worker-private context.
- The host remains responsible for caller identity, session access, task orchestration, agent
  deployments, and result retention.
- SQLite is intended for local development. Distributed deployments should implement
  `CoordinationStore` with shared atomic version checks and their required tenant protections.

## Validation

Tests cover explicit audience checks, local context isolation, schema and field-level state
authorization, persistent snapshots, optimistic concurrency, dependency gating, and blocked
dependents after a failed agent.
