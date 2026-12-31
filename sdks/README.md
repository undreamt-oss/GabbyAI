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

# GabbyAI client SDKs

The TypeScript/Node.js, Go, and Rust HTTP and Server-Sent Events clients are generated from the
checked-in templates. Regenerate them from the repository root with:

```sh
python scripts/generate_client_sdks.py
```

Tagged project releases attach versioned TypeScript, Go, and Rust source archives to the GitHub
release. The clients are distributed as source archives and repository packages; they are not
separately published to npm, crates.io, or a Go module proxy.

For a repository checkout, install the packages from their directories. For a release, download and
extract the matching language archive, then use the extracted directory in the same way:

```sh
# TypeScript / Node.js
npm install /path/to/gabby/sdks/typescript # or the extracted TypeScript SDK directory

# Go: add a local replacement for the source archive or checkout
go mod edit -replace=github.com/undreamt-oss/gabby/sdks/go=/path/to/gabby/sdks/go
go mod edit -require=github.com/undreamt-oss/gabby/sdks/go@v0.0.0
```

For Rust, add the extracted crate as a path dependency:

```toml
[dependencies]
gabby-client = { path = "/path/to/gabby/sdks/rust" } # or the extracted Rust SDK directory
```

The examples below assume the corresponding package is available to the application through these
local source paths.

The language APIs are experimental in v0.1.x; their run and stream wire payloads follow the
[beta-supported HTTP contract](../docs/API_STABILITY.md). The clients target
`/health` and `/v1/agents/{agent_name}/greeting`, `/run`, and `/stream`, support bearer
authentication, and preserve the SSE idempotency and resume headers. Health checks use the service
endpoint for both named-agent and tenant-route clients and do not require bearer authentication. The
optional greeting is host display text; the clients do not retain conversation history. Pass context,
memory, metadata, and host context explicitly for each run. Use HTTPS outside loopback and read API
tokens from your deployment's secret store. Stream responses are accepted only when the service
returns the `text/event-stream` media type. Successful health, greeting, and run responses must use
the `application/json` media type; error responses retain their structured error handling.

The Python client exposes the same unauthenticated health check through `ahealth()` and `health()`;
both return a typed `HealthResult`.

## Choose a client by host environment

These packages call a Gabby service; they do not host the Python runtime. Choose the SDK used by the
trusted application that owns credentials and tenant mapping.

| SDK | Recommended fit | Native integration pattern | Important boundary |
|---|---|---|---|
| TypeScript / Node.js | A Node backend-for-frontend, web application server, or JavaScript tool host | Consume SSE with async iteration and cancel requests with `AbortSignal` | Keep service tokens in the trusted server, not browser-delivered code |
| Go | A backend service, worker, or operational integration | Propagate deadlines and shutdown through `context.Context`; configure the standard `http.Client` | The host chooses retry behavior and interprets structured errors |
| Rust | An async native service, CLI, or systems host | Configure `reqwest` transport and handle typed errors and async SSE events | This crate is not currently `no_std`, embedded, or WebAssembly compatible |

The host remains responsible for end-user authorization, tenant mapping, credential storage,
approvals, and retry policy. The clients do not enforce the Python runtime's tool policy.

The TypeScript, Go, and Rust clients support tenant-bound routes for run and stream requests. The
Python client supports the same operations. Use the authenticated tenant ID and route name issued by
the host; the SDK does not authenticate users or choose tenant identity. A configured model alias is
sent in the `X-Gabby-Model` header.

| Capability | Python | TypeScript | Go | Rust |
|---|---|---|---|---|
| Service health | Sync and async | Yes | Yes | Yes |
| Greeting for a named agent | Sync and async | Yes | Yes | Yes |
| Run and SSE stream | Sync and async | Yes | Yes | Yes |
| Tenant route and model alias | Yes | Yes | Yes | Yes |
| SSE resume headers | Yes | Yes | Yes | Yes |
| Configurable response limit | Yes | Yes | Yes | Yes |

## Limitations

- Greeting requests are not supported on tenant-bound routes.

## TypeScript / Node.js

