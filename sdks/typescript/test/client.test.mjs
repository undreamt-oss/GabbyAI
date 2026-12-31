// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//      https://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.
//
// Copyright 2026-present Gabby Contributors.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { GabbyClient } from "../dist/index.js";

const wireContract = JSON.parse(
  readFileSync(new URL("../../fixtures/wire-contract.json", import.meta.url), "utf8"),
);

test("matches the shared cross-language request, response, and SSE fixture", async () => {
  const requests = [];
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    fetch: async (_url, init) => {
      requests.push(init);
      if (init.headers.accept === "text/event-stream") {
        return new Response(wireContract.sse_block, {
          headers: { "content-type": "text/event-stream" },
        });
      }
      return Response.json(wireContract.run_response);
    },
  });

  assert.deepEqual(await client.run(wireContract.run_request), wireContract.run_response);
  const events = [];
  for await (const event of client.stream(wireContract.run_request)) events.push(event);
  assert.deepEqual(events, [{
    type: "text_delta",
    data: { text: "Ticket 42" },
    event_id: "7",
  }]);
  assert.deepEqual(JSON.parse(requests[0].body), wireContract.run_request);
  assert.deepEqual(JSON.parse(requests[1].body), wireContract.run_request);
});

test("checks service health without requiring an agent route or bearer token", async () => {
  let request;
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    tenantId: "team-7",
    routeName: "support",
    bearerToken: "test-token",
    fetch: async (url, init) => {
      request = { url: String(url), init };
      return Response.json({ status: "ok" });
    },
  });

  assert.deepEqual(await client.health(), { status: "ok" });
  assert.equal(request.url, "http://127.0.0.1:8000/health");
  assert.equal(request.init.method, "GET");
  assert.equal(new Headers(request.init.headers).has("authorization"), false);
});

test("greets and runs against the versioned API with bearer auth", async () => {
  const requests = [];
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    bearerToken: "test-token",
    fetch: async (url, init) => {
      requests.push({ url: String(url), init });
      if (String(url).endsWith("/greeting")) {
        return Response.json({ greeting_message: "Hello" });
      }
      return Response.json({ output: "Done", metadata: {}, trace_id: "trace-1", trace: null });
    },
  });

  assert.equal(await client.greeting(), "Hello");
  assert.equal((await client.run({ input: "work" })).output, "Done");
  assert.equal(requests[0].url, "http://127.0.0.1:8000/v1/agents/support-agent/greeting");
  assert.equal(requests[1].url, "http://127.0.0.1:8000/v1/agents/support-agent/run");
  assert.equal(requests[1].init.headers.authorization, "Bearer test-token");
  assert.deepEqual(JSON.parse(requests[1].init.body), { input: "work" });
});

test("uses the configured tenant route and model alias for run and stream", async () => {
  const requests = [];
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000/prefix",
    tenantId: "team-7",
    routeName: "support",
    modelAlias: "fast",
    bearerToken: "test-token",
    fetch: async (url, init) => {
      requests.push({ url: String(url), init });
      if (init.headers.accept === "text/event-stream") {
        return new Response('id: 7\ndata: {"type":"text_delta","data":{"text":"hi"}}\n\n', {
          headers: { "content-type": "text/event-stream" },
        });
      }
      return Response.json({ output: "Done", metadata: {}, trace_id: "trace-1", trace: null });
    },
  });

  assert.equal((await client.run({ input: "work" })).output, "Done");
  const events = [];
  for await (const event of client.stream({ input: "work" })) events.push(event);

  assert.deepEqual(requests.map(({ url }) => url), [
    "http://127.0.0.1:8000/prefix/v1/tenants/team-7/routes/support/run",
    "http://127.0.0.1:8000/prefix/v1/tenants/team-7/routes/support/stream",
  ]);
  for (const { init } of requests) {
    assert.equal(init.headers.authorization, "Bearer test-token");
    assert.equal(init.headers["X-Gabby-Model"], "fast");
  }
  assert.deepEqual(events, [{ type: "text_delta", data: { text: "hi" }, event_id: "7" }]);
});

test("rejects greeting responses outside the public schema", async () => {
  for (const greeting of [{}, { greeting_message: 42 }, []]) {
    const client = new GabbyClient({
      baseUrl: "http://127.0.0.1:8000",
      agentName: "support-agent",
      fetch: async () => Response.json(greeting),
    });

    await assert.rejects(client.greeting(), {
      name: "TypeError",
      message: "Gabby greeting response did not match the public response schema",
    });
  }
});

