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

# ADR 0136: Host-scoped session and execution lifecycle tracing

## Status

Accepted

## Context

`Agent` can export structured runtime events through the optional `Tracer` interface, but host-side
session and checkpoint managers do not run inside an agent trace in every application. Hosts need a
way to correlate those lifecycle changes with a request or workflow without making persistence
depend on telemetry or exporting session content and checkpoint payloads.

## Decision

- Add a public `trace_scope()` context manager that supplies a host correlation ID and agent name
  through context-local state. Nested agent runs keep their own trace IDs and record the host ID as
  `parent_trace_id`.
- Let `SessionManager` and `ExecutionManager` accept an optional `Tracer`. When called inside an
  agent run, add lifecycle events to its returned trace; an injected tracer also exports them. A
  host scope supplies correlation for manager events outside an agent run.
- Include only lifecycle status, decision/reason enums, record versions, and counts. Do not export
  session or execution identifiers, user content, task text, references, idempotency keys, results,
  or recovery metadata.
- Bound each exporter call and fail open. A tracer error or timeout must not change the result of a
  persisted lifecycle operation.
- Keep manager tracing opt-in. Calls without a tracer or an active trace context do not emit events.

## Consequences

- Hosts can connect lifecycle events to agent traces by passing the same tracer to their managers
  and using `trace_scope()` for request-level work.
- Evaluation code can inspect manager events recorded during an agent run without relying on a
  separate telemetry backend.
- The library does not store or retain lifecycle telemetry, infer tenant identity, or change session
  and checkpoint persistence contracts.
- Hosts still own exporter configuration, access, retention, and downstream trace correlation.

## Validation

Tests cover manager event types, correlation IDs, safe event details, and nested agent parent trace
metadata. Existing persistence and runtime tracing tests continue to cover storage and exporter
behavior.
