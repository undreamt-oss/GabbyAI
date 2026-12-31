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

# ADR 0134: Configurable Verifier Failure Recovery

- **Status:** Proposed
- **Date:** 2026-12-20
- **Decision owners:** GabbyAI maintainers

## Context

ADR 0010 defines typed verifier results, rejects malformed results, and defaults enabled
verification to fail closed. Some hosts need a bounded way to handle verifier service failures while
keeping ordinary negative verdicts and deterministic output requirements distinct from operational
errors.

## Decision

Keep fail-closed behavior as the default. Hosts may set `verification.failure_mode` to `fail_open`
for operational verifier failures (exceptions, timeouts, and invalid return values), or configure a
bounded `verification.fallback_response`. A valid `passed=False` result remains a rejection; a
configured fallback may replace that response after active output schemas, deterministic persona
constraints, and common personal-data and secret checks pass. `fail_open` alone does not override a
negative verdict.

Recovery is allowed when only the configured verification-stage deadline expires and the overall
run deadline still has time remaining. Once the overall deadline expires, fail-open and static
fallback recovery are rejected. The runtime does not extend either deadline. Trace events record
failure, rejection, and fallback decisions without recording the fallback body. Sanitized runtime
errors retain verifier exceptions as their cause for host-side diagnosis.

## Consequences

The verifier protocol and `VerificationResult` type remain unchanged. Malformed values remain
operational failures and are never interpreted as successful results. ADR 0010's default fail-closed
behavior and typed-result requirement remain in force; its unconditional rejection behavior is
superseded only when a host explicitly configures fail-open or a validated fallback. A valid negative
verdict still fails the run unless a configured fallback passes deterministic validation.

## Compatibility and evidence

The new settings are optional and require Tier 2 verification. Configuration and runtime tests cover
default fail-closed behavior, fail-open on stage failure, negative verdict handling, fallback
validation, and recovery rejection after the overall deadline. See [ADR 0010](0010-typed-verifier-contract.md)
for the typed verifier API.
