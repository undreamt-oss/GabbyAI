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

# ADR 0132: Optional Execution Checkpoints

- **Status:** Accepted
- **Date:** 2026-12-20
- **Decision owners:** GabbyAI maintainers

## Context

`Agent.run()` and `Agent.arun()` keep one execution's working state in the call and return an
`ExecutionResult`. Stream journals replay previously emitted events; they do not resume model or tool
work. Approval handlers are callbacks owned by the host and do not persist the pending request or
continuation state for another worker. Applications that need resumable work require an explicit
store, without making sessions or worker-local memory part of the runtime contract.

## Decision

Provide an optional `ExecutionManager` and `CheckpointStore` protocol in `src/gabby/execution.py`,
plus a `SQLiteCheckpointStore` reference adapter. Checkpoint records use bounded Pydantic models,
monotonic versions, and compare-and-swap writes. The manager records execution identity and status,
sanitized task references, progress, pause decisions, completed steps, bounded tool results or
references, configuration identity, and host recovery metadata.

Approval and escalation pauses are saved before the host releases a worker. A later worker loads the
record, records a decision, validates the same configuration version, and resumes coordination.
The manager does not recreate an `Agent`, provider, approval UI, or model/tool loop. The host remains
responsible for constructing a compatible worker and continuing from the recorded progress.

Before a side-effecting step, the host persists a claim with a stable idempotency key. A step left
running or uncertain cannot be claimed again automatically. The host must reconcile the external
effect, record its result if it completed, or explicitly authorize replay after establishing that
the downstream service honors the same idempotency key. This avoids an unsafe default retry while
recognizing that a local checkpoint cannot guarantee exactly-once external effects.

`CheckpointStore` remains distinct from `SessionStore` and `StreamJournal`. Their retention,
ownership, and recovery semantics differ. The host controls access to checkpoint data, task labels,
retention, tenant partitioning, and any encryption or backup. Checkpoints must not contain
credentials, raw prompts, or private intermediate reasoning.

## Consequences

- Long-running host workflows can persist progress and resume coordination on another worker.
- SQLite supports local development; remote deployments can implement the protocol with a shared
  store and its atomic version checks.
- A config-version mismatch, stale update, pending approval, or uncertain side effect stops recovery
  instead of silently proceeding.
- Existing stateless `Agent.run()` callers are unaffected unless they opt into this manager.
- This API is a lifecycle primitive, not a general workflow engine or durable agent worker.

## Validation

Tests cover persistence across manager instances, approval and escalation decisions, configuration
validation, optimistic concurrency, bounded records, and uncertain side-effect reconciliation.