```ts
import { GabbyClient } from "@undreamt-oss/gabby-client";

const client = new GabbyClient({
  baseUrl: "https://agents.example.com",
  agentName: "support-agent",
  bearerToken: process.env.GABBY_API_TOKEN,
  maxResponseBytes: 8 * 1024 * 1024,
});
const health = await client.health();
console.log(health.status);
const greeting = await client.greeting();
if (greeting) console.log(greeting); // display in the host application's chat UI
const result = await client.run({ input: "Triage this ticket", include_trace: false });
console.log(result.output);

const tenantClient = new GabbyClient({
  baseUrl: "https://agents.example.com",
  tenantId: "team-7",
  routeName: "support",
  modelAlias: "fast",
  bearerToken: process.env.GABBY_API_TOKEN,
});
const tenantResult = await tenantClient.run({ input: "Triage this ticket" });
console.log(tenantResult.output);

for await (const event of client.stream(
  { input: "Summarize this report" },
  { signal: AbortSignal.timeout(60_000) },
)) {
  if (event.type === "text_delta") process.stdout.write(String(event.data.text ?? ""));
}

// After a disconnect, reconnect with the same request and key, and the last event ID received.
for await (const event of client.stream(
  { input: "Summarize this report" },
  { idempotencyKey: "request-42", lastEventId: "17" },
)) {
  if (event.type === "text_delta") process.stdout.write(String(event.data.text ?? ""));
}
```

## Go

```go
client, err := gabby.New("https://agents.example.com", "support-agent")
if err != nil { panic(err) }
client.Token = os.Getenv("GABBY_API_TOKEN")
client.MaxResponseBytes = 8 << 20
health, err := client.Health(context.Background())
if err != nil { return err }
fmt.Println(health.Status)
greeting, err := client.Greeting(context.Background())
if err != nil { return err }
if greeting != nil { fmt.Println(*greeting) }
runCtx, cancelRun := context.WithTimeout(context.Background(), 30*time.Second)
result, err := client.Run(runCtx, gabby.Request{Input: "Triage this ticket"})
cancelRun()
if err != nil { return err }
fmt.Println(result.Output)

streamCtx, cancelStream := context.WithTimeout(context.Background(), 30*time.Second)
events, streamErrors, err := client.Stream(streamCtx,
	gabby.Request{Input: "Summarize this report"}, "request-42", "")
if err != nil { cancelStream(); return err }
var lastEventID string
for events != nil || streamErrors != nil {
	select {
	case event, ok := <-events:
		if !ok { events = nil; continue }
		lastEventID = event.ID
	case streamErr, ok := <-streamErrors:
		if !ok { streamErrors = nil; continue }
		if streamErr != nil {
			// Reconnect with the same request and key, and lastEventID.
			cancelStream()
			return streamErr
		}
	}
}
cancelStream()
resumeCtx, cancelResume := context.WithTimeout(context.Background(), 30*time.Second)
resumedEvents, resumedErrors, err := client.Stream(resumeCtx,
	gabby.Request{Input: "Summarize this report"}, "request-42", lastEventID)
if err != nil { cancelResume(); return err }
for resumedEvents != nil || resumedErrors != nil {
	select {
	case event, ok := <-resumedEvents:
		if !ok { resumedEvents = nil; continue }
		lastEventID = event.ID
	case streamErr, ok := <-resumedErrors:
		if !ok { resumedErrors = nil; continue }
		if streamErr != nil { cancelResume(); return streamErr }
	}
}
cancelResume()

tenantClient, err := gabby.NewForRoute("https://agents.example.com", "team-7", "support")
if err != nil { return err }
tenantClient.ModelAlias = "fast"
tenantClient.Token = os.Getenv("GABBY_API_TOKEN")
tenantResult, err := tenantClient.Run(context.Background(), gabby.Request{Input: "Triage this ticket"})
if err != nil { return err }
fmt.Println(tenantResult.Output)
```

## Rust

