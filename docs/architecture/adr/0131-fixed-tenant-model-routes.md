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

# ADR 0131: Fixed tenant routes with selectable model variants

- **Status:** Proposed for maintainer review
- **Date:** 2026-12-06
- **Decision owners:** GabbyAI maintainers

## Context

ADR 0005 established one tenant and one agent per service instance because authentication alone
does not isolate retrievers, secrets, tools, traces, and sandboxes. The single-agent `create_app()`
and CLI remain useful. Some embedded hosts also need several fixed routes and model choices in one
process without allowing a request body or model output to define the agent or its permissions.

## Decision

- Add an optional `create_multi_tenant_app()` factory. A host registers `TenantRoute` entries that
  bind a tenant ID and route name to one or more constructed `Agent` instances.
- Require a host-injected authenticator to return a verified `Principal.tenant_id` matching the
  route. Preserve route-specific scopes, bounded request bodies, sanitized errors, and stream
  behavior from the existing single-agent API.
- Select a model by a bounded `X-Gabby-Model` alias. A multi-model route without a default requires
  an explicit alias. Unknown aliases fail; the runtime does not automatically retry or run another
  model after a failure, because a run may have side effects.
- Require every model variant on one route to share the resolved agent contract except model
  configuration. Require a distinct `Agent` instance for every tenant/route/model binding.
- Share process-level execution and request-admission limits across bindings. Support an optional
  lower per-tenant execution and request-admission limit shared across that tenant's bindings. Keep
  stream state separate per binding; optional SQLite journal files use stable binding-specific
  names.
- Extend `GabbyClient` with tenant route and model alias options while preserving its existing
  single-agent constructor and request contract.

## Consequences

The routing boundary restricts which configured agent/model a verified tenant can call and can
bound each tenant's share of one process's request and execution capacity. It does not provision
tenants or isolate the host's tool handlers, retrievers, credentials, storage, tracing, or sandbox
engine. Hosts must configure and review those resources per tenant, and use separate deployments
when process isolation or distributed quotas are required. `create_app()` and `gabby serve`
continue to expose the original single-agent behavior. The optional router extends ADR 0005's
deployment choice without changing its warning that authentication alone is not data isolation.
