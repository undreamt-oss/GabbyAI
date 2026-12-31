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

# Multi-tenant model routing

`create_multi_tenant_app()` serves several named routes in one ASGI process. A route belongs to one
tenant and can offer several host-configured model aliases. A request selects an alias with
`X-Gabby-Model`; the alias picks a constructed agent whose model provider and model ID are fixed by
the host. The request body cannot supply a model, agent, tenant, provider URL, tool, or policy.
See [ADR 0131](architecture/adr/0131-fixed-tenant-model-routes.md) for the routing decision.

```python
from gabby import Agent, AgentDefinition, JWTBearerAuthenticator
from gabby import TenantRoute, create_multi_tenant_app


def support_agent(model_id: str) -> Agent:
    return Agent(
        AgentDefinition(
            name="support",
            model={"provider": "openai_compatible", "model": model_id},
            instructions="Answer support questions using approved capabilities.",
            tools=[],
            policies={"allowed_tools": [], "max_steps": 2},
        )
    )


authenticator = JWTBearerAuthenticator(
    issuer="https://identity.example.com/",
    audience="gabby-api",
    jwks_url="https://identity.example.com/.well-known/jwks.json",
)

app = create_multi_tenant_app(
    [
        TenantRoute(
            tenant_id="acme",
            name="support",
            models={
                "fast": support_agent("fast-model-id"),
                "detailed": support_agent("detailed-model-id"),
            },
            run_scopes=("support:run",),
            stream_scopes=("support:stream",),
        ),
        # Add other named routes or tenants with their own Agent instances.
    ],
    authenticator=authenticator,
    max_concurrent_runs=32,
    max_concurrent_runs_per_tenant=4,
)
```

Call `POST /v1/tenants/acme/routes/support/run` or `/stream` with a bearer token and
`X-Gabby-Model: fast` or `detailed`. The authenticator must return a `Principal` whose verified
`tenant_id` matches the path. A missing tenant claim, wrong tenant, or missing route scope is
rejected before execution. The single-agent `create_app()` endpoints remain available separately.
If the route has one model, the alias can be omitted. A route with several models requires a header
unless it sets `default_model`. Unknown aliases fail instead of falling back to another model.

Python callers can select a route and model without constructing URLs themselves:

```python
from gabby import GabbyClient

async with GabbyClient(
    "https://agents.example.com",
    tenant_id="acme",
    route_name="support",
    model_alias="fast",
    bearer_token=token_from_your_secret_store,
) as client:
    result = await client.arun("Where is my order?")
```

All route/model bindings share the process-level execution and request-admission caps set by
`max_concurrent_runs`. Set `max_concurrent_runs_per_tenant` to give each tenant a lower shared cap
across its routes and model variants; it defaults to the process limit. Both limits apply before
request buffering, including resumable-stream requests, and return HTTP 429 when full. Each binding
has its own request limits and resumable stream state. The app optionally accepts
`stream_journal_directory` to create a separate stable SQLite journal file for each
tenant/route/model binding. Without it, resume state stays in the serving process. A resumed stream
must use the same route, model alias, request, bearer identity, and idempotency key. Model variants
on one route must have the same resolved instructions, tools, skills, policies, and other agent
settings; only their model configuration may differ. This prevents a model switch from changing
the route's granted capabilities.

This is an embedded routing boundary, not a tenant provisioning service. The host still owns tenant
registration, credential and token issuance, distributed quotas, provider credentials, data
partitioning, and deployment isolation. Give each binding a distinct `Agent` instance and
tenant-scoped tools, retrievers, and storage. Per-tenant and process limits apply only within one
process; apply a gateway or host-level quota across workers and separate deployments.
