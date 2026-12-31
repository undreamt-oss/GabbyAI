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

/** Generated lightweight client for Gabby's versioned HTTP and SSE API. */

export type JsonObject = Record<string, unknown>;
const DEFAULT_MAX_RESPONSE_BYTES = 4 * 1024 * 1024;

function utf8ByteLength(value: string): number {
  let byteLength = 0;
  for (let index = 0; index < value.length; index += 1) {
    const code = value.charCodeAt(index);
    if (code <= 0x7f) {
      byteLength += 1;
    } else if (code <= 0x7ff) {
      byteLength += 2;
    } else if (
      code >= 0xd800 && code <= 0xdbff &&
      index + 1 < value.length &&
      value.charCodeAt(index + 1) >= 0xdc00 &&
      value.charCodeAt(index + 1) <= 0xdfff
    ) {
      byteLength += 4;
      index += 1;
    } else {
      byteLength += 3;
    }
  }
  return byteLength;
}

export interface RunRequest {
  input: string;
  context?: JsonObject;
  memory?: JsonObject;
  metadata?: JsonObject;
  host_context?: JsonObject | null;
  include_trace?: boolean;
}

export interface RunResponse {
  output: string;
  metadata: JsonObject;
  trace_id: string;
  trace: JsonObject | null;
}

export interface HealthResponse {
  status: string;
}

export interface StreamEvent {
  type: string;
  data: JsonObject;
  event_id?: string;
}

function isJsonObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function requireJsonContentType(response: Response, endpoint: string): void {
  const contentType = response.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase();
  if (contentType === "application/json") return;
  try {
    const cancellation = response.body?.cancel();
    if (cancellation) void cancellation.catch(() => {});
  } catch {
    // Response cleanup after an invalid content type is best-effort.
  }
  throw new TypeError(`Gabby ${endpoint} endpoint did not return application/json`);
}

function parseRunResponse(value: unknown): RunResponse {
  if (!isJsonObject(value)) {
    throw new TypeError("Gabby run response did not match the public response schema");
  }
  const metadata = value.metadata === undefined ? {} : value.metadata;
  const trace = value.trace === undefined ? null : value.trace;
  if (
    typeof value.output !== "string" ||
    typeof value.trace_id !== "string" ||
    !isJsonObject(metadata) ||
    (trace !== null && !isJsonObject(trace))
  ) {
    throw new TypeError("Gabby run response did not match the public response schema");
  }
  return {
    output: value.output,
    metadata,
    trace_id: value.trace_id,
    trace,
  };
}

interface GabbyClientCommonOptions {
  baseUrl: string;
  bearerToken?: string;
  headers?: Record<string, string>;
  fetch?: typeof fetch;
  maxResponseBytes?: number;
}

export type GabbyClientOptions = GabbyClientCommonOptions & (
  | { agentName: string; tenantId?: never; routeName?: never; modelAlias?: never }
  | { agentName?: never; tenantId: string; routeName: string; modelAlias?: string }
);

export class GabbyError extends Error {
  constructor(
    public readonly statusCode: number,
    public readonly errorType: string,
    message: string,
  ) {
    super(`${errorType}: ${message}`);
    this.name = "GabbyError";
  }
}

export class GabbyResponseTooLargeError extends Error {
  constructor(public readonly maxBytes: number, public readonly responseKind: "HTTP" | "SSE") {
    super(`Gabby ${responseKind} response exceeded maxResponseBytes`);
    this.name = "GabbyResponseTooLargeError";
  }
}

function validateBaseUrl(value: string): URL {
  const url = new URL(value);
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (!new Set(["http:", "https:"]).has(url.protocol) || (url.protocol !== "https:" && !loopback)) {
    throw new TypeError("baseUrl must use HTTPS outside loopback");
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new TypeError("baseUrl must not contain credentials, a query, or a fragment");
  }
  return url;
}

