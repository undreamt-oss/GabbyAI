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

# Python HTTP client

`GabbyClient` lets another Python application call a local or hosted GabbyAI service using the
versioned stateless API. The client does not store conversation history. Each call supplies its own
task and optional caller-owned `context`, `memory`, and `metadata`.

The async interface is the primary interface:

```python
import asyncio

from gabby import GabbyClient


async def main() -> None:
    async with GabbyClient(
        "https://agents.example.com", "researcher", bearer_token="read-from-your-secret-store"
    ) as client:
        health = await client.ahealth()
        print(health.status)
        greeting = await client.agreeting()
        if greeting:
            print(greeting)  # display in the host application's chat UI

        result = await client.arun(
            "Summarize the latest report",
            context={"project": "northstar"},
            memory={"preferred_format": "brief"},
            include_trace=False,
        )
        print(result.output, result.trace_id)

        async for event in client.astream("Find supporting evidence"):
            if event.type == "text_delta":
                print(event.data.get("text", ""), end="", flush=True)


asyncio.run(main())
```

Synchronous applications can use `health()`, `greeting()`, `run()`, and `stream()` with the same
connection. `ahealth()` and `health()` check the service-wide `/health` endpoint and return a
`HealthResult`; this request does not require an agent route or send the configured bearer token.
`agreeting()` and `greeting()` return the optional configured host-display text, or `None` when it is
unset. The greeting is fetched from `GET /v1/agents/{agent_name}/greeting` and is never inserted
into the model prompt or run response. A client must use either the async or sync interface
consistently and must be closed with `aclose()` or `close()`;
both context-manager forms handle cleanup. Clients may provide a bearer token or custom auth headers
for host-specific authentication integrations. The default response limit is 4 MiB and can be
configured with `max_response_bytes`.

For a tenant-bound route with several models, pass `tenant_id`, `route_name`, and a configured
`model_alias` instead of `agent_name`. The client sends `X-Gabby-Model` on run and stream requests;
`clone()` keeps the same route and alias. See the [multi-tenant routing guide](MULTI_TENANT_ROUTING.md)
for the server configuration and authorization contract.

Remote service URLs must use HTTPS. Plain HTTP is accepted only for loopback development services.
`GabbyClient.agreeting()` fetches the optional greeting from the single-agent
`/v1/agents/{agent_name}/greeting` route. Run and stream calls follow the service's
`/v1/agents/{agent_name}/run` and `/stream` contracts, or the tenant-bound
`/v1/tenants/{tenant_id}/routes/{route_name}/run` and `/stream` contracts. The client does not
automatically retry requests. For a stream that must survive network interruptions, pass a unique
`idempotency_key` to `astream()` or `stream()`. Every yielded `StreamEvent` carries an `event_id`;
after interruption, call the stream method again with the same request and key plus the
last received `event_id` as `last_event_id`. The service resumes the same transient run while its
bounded in-process journal is retained. Resumption requires routing to the same process; it does not
survive process restarts or service-side retention expiry. Without an idempotency key, a disconnected
stream is cancelled as before. The client leaves retry timing and policy to the caller.
HTTP failures are exposed as `GabbyAPIError` with a status code and the service's sanitized error
type. Successful health, greeting, and run responses must use `application/json`; stream responses
must use `text/event-stream`. Stream events arrive as `StreamEvent` objects; an `error` event is
yielded to the caller as part of the stream.

See the [v0.1.x API stability policy](API_STABILITY.md) for the client and wire contract, and
[API serving](ARCHITECTURE.md#deployment) for server-side authentication and deployment boundaries.
