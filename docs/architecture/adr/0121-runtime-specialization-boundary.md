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

# ADR 0121: Runtime specialization boundary

- Status: accepted
- Date: 2026-11-10

## Decision

The host defines an agent's role and response style through instructions, skills, and optional
user-scoped context. GabbyAI carries this configuration into model requests and applies runtime
policies to tool access and execution. Optional output and persona verifiers can reject responses
that fail configured checks. The model generates the response; GabbyAI does not train models, modify
model weights, or load model adapters.

## Rationale

Agent behavior is configured explicitly, while capabilities and execution controls are enforced by
the runtime. This gives hosts a clear way to shape model behavior and govern what an agent can do
without claiming control over model weights or deterministic response generation.
