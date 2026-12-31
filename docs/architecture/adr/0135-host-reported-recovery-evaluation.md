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

# ADR 0135: Host-Reported Recovery Evaluation Outcomes

- **Status:** Proposed
- **Date:** 2026-12-20
- **Decision owners:** GabbyAI maintainers

## Context

`ExecutionManager` coordinates durable checkpoints, while the host owns workflow reconstruction,
worker scheduling, and continuation after resume. The bounded JSONL evaluator runs an
`EvaluationAgent` and observes the returned `ExecutionTrace`; it does not invoke or control a host's
checkpoint workflow. Counting an ordinary successful agent response as successful recovery would
therefore overstate recovery behavior.

## Decision

Recovery evaluation uses terminal outcomes supplied by the host workflow. After a recovery attempt
completes or fails, the host may add an `execution_recovery` event to the returned trace with a
boolean `succeeded` field. `ExecutionManager` does not emit this event automatically because it
cannot determine whether the host completed the resumed workflow.

An evaluation case may set the optional boolean `expected_recovery_success` to require a matching
observed outcome. A missing event or an execution that raises before returning a trace fails that
expectation and remains unobserved in the aggregate metrics. The report counts successful and failed
observed outcomes across evaluation runs; its success rate is successful outcomes divided by all
observed outcomes. If a trace contains multiple valid terminal outcomes, the final boolean outcome is
used for that run. Malformed or absent outcome values are ignored.

## Consequences

- Hosts retain ownership of recovery orchestration and decide when a workflow is terminal.
- Evaluation reports do not claim success or failure when no terminal outcome was observed.
- Existing evaluation callers and traces need no migration; recovery checks apply only when the new
  optional expectation is supplied, and aggregate recovery metrics report unobserved runs.

## Validation

Evaluation tests cover successful and failed outcomes, mismatched expectations, absent events,
execution errors without traces, and aggregate success-rate denominators. The host integration
fixture also covers rejected approval, configuration-version mismatch, and resume attempts made
before an approval is resolved or with a stale checkpoint version. It records each terminal recovery
outcome after the checkpoint lifecycle events in the same agent trace and verifies failed resume
attempts leave checkpoint state unchanged. The fixture runs against both in-memory and SQLite
checkpoint stores and uses a new manager and store instance after the checkpoint is written. See
the [evaluation guide](../../README_GUIDE.md) for the dataset field and trace event convention.
