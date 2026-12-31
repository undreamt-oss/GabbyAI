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

# Runtime integrations

GabbyAI can sit behind an orchestration framework through its stateless HTTP and SSE API. The
orchestrator selects and schedules work; GabbyAI applies the selected agent's tool policy, approvals,
sandbox rules, payload filters, and configured output/persona checks.

For a host-owned pipeline that coordinates multiple configured GabbyAI services, see the
[host-orchestrated pipeline guide](HOST_ORCHESTRATED_PIPELINES.md). The host owns workflow state and
stage decisions in that pattern. A service may also use the optional
[`create_multi_tenant_app()` router](MULTI_TENANT_ROUTING.md) to dispatch fixed tenant routes and
model aliases; this is not a workflow orchestrator or a resource-isolation boundary. Both patterns
are distinct from `AgentTool` parent/child composition within a run.

## MCP

Install `gabby-ai[mcp]`. Agent YAML can configure Streamable HTTP MCP servers. Use HTTPS
outside loopback, and explicitly allowlist every remote tool:

```yaml
mcp:
  servers:
    tickets:
      url: https://tools.example.com/mcp
      allow_tools: [get_ticket, search_tickets]
tools: [tickets_get_ticket, tickets_search_tickets]
policies:
  allowed_tools: [tickets_get_ticket, tickets_search_tickets]
  require_sandbox: false
```

Load MCP-enabled definitions through the asynchronous constructor so GabbyAI can discover each
allowlisted tool before freezing the agent's tool registry:

```python
import asyncio

from gabby import Agent, RunRequest


async def main() -> None:
    agent = await Agent.from_file_mcp("agent.yaml")
    try:
        result = await agent.arun(RunRequest(input="Look up ticket T-1042"))
        print(result.output)
    finally:
        await agent.aclose()


asyncio.run(main())
```

MCP tools are host-trusted network handlers, so the default `require_sandbox: true` policy rejects
them before discovery. Set `require_sandbox: false` explicitly only after reviewing the remote
server, its authentication, and the transport; this permits host tools, so allowlist only the
intended tools. HTTPS protects the connection, but the host must supply any MCP credentials.
MCP tool names are prefixed by the configured server name. Remote tools remain subject to the
agent's declared `tools`, `policies.allowed_tools`, schema checks, result bounds, approval settings,
and runtime deadlines. MCP transport errors fail the tool call. Server-provided descriptions and
schemas are untrusted input and should be reviewed before an agent is deployed.

The configured MCP server name prefixes discovered tools. In the YAML above, `get_ticket` becomes
`tickets_get_ticket`; both the top-level `tools` list and `policies.allowed_tools` must include the
prefixed name. Start with one read-only tool, validate the definition, and test the handler against
denied, malformed, oversized, and timed-out responses before granting additional tools. Keep bearer
credentials in the host's environment or secret provider; do not put them in YAML. When a server
requires authentication headers, pass a host-built `mcp_client_factory` to
`Agent.from_file_mcp()` so the credentials stay in host-owned code and configuration.

For a bearer-authenticated server, the host factory can supply headers to the MCP HTTP transport.
The factory is used for tool discovery and each tool invocation, so each client and session is
closed at the end of its operation:

```python
import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from gabby import Agent, RunRequest


@asynccontextmanager
async def authenticated_mcp_client(url: str) -> Any:
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {os.environ['TICKETS_MCP_TOKEN']}"},
        timeout=httpx.Timeout(30.0, read=300.0),
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (
            read_stream,
            write_stream,
            _,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                yield session


async def main() -> None:
    agent = await Agent.from_file_mcp(
        "agent.yaml",
        mcp_client_factory=authenticated_mcp_client,
    )
    try:
        result = await agent.arun(RunRequest(input="Look up ticket T-1042"))
        print(result.output)
    finally:
        await agent.aclose()


asyncio.run(main())
```

Set `TICKETS_MCP_TOKEN` through the host's secret manager before running the application. The YAML
still names the server URL and allowlisted tools, and must set `policies.require_sandbox: false`
after the server's trust boundary has been reviewed. The token is not part of the agent definition.

To expose the agent to MCP clients, set `mcp.expose: true` and provide `auth` or `token_verifier`
to `create_mcp_server(agent, ...)`. Set `trusted_transport=True` only when an external authenticated
boundary protects the server. The function returns an MCP Python SDK server exposing one
`run_agent(task)` tool. Run it with the SDK's Streamable HTTP or stdio transport. The operation calls
`Agent.arun()` and does not expose host Python handlers directly. The host owns starting and closing
the MCP server and the agent.

## AutoRAG knowledge retrieval

Install `gabby-ai[mcp]` and configure AutoRAG's model-free MCP server (called AutoRAG Lite upstream)
as a read-only Streamable HTTP service. The adapter calls only `autorag.search`; it returns ranked
chunks to GabbyAI's existing retrieval context, so the model configured for the GabbyAI agent remains
responsible for composing the answer. AutoRAG handles indexing, local document parsing, and connected
datasource access. Build or refresh the index before connecting a read-only server.

For a local AutoRAG server, use a tenant-specific configuration file and owner token:

```sh
AUTORAG_CONFIG=/srv/tenants/acme/autorag.json \
AUTORAG_MCP_TOKEN="$AUTORAG_MCP_TOKEN" \
npx -y @autorag/librarian --http --host 127.0.0.1 --port 8765
```