export class GabbyClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: typeof fetch;
  private readonly headers: Record<string, string>;
  private readonly agentName?: string;
  private readonly tenantId?: string;
  private readonly routeName?: string;
  private readonly modelAlias?: string;
  private readonly maxResponseBytes: number;

  constructor(options: GabbyClientOptions) {
    const agentName = options.agentName;
    const hasAgent = typeof agentName === "string" && agentName.trim().length > 0;
    const hasTenantRoute = options.tenantId !== undefined || options.routeName !== undefined;
    if (hasAgent === hasTenantRoute) {
      throw new TypeError("provide agentName or both tenantId and routeName");
    }
    if (hasTenantRoute) {
      for (const [name, value] of [["tenantId", options.tenantId], ["routeName", options.routeName]] as const) {
        if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value)) {
          throw new TypeError(`${name} must be a URL-safe route identifier`);
        }
      }
    }
    if (options.modelAlias !== undefined &&
      (typeof options.modelAlias !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(options.modelAlias))) {
      throw new TypeError("modelAlias must be a URL-safe route identifier");
    }
    if (options.modelAlias !== undefined && !hasTenantRoute) {
      throw new TypeError("modelAlias requires tenantId and routeName");
    }
    const maxResponseBytes = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
    if (!Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 1) {
      throw new TypeError("maxResponseBytes must be a positive safe integer");
    }
    this.baseUrl = validateBaseUrl(options.baseUrl).toString().replace(/\/$/, "");
    this.maxResponseBytes = maxResponseBytes;
    this.fetchImpl = options.fetch ?? fetch;
    this.headers = { "content-type": "application/json", ...options.headers };
    if (options.modelAlias !== undefined && Object.keys(this.headers).some((name) => name.toLowerCase() === "x-gabby-model")) {
      throw new TypeError("set modelAlias or X-Gabby-Model in headers, not both");
    }
    if (options.bearerToken) this.headers.authorization = `Bearer ${options.bearerToken}`;
    if (hasAgent) this.agentName = agentName;
    if (hasTenantRoute) {
      this.tenantId = options.tenantId;
      this.routeName = options.routeName;
      this.modelAlias = options.modelAlias;
    }
  }

  private endpoint(action: "greeting" | "run" | "stream"): string {
    if (this.tenantId !== undefined && this.routeName !== undefined) {
      return `${this.baseUrl}/v1/tenants/${this.tenantId}/routes/${this.routeName}/${action}`;
    }
    return `${this.baseUrl}/v1/agents/${encodeURIComponent(this.agentName!)}/${action}`;
  }

  private requestHeaders(accept?: string): Record<string, string> {
    const headers = { ...this.headers };
    if (this.modelAlias !== undefined) headers["X-Gabby-Model"] = this.modelAlias;
    if (accept !== undefined) headers.accept = accept;
    return headers;
  }

  async health(signal?: AbortSignal): Promise<HealthResponse> {
    const response = await this.fetchImpl(`${this.baseUrl}/health`, {
      method: "GET",
      headers: { accept: "application/json" },
      signal,
    });
    if (!response.ok) throw await this.toError(response);
    requireJsonContentType(response, "health");
    const value: unknown = await this.responseJson(response);
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new TypeError("Gabby health response did not match the public response schema");
    }
    const status = (value as Record<string, unknown>).status;
    if (status !== "ok") {
      throw new TypeError("Gabby health response did not match the public response schema");
    }
    return { status };
  }

  async greeting(signal?: AbortSignal): Promise<string | null> {
    if (this.tenantId !== undefined) {
      throw new TypeError("greeting is only available for named-agent routes");
    }
    const response = await this.fetchImpl(this.endpoint("greeting"), {
      method: "GET",
      headers: this.requestHeaders(),
      signal,
    });
    if (!response.ok) throw await this.toError(response);
    requireJsonContentType(response, "greeting");
    const value: unknown = await this.responseJson(response);
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new TypeError("Gabby greeting response did not match the public response schema");
    }
    const greeting = (value as Record<string, unknown>).greeting_message;
    if (typeof greeting !== "string" && greeting !== null) {
      throw new TypeError("Gabby greeting response did not match the public response schema");
    }
    return greeting;
  }

  async run(request: RunRequest, signal?: AbortSignal): Promise<RunResponse> {
    const response = await this.fetchImpl(this.endpoint("run"), {
      method: "POST",
      headers: this.requestHeaders(),
      body: JSON.stringify(request),
      signal,
    });
    if (!response.ok) throw await this.toError(response);
    requireJsonContentType(response, "run");
    return parseRunResponse(await this.responseJson(response));
  }

  async *stream(
    request: RunRequest,
    options: { signal?: AbortSignal; idempotencyKey?: string; lastEventId?: string } = {},
  ): AsyncGenerator<StreamEvent> {
    if (options.idempotencyKey !== undefined && (
      typeof options.idempotencyKey !== "string" ||
      options.idempotencyKey.length < 1 ||
      options.idempotencyKey.length > 128 ||
      /[^\x21-\x7e]/.test(options.idempotencyKey)
    )) {
      throw new TypeError("idempotencyKey must contain 1 to 128 visible ASCII characters");
    }
    if (options.lastEventId !== undefined && (
      options.idempotencyKey === undefined ||
      typeof options.lastEventId !== "string" ||
      !/^[0-9]{1,20}$/.test(options.lastEventId)
    )) {
      throw new TypeError("lastEventId requires a valid idempotencyKey and numeric event ID");
    }
    const headers = this.requestHeaders("text/event-stream");
    if (options.idempotencyKey !== undefined) headers["Idempotency-Key"] = options.idempotencyKey;
    if (options.lastEventId !== undefined) headers["Last-Event-ID"] = options.lastEventId;
    const response = await this.fetchImpl(this.endpoint("stream"), {
      method: "POST",
      headers,
      body: JSON.stringify(request),
      signal: options.signal,
    });
    if (!response.ok) throw await this.toError(response);
    const contentType = response.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase();
    if (contentType !== "text/event-stream") {
      try {
        const cancellation = response.body?.cancel();
        if (cancellation) void cancellation.catch(() => {});
      } catch {
        // Response cleanup after an invalid content type is best-effort.
      }
      throw new TypeError("Gabby stream endpoint did not return text/event-stream");
    }
    if (!response.body) throw new Error("Gabby returned an empty SSE body");
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let buffer = "";
    let bufferBytes = 0;
    let responseBytes = 0;
    let pendingCarriageReturn = false;
    let completed = false;

    const append = (text: string): void => {
      if (!text) return;
      const additionalBytes = utf8ByteLength(text);
      if (bufferBytes + additionalBytes > this.maxResponseBytes) {
        throw new GabbyResponseTooLargeError(this.maxResponseBytes, "SSE");
      }
      buffer += text;
      bufferBytes += additionalBytes;
    };

    const completeEvent = (): StreamEvent | undefined => {
      const block = buffer.slice(0, -2);
      buffer = "";
      bufferBytes = 0;
      return parseSseBlock(block);
    };

    function* consumeText(text: string, final = false): Generator<StreamEvent> {
      let segmentStart = 0;
      for (let index = 0; index < text.length; index += 1) {
        const character = text[index];
        if (pendingCarriageReturn) {
          append("\n");
          pendingCarriageReturn = false;
          if (buffer.endsWith("\n\n")) {
            const event = completeEvent();
            if (event) yield event;
          }
          if (character === "\n") {
            segmentStart = index + 1;
            continue;
          }
        }
        if (character === "\r") {
          append(text.slice(segmentStart, index));
          pendingCarriageReturn = true;
          segmentStart = index + 1;
        } else if (character === "\n") {
          append(text.slice(segmentStart, index));
          append("\n");
          segmentStart = index + 1;
          if (buffer.endsWith("\n\n")) {
            const event = completeEvent();
            if (event) yield event;
          }
        }
      }
      append(text.slice(segmentStart));
      if (final && pendingCarriageReturn) {
        append("\n");
        pendingCarriageReturn = false;
        if (buffer.endsWith("\n\n")) {
          const event = completeEvent();
          if (event) yield event;
        }
      }
    }

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          completed = true;
          break;
        }
        responseBytes += value.byteLength;
        if (responseBytes > this.maxResponseBytes) {
          throw new GabbyResponseTooLargeError(this.maxResponseBytes, "SSE");
        }
        yield* consumeText(decoder.decode(value, { stream: true }));
      }
      yield* consumeText(decoder.decode(), true);
      const finalEvent = parseSseBlock(buffer);
      if (finalEvent) yield finalEvent;
    } finally {
      if (!completed) {
        try {
          await reader.cancel();
        } catch {
          // Closing a caller-aborted stream is best-effort.
        }
      }
      reader.releaseLock();
    }
  }

  private async toError(response: Response): Promise<GabbyError> {
    try {
      const text = await this.readResponseText(response, "HTTP");
      const body: unknown = JSON.parse(text);
      const envelope = typeof body === "object" && body !== null ? body as Record<string, unknown> : {};
      const detail = envelope.detail;
      const fields = typeof detail === "object" && detail !== null ? detail as Record<string, unknown> : envelope;
      return new GabbyError(
        response.status,
        typeof fields.error_type === "string" ? fields.error_type : "HTTPError",
        typeof fields.error === "string" ? fields.error :
          typeof detail === "string" ? detail : response.statusText,
      );
    } catch (error) {
      if (error instanceof GabbyResponseTooLargeError) throw error;
      return new GabbyError(response.status, "HTTPError", response.statusText);
    }
  }

  private async responseJson(response: Response): Promise<unknown> {
    return JSON.parse(await this.readResponseText(response, "HTTP"));
  }

  private async readResponseText(response: Response, responseKind: "HTTP" | "SSE"): Promise<string> {
    if (!response.body) return "";
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let totalBytes = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        totalBytes += value.byteLength;
        if (totalBytes > this.maxResponseBytes) {
          throw new GabbyResponseTooLargeError(this.maxResponseBytes, responseKind);
        }
        chunks.push(value);
      }
    } catch (error) {
      try {
        await reader.cancel();
      } catch {
        // Response cleanup after a read failure is best-effort.
      }
      throw error;
    } finally {
      reader.releaseLock();
    }
    const bytes = new Uint8Array(totalBytes);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  }
}

function parseSseBlock(block: string): StreamEvent | undefined {
  const data: string[] = [];
  let eventId: string | undefined;
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const separator = line.indexOf(":");
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? "" : line.slice(separator + 1).replace(/^ /, "");
    if (field === "data") data.push(value);
    if (field === "id") eventId = value;
  }
  if (!data.length) return undefined;
  const event: unknown = JSON.parse(data.join("\n"));
  if (
    typeof event !== "object" || event === null || Array.isArray(event) ||
    typeof (event as Record<string, unknown>).type !== "string" ||
    typeof (event as Record<string, unknown>).data !== "object" ||
    (event as Record<string, unknown>).data === null ||
    Array.isArray((event as Record<string, unknown>).data)
  ) {
    throw new TypeError("Gabby SSE event did not match the public event schema");
  }
  const parsed = event as StreamEvent;
  if (eventId !== undefined) parsed.event_id = eventId;
  return parsed;
}
