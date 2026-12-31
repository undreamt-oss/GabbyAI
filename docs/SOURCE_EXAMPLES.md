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

# Example source files

These pages show the source for the examples referenced by the guides. The files remain maintained
in the repository; VitePress includes them here at build time so readers can inspect them without
leaving the documentation site.

## Domain agents

@include-source examples/domain_agents.py

## Agent composition

@include-source examples/agent_composition.py

## Planning revisions

@include-source examples/planning_revisions.py

## Approval audit

@include-source examples/approval_audit.py

## SQLite data agent

@include-source examples/sqlite_data_agent.py

## Sandboxed Python agent

@include-source examples/python_sandboxed_agent.py

## Hosted service

@include-source examples/hosted_service.py

## Hosted agent configuration

@include-source examples/hosted-agent.yaml

## Stateless SSE client

@include-source examples/stateless_sse_client.py

## Redis skill revocation

@include-source examples/redis_skill_revocation.py

## n8n HTTP node template

@include-source examples/n8n/gabby-http-node.json

## Host-orchestrated pipeline

@include-source examples/host_orchestrated_pipeline/orchestrator.py

### Nginx configuration

@include-source deploy/nginx.conf

## Starter bundles

The [starter bundle guide](STARTER_BUNDLES.md) covers editable source packs and the optional
signed release packages separately. Their manifests and skill instructions remain beside the
[source packs](https://github.com/undreamt-oss/gabby/tree/main/bundles) for review.
