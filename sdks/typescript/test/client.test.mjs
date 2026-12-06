import assert from "node:assert/strict";
import test from "node:test";
import { GabbyClient } from "../dist/index.js";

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
    { idempotencyKey: "run-1", lastEventId: "event-6" },
  )) {
    events.push(event);
  }

  assert.equal(request.headers["Idempotency-Key"], "run-1");
  assert.equal(request.headers["Last-Event-ID"], "event-6");
  assert.deepEqual(events, [{ type: "text_delta", data: { text: "hello" }, event_id: "event-7" }]);
});