```rust
let http_client = reqwest::Client::builder()
    .timeout(std::time::Duration::from_secs(30))
    .build()?;
let client = gabby_client::Client::new("https://agents.example.com", "support-agent")?
    .with_http_client(http_client)
    .with_header("X-Request-ID", "request-42")?
    .with_max_response_bytes(8 * 1024 * 1024)?
    .with_bearer_token(std::env::var("GABBY_API_TOKEN")?);
let health = client.health().await?;
println!("{}", health.status);
if let Some(greeting) = client.greeting().await? {
    println!("{}", greeting);
}
let result = client.run(&gabby_client::RunRequest {
    input: "Triage this ticket".into(),
    ..Default::default()
}).await?;
println!("{}", result.output);

let mut last_event_id: Option<String> = None;
use futures_util::StreamExt;
let mut stream = client
    .stream(&gabby_client::RunRequest {
        input: "Summarize this report".into(),
        ..Default::default()
    }, Some("request-42"), None)
    .await?;
while let Some(event) = stream.next().await {
    let event = event?;
    last_event_id = event.event_id.clone();
}
let mut resumed = client
    .stream(&gabby_client::RunRequest {
        input: "Summarize this report".into(),
        ..Default::default()
    }, Some("request-42"), last_event_id.as_deref())
    .await?;
while let Some(event) = resumed.next().await {
    let _event = event?;
}

let tenant_client = gabby_client::Client::for_route(
    "https://agents.example.com", "team-7", "support"
)?.with_model_alias("fast")?.with_bearer_token(std::env::var("GABBY_API_TOKEN")?);
let tenant_result = tenant_client.run(&gabby_client::RunRequest {
    input: "Triage this ticket".into(),
    ..Default::default()
}).await?;
println!("{}", tenant_result.output);
```

Rust callers can pass a configured `reqwest::Client` with `with_http_client` to set their own
timeouts, proxy, TLS, and transport options. Add per-client headers with `with_header`; these are
sent on greeting, run, and stream requests. TypeScript and Go expose corresponding header and
`fetch`/`http.Client` configuration hooks.

Each SDK defaults to a 4 MiB response limit and lets callers raise it per client. The limit applies
to health, greeting, run, error, and total SSE response bodies; an oversized response returns a
typed limit error.

SSE clients yield the API's typed JSON event envelopes. Resume a disconnected stream by reusing the
same idempotency key and passing the last event ID received. The server's documented retention and
same-worker routing limits still apply. SDKs validate resume headers before sending a request:
idempotency keys must contain 1 to 128 visible ASCII characters, and event IDs must contain 1 to 20
ASCII digits and require an idempotency key.

Each client bounds an individual SSE event to 4 MiB and rejects malformed event payloads. A
stream error closes that stream; callers should use their language's error path before deciding
whether to reconnect. HTTP errors preserve GabbyAI's structured error type when available and also
surface plain-text `detail` messages from request-body limit responses. The generated Rust lockfile
is retained when the checked-in SDKs are regenerated.

Successful run responses are checked against GabbyAI's response schema: `output` and `trace_id` must
be strings, `metadata` must be an object when present, and `trace` must be an object or `null` when
present. Missing metadata defaults to an empty object, and missing trace defaults to `null`.
Greeting responses require a `greeting_message` field containing a string or `null`; malformed or
incomplete responses fail consistently across all three SDKs.

## Errors and reconnects

Clients preserve structured service errors in the language's normal error mechanism:

| Failure | Python | TypeScript | Go | Rust |
| --- | --- | --- | --- | --- |
| GabbyAI HTTP error | `GabbyAPIError` (`status_code`, `error_type`) | `GabbyError` (`statusCode`, `errorType`) | `*gabby.Error` (`StatusCode`, `ErrorType`) | `GabbyError::Http` |
| Response exceeds configured bound | `ValueError` | `GabbyResponseTooLargeError` | `*gabby.ResponseLimitError` | `GabbyError::ResponseTooLarge` |
| Transport or malformed response | underlying HTTP or validation exception | fetch, type, or JSON error | `error` from the HTTP client or decoder | `GabbyError` transport or schema variant |

An HTTP error is a response from the service; a transport error means the client did not receive a
valid response. None of the SDKs retries automatically. For a resumable stream, reconnect only when
the application intends to continue that request: reuse the exact request and idempotency key, and
supply the latest event ID. A new key starts a new run. Without an idempotency key, reconnecting
starts a new run rather than resuming the old stream.

## Python

The Python HTTP client ships in the `gabby-ai` package and supports both async and synchronous
applications. See the [Python client guide](../docs/CLIENT.md) for setup, lifecycle management,
tenant-bound routes, streaming, and reconnect examples.

## Validation

The SDKs are experimental in v0.1.0. CI verifies the TypeScript build and offline HTTP/SSE behavior
on Node.js 18, 20, 22, and 24; it tests the Go module with Go 1.22 and the Rust crate with stable
Rust. TypeScript and Rust dependencies are audited from their lockfiles, and CodeQL scans all three
SDK languages. To run these checks locally, see the [CI and release validation guide](../docs/CI.md).