test("bounds HTTP and SSE response bodies with a configurable limit", async () => {
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    maxResponseBytes: 8,
    fetch: async () => Response.json({ status: "ok" }),
  });
  await assert.rejects(client.health(), {
    name: "GabbyResponseTooLargeError",
    message: "Gabby HTTP response exceeded maxResponseBytes",
  });
  assert.throws(() => new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    maxResponseBytes: 0,
  }), { message: "maxResponseBytes must be a positive safe integer" });

  const streamClient = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    maxResponseBytes: 8,
    fetch: async () => new Response("data: {\"type\":\"text_delta\"}\n\n", {
      headers: { "content-type": "text/event-stream" },
    }),
  });
  const consume = async () => {
    for await (const _event of streamClient.stream({ input: "work" })) {
      // Consume until the response limit is reached.
    }
  };
  await assert.rejects(consume(), {
    name: "GabbyResponseTooLargeError",
    message: "Gabby SSE response exceeded maxResponseBytes",
  });
});

test("rejects successful run responses outside the public schema", async () => {
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    fetch: async () => Response.json({
      output: "Done",
      metadata: [],
      trace_id: "trace-1",
      trace: null,
    }),
  });

  await assert.rejects(client.run({ input: "work" }), {
    name: "TypeError",
    message: "Gabby run response did not match the public response schema",
  });
});

test("rejects successful JSON responses with a non-JSON content type", async () => {
  for (const [endpoint, invoke] of [
    ["health", (client) => client.health()],
    ["greeting", (client) => client.greeting()],
    ["run", (client) => client.run({ input: "work" })],
  ]) {
    const client = new GabbyClient({
      baseUrl: "http://127.0.0.1:8000",
      agentName: "support-agent",
      fetch: async () => new Response("<html>unexpected response</html>", {
        headers: { "content-type": "text/html" },
      }),
    });

    await assert.rejects(invoke(client), {
      name: "TypeError",
      message: `Gabby ${endpoint} endpoint did not return application/json`,
    });
  }
});

test("defaults omitted run metadata and trace fields", async () => {
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    fetch: async () => Response.json({ output: "Done", trace_id: "trace-1" }),
  });

  assert.deepEqual(await client.run({ input: "work" }), {
    output: "Done",
    metadata: {},
    trace_id: "trace-1",
    trace: null,
  });
});

test("streams typed events with resume headers", async () => {
  let request;
  const client = new GabbyClient({
    baseUrl: "http://localhost:8000",
    agentName: "support-agent",
    fetch: async (_url, init) => {
      request = init;
      return new Response(
        'id: event-7\ndata: {"type":"text_delta","data":{"text":"hello"}}\n\n',
        { headers: { "content-type": "text/event-stream" } },
      );
    },
  });

  const events = [];
  for await (const event of client.stream(
    { input: "work" },
    { idempotencyKey: "run-1", lastEventId: "6" },
  )) {
    events.push(event);
  }

  assert.equal(request.headers["Idempotency-Key"], "run-1");
  assert.equal(request.headers["Last-Event-ID"], "6");
  assert.deepEqual(events, [{ type: "text_delta", data: { text: "hello" }, event_id: "event-7" }]);
});

test("validates SSE resume headers before making a request", async () => {
  let requests = 0;
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    fetch: async () => {
      requests += 1;
      return new Response("", { headers: { "content-type": "text/event-stream" } });
    },
  });
  const invalidOptions = [
    { idempotencyKey: "" },
    { idempotencyKey: "bad key" },
    { idempotencyKey: "x".repeat(129) },
    { lastEventId: "1" },
    { idempotencyKey: "run-1", lastEventId: "event-1" },
    { idempotencyKey: "run-1", lastEventId: "1".repeat(21) },
  ];
  for (const options of invalidOptions) {
    const consume = async () => {
      for await (const _event of client.stream({ input: "work" }, options)) {
        // Invalid resume options must fail before any request is made.
      }
    };
    await assert.rejects(consume(), { name: "TypeError" });
  }
  assert.equal(requests, 0);
});

test("rejects successful stream responses with the wrong content type", async () => {
  let cancellationStarted = false;
  const body = new ReadableStream({
    cancel() {
      cancellationStarted = true;
      return Promise.reject(new Error("body cancellation failed"));
    },
  });
  const client = new GabbyClient({
    baseUrl: "http://127.0.0.1:8000",
    agentName: "support-agent",
    fetch: async () => new Response(body, { headers: { "content-type": "application/json" } }),
  });
  const consume = async () => {
    for await (const _event of client.stream({ input: "work" })) {
      // The stream must fail before interpreting a non-SSE body.
    }
  };
  await assert.rejects(consume(), {
    name: "TypeError",
    message: "Gabby stream endpoint did not return text/event-stream",
  });
  assert.equal(cancellationStarted, true);
});