The HTTP server is read-only by default. Do not pass `--allow-write` to a retrieval-only instance.
The token above should come from a secret manager and must contain at least 32 characters.

```python
import os

from gabby import Agent, AutoRAGRetriever

retriever = AutoRAGRetriever(
    "http://127.0.0.1:8765/mcp",
    token=os.environ["AUTORAG_MCP_TOKEN"],
    scope="/srv/tenants/acme/docs",
)
agent = Agent.from_file("agent.yaml", retriever=retriever)
```

The endpoint must use HTTPS outside loopback, and the owner token must contain at least 32
printable non-space ASCII characters. Store it in the host's secret manager. Set `datasource_ids` to
restrict searches to configured AutoRAG connections; omit it to search all sources configured on
that AutoRAG server. `scope` can further restrict the search path. The adapter requests full chunk
text, maps AutoRAG's source into `Document.source`, carries method, score, and source metadata into
`Document.metadata`, and caps each returned document at 100,000 characters and each retrieval at 100
results. GabbyAI's knowledge context limits still apply after retrieval.

AutoRAG's HTTP owner token can access the complete configuration of its server. For tenant-bound
data, run a separately configured AutoRAG instance and index for each tenant, and inject the matching
`AutoRAGRetriever` into that tenant's agent. Do not share an endpoint or token across tenants when
their configured sources differ. The adapter does not infer tenant identity from query text or
model-controlled filters; non-empty per-query `filters` are rejected. This deployment shape requires
the host to manage AutoRAG processes, index refresh, credentials, and lifecycle.

See the [AutoRAG MCP server guide](https://github.com/Marker-Inc-Korea/AutoRAG/blob/main/docs/agents/mcp-server.md)
for installation, datasource configuration, and the current tool contract. AutoRAG owns supported
file formats and connected source implementations. Its current standalone requirements are macOS,
Linux, or Windows, at least 8 GB RAM, and Node.js 24 or newer (or Bun 1.2 or newer); individual
connected sources can have additional platform requirements. See the [AutoRAG installation guide](https://github.com/Marker-Inc-Korea/AutoRAG/blob/main/docs/guide/installation.md)
for current deployment prerequisites.

## OpenTelemetry and signed audit evidence

Install `gabby-ai[opentelemetry]` and configure an OTLP endpoint:

```python
tracer, provider = create_otlp_tracer(endpoint="https://otel.example.com/v1/traces")
agent = Agent.from_file("agent.yaml", tracer=tracer)
try:
    result = await agent.arun("Review this request")
finally:
    await agent.aclose()
    provider.shutdown()
```

Spans contain event kind, trace ID, agent name, and duration. They intentionally omit event details,
prompts, tool arguments, and model output. The host owns exporter/provider shutdown and credentials.

`SignedAuditExporter` writes JSONL records linked by SHA-256 hashes and signed with Ed25519. It
records successful tool-policy decisions, explicit policy denials, and persona-verifier outcomes,
without recording prompts, tool arguments, verifier details, or model output. Install
`gabby-ai[skill-signing]`; provide a protected 32-byte private key. It verifies a
pre-existing chain before appending. Anchor exported chain heads outside the process if you need to
detect full-file replacement. Call `exporter.close()` during host shutdown to release its
writer ownership. A single exporter must own a given audit path; a second active writer for the
same resolved path is rejected so concurrent processes cannot fork the hash chain.

For LF TRACE v0.2 Trust Records, install `gabby-ai[trace]` and configure
`LFTraceExporter(directory, claims=..., private_key=..., audit_exporter=...)`. Supply the signed
deployment claims (`subject`, `model`, `runtime`, `policy`, `data_class`, `build_provenance`, and
`appraisal`) from trusted deployment evidence. The exporter derives the tool-transcript hash from
observed policy outcomes and delegates signing/schema validation to `agentrust-trace`. Compose it
with OTel using `CompositeTracer(otel_tracer, trace_exporter)`.

TRACE v0.2 is a draft and its standard record has no persona-compliance claim. The companion GabbyAI
signed audit chain records persona-verifier outcomes and uses the trace ID to correlate with the
TRACE filename. A signed record proves who made a claim and that it has not changed; it does not
independently prove the model followed a persona, nor that the runtime is hardware-attested. Never
invent deployment claims to make schema validation pass.

## Orchestrator helpers

Install `gabby-ai[crewai]` for CrewAI. LangGraph needs no additional GabbyAI dependency:

```python
node = langgraph_node(gabby_client, input_key="task", output_key="review")
crew_tool = crewai_tool(gabby_client)
```

`langgraph_node` consumes a string state field and returns the result plus `gabby_trace_id` as a
state update. `crewai_tool` creates a CrewAI tool using the same remote client. Import
[`examples/n8n/gabby-http-node.json`](SOURCE_EXAMPLES.md#n8n-http-node-template) into n8n for a prefilled
HTTP Request node; it calls `POST /v1/agents/{agent_name}/run`. For SSE, set the node's URL to
`POST /v1/agents/{agent_name}/stream` and response format to text/event stream. Keep the service URL
and bearer token in n8n credentials/environment, not the workflow export. `GabbyClient.astream()`
provides typed SSE events for Python orchestrator nodes.

All adapters are thin HTTP clients: they do not pass orchestration state unless the caller maps it
into the request's explicit context or memory fields. The host remains responsible for
authentication, tenant selection, caller identity, and deciding which work is delegated to GabbyAI.
