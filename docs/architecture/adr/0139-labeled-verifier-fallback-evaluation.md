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

# ADR 0139: Labeled verifier fallback evaluation

- Status: Accepted
- Date: 2026-12-22

## Context

Evaluation reports measured how often a verifier fallback response was applied, but datasets could
not state whether a fallback was expected for a case. The rate described behavior without checking
whether operational verifier failures correctly selected or avoided fallback.

## Decision

Add the optional JSONL and programmatic `EvaluationCase.expected_fallback_applied` boolean. Compare
the label with the presence of a `verification_fallback` event in the returned execution trace.
Expose true-positive, false-positive, false-negative, true-negative, detection, false-positive, and
false-negative metrics under `verification_metrics.fallback`.

Cases whose run raises before returning a trace remain unobserved and do not enter the confusion
matrix denominators. The existing observed fallback rate remains available. The evaluator does not
infer fallback behavior from response text or exception messages.

## Compatibility

The field is optional and defaults to `None`, preserving existing datasets and result behavior.
Malformed non-boolean labels are rejected by the existing evaluation dataset validation path. No
runtime verification or fallback behavior changes.

## Validation

Tests cover JSONL loading, boolean validation, true and false labels, all confusion outcomes, and
runs without an observed trace. See `tests/test_evaluation.py` and the evaluation section of the
[user guide](../../README_GUIDE.md).
