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

//! Generated lightweight HTTP and SSE client for Gabby's versioned API.

use futures_util::StreamExt;
use reqwest::{header, Client as HttpClient, Response, Url};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use thiserror::Error;

const DEFAULT_MAX_RESPONSE_BYTES: usize = 4 * 1024 * 1024;

#[derive(Debug, Clone, Serialize, Default)]
pub struct RunRequest {
    pub input: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub context: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub memory: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub metadata: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub host_context: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub include_trace: Option<bool>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct RunResponse {
    pub output: String,
    #[serde(default)]
    pub metadata: Value,
    pub trace_id: String,
    pub trace: Option<Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct HealthResponse {
    pub status: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct StreamEvent {
    #[serde(rename = "type")]
    pub event_type: String,
    #[serde(default)]
    pub data: Value,
    pub event_id: Option<String>,
}

#[derive(Debug, Error)]
pub enum GabbyError {
    #[error("invalid base URL: {0}")]
    InvalidUrl(String),
    #[error("invalid tenant route: {0}")]
    InvalidRoute(String),
    #[error("invalid request header: {0}")]
    InvalidHeader(String),
    #[error("max_response_bytes must be a positive integer")]
    InvalidResponseLimit,
    #[error("Gabby stream endpoint did not return text/event-stream")]
    StreamContentType,
    #[error("Gabby {0} endpoint did not return application/json")]
    JsonContentType(&'static str),
    #[error("invalid SSE resume headers: {0}")]
    InvalidResumeHeaders(&'static str),
    #[error("greeting is only available for named-agent routes")]
    UnsupportedRouteOperation,
    #[error("{error_type}: {message} (HTTP {status})")]
    Http {
        status: u16,
        error_type: String,
        message: String,
    },
    #[error(transparent)]
    Transport(#[from] reqwest::Error),
    #[error("invalid SSE event: {0}")]
    Sse(#[from] serde_json::Error),
    #[error("invalid SSE event encoding: {0}")]
    SseUtf8(#[from] std::str::Utf8Error),
    #[error("Gabby SSE event did not match the public event schema")]
    SseSchema,
    #[error("Gabby health response did not match the public response schema")]
    HealthSchema,
    #[error("Gabby run response did not match the public response schema")]
    RunSchema,
    #[error("Gabby greeting response did not match the public response schema")]
    GreetingSchema,
    #[error("Gabby {kind} response exceeded max_response_bytes ({max_bytes} bytes)")]
    ResponseTooLarge {
        max_bytes: usize,
        kind: &'static str,
    },
    #[error("invalid JSON response: {0}")]
    Json(serde_json::Error),
}

#[derive(Clone)]
pub struct Client {
    http: HttpClient,
    base_url: Url,
    target: ClientTarget,
    headers: header::HeaderMap,
    model_alias: Option<String>,
    bearer_token: Option<String>,
    max_response_bytes: usize,
}

#[derive(Clone)]
enum ClientTarget {
    Agent(String),
    TenantRoute {
        tenant_id: String,
        route_name: String,
    },
}

impl Client {
    pub fn new(base_url: &str, agent_name: impl Into<String>) -> Result<Self, GabbyError> {
        let url = Url::parse(base_url).map_err(|err| GabbyError::InvalidUrl(err.to_string()))?;
        let host = url.host_str().unwrap_or_default();
        let loopback = matches!(host, "localhost" | "127.0.0.1" | "::1");
        if !(url.scheme() == "https" || (url.scheme() == "http" && loopback))
            || url.username() != ""
            || url.password().is_some()
            || url.query().is_some()
            || url.fragment().is_some()
        {
            return Err(GabbyError::InvalidUrl(
                "use HTTPS outside loopback and omit credentials, query, and fragment".into(),
            ));
        }
        let agent_name = agent_name.into();
        if agent_name.trim().is_empty() {
            return Err(GabbyError::InvalidUrl(
                "agent name must not be empty".into(),
            ));
        }
        Ok(Self {
            http: HttpClient::new(),
            base_url: url,
            target: ClientTarget::Agent(agent_name),
            headers: header::HeaderMap::new(),
            model_alias: None,
            bearer_token: None,
            max_response_bytes: DEFAULT_MAX_RESPONSE_BYTES,
        })
    }

    /// Create a client for a tenant-bound route.
    pub fn for_route(
        base_url: &str,
        tenant_id: impl Into<String>,
        route_name: impl Into<String>,
    ) -> Result<Self, GabbyError> {
        let mut client = Self::new(base_url, "tenant-route")?;
        let tenant_id = tenant_id.into();
        let route_name = route_name.into();
        validate_route_identifier("tenant ID", &tenant_id)?;
        validate_route_identifier("route name", &route_name)?;
        client.target = ClientTarget::TenantRoute {
            tenant_id,
            route_name,
        };
        Ok(client)
    }

    /// Select a model alias configured for this tenant-bound route.
    pub fn with_model_alias(mut self, model_alias: impl Into<String>) -> Result<Self, GabbyError> {
        let model_alias = model_alias.into();
        validate_route_identifier("model alias", &model_alias)?;
        if !matches!(&self.target, ClientTarget::TenantRoute { .. }) {
            return Err(GabbyError::InvalidRoute(
                "model alias requires a tenant-bound route".into(),
            ));
        }
        if self.headers.contains_key("x-gabby-model") {
            return Err(GabbyError::InvalidHeader(
                "set a model alias or X-Gabby-Model header, not both".into(),
            ));
        }
        self.model_alias = Some(model_alias);
        Ok(self)
    }

    /// Add a header to greeting, run, and stream requests.
    ///
    /// Bearer tokens and configured model aliases take precedence over matching headers.
    pub fn with_header(mut self, name: &str, value: &str) -> Result<Self, GabbyError> {
        let name = header::HeaderName::from_bytes(name.as_bytes())
            .map_err(|error| GabbyError::InvalidHeader(error.to_string()))?;
        let value = header::HeaderValue::from_bytes(value.as_bytes())
            .map_err(|error| GabbyError::InvalidHeader(error.to_string()))?;
        if name == "x-gabby-model" && self.model_alias.is_some() {
            return Err(GabbyError::InvalidHeader(
                "set a model alias or X-Gabby-Model header, not both".into(),
            ));
        }
        self.headers.insert(name, value);
        Ok(self)
    }

    pub fn with_bearer_token(mut self, token: impl Into<String>) -> Self {
        self.bearer_token = Some(token.into());
        self
    }

    /// Bound HTTP and SSE response bodies. The default is 4 MiB; zero is invalid.
    pub fn with_max_response_bytes(mut self, max_bytes: usize) -> Result<Self, GabbyError> {
        if max_bytes == 0 {
            return Err(GabbyError::InvalidResponseLimit);
        }
        self.max_response_bytes = max_bytes;
        Ok(self)
    }

    /// Use a configured `reqwest::Client` for timeouts, proxies, TLS, or custom transport settings.
    pub fn with_http_client(mut self, http: reqwest::Client) -> Self {
        self.http = http;
        self
    }

    pub async fn health(&self) -> Result<HealthResponse, GabbyError> {
        let response = self.http.get(self.health_endpoint()).send().await?;
        if !response.status().is_success() {
            return Err(decode_error(response, self.max_response_bytes).await);
        }
        validate_json_content_type(&response, "health")?;
        let bytes = read_bounded_response(response, self.max_response_bytes).await?;
        let health: HealthResponse = serde_json::from_slice(&bytes).map_err(GabbyError::Json)?;
        if health.status != "ok" {
            return Err(GabbyError::HealthSchema);
        }
        Ok(health)
    }

    fn health_endpoint(&self) -> Url {
        let mut url = self.base_url.clone();
        {
            let mut segments = url.path_segments_mut().expect("HTTP URL is hierarchical");
            segments.pop_if_empty();
            segments.push("health");
        }
        url
    }

    fn endpoint(&self, action: &str) -> Url {
        let mut url = self.base_url.clone();
        {
            let mut segments = url.path_segments_mut().expect("HTTP URL is hierarchical");
            segments.pop_if_empty();
            match &self.target {
                ClientTarget::Agent(agent_name) => {
                    segments
                        .push("v1")
                        .push("agents")
                        .push(agent_name)
                        .push(action);
                }
                ClientTarget::TenantRoute {
                    tenant_id,
                    route_name,
                } => {
                    segments
                        .push("v1")
                        .push("tenants")
                        .push(tenant_id)
                        .push("routes")
                        .push(route_name)
                        .push(action);
                }
            }
        }
        url
    }

    fn request(&self, action: &str, body: &RunRequest) -> reqwest::RequestBuilder {
        let mut request = self
            .http
            .post(self.endpoint(action))
            .headers(self.headers.clone())
            .json(body);
        if let Some(model_alias) = &self.model_alias {
            request = request.header("X-Gabby-Model", model_alias);
        }
        match &self.bearer_token {
            Some(token) => request.bearer_auth(token),
            None => request,
        }
    }

    pub async fn greeting(&self) -> Result<Option<String>, GabbyError> {
        if matches!(&self.target, ClientTarget::TenantRoute { .. }) {
            return Err(GabbyError::UnsupportedRouteOperation);
        }
        let request = self
            .http
            .get(self.endpoint("greeting"))
            .headers(self.headers.clone());
        let response = match &self.bearer_token {
            Some(token) => request.bearer_auth(token).send().await?,
            None => request.send().await?,
        };
        if !response.status().is_success() {
            return Err(decode_error(response, self.max_response_bytes).await);
        }
        validate_json_content_type(&response, "greeting")?;
        let bytes = read_bounded_response(response, self.max_response_bytes).await?;
        decode_greeting_response(serde_json::from_slice(&bytes).map_err(GabbyError::Json)?)
    }

    pub async fn run(&self, body: &RunRequest) -> Result<RunResponse, GabbyError> {
        let response = self.request("run", body).send().await?;
        if !response.status().is_success() {
            return Err(decode_error(response, self.max_response_bytes).await);
        }
        validate_json_content_type(&response, "run")?;
        let bytes = read_bounded_response(response, self.max_response_bytes).await?;
        decode_run_response(serde_json::from_slice(&bytes).map_err(GabbyError::Json)?)
    }

    pub async fn stream(
        &self,
        body: &RunRequest,
        idempotency_key: Option<&str>,
        last_event_id: Option<&str>,
    ) -> Result<impl futures_util::Stream<Item = Result<StreamEvent, GabbyError>>, GabbyError> {
        validate_resume_headers(idempotency_key, last_event_id)?;
        let mut request = self
            .request("stream", body)
            .header(header::ACCEPT, "text/event-stream");
        if let Some(key) = idempotency_key {
            request = request.header("Idempotency-Key", key);
        }
        if let Some(id) = last_event_id {
            request = request.header("Last-Event-ID", id);
        }
        let response = request.send().await?;
        if !response.status().is_success() {
            return Err(decode_error(response, self.max_response_bytes).await);
        }
        if !is_event_stream_content_type(
            response
                .headers()
                .get(header::CONTENT_TYPE)
                .and_then(|value| value.to_str().ok()),
        ) {
            return Err(GabbyError::StreamContentType);
        }
        Ok(parse_sse(response, self.max_response_bytes))
    }
}

fn is_event_stream_content_type(value: Option<&str>) -> bool {
    value
        .and_then(|value| value.split(';').next())
        .is_some_and(|media_type| media_type.trim().eq_ignore_ascii_case("text/event-stream"))
}

fn validate_json_content_type(
    response: &Response,
    endpoint: &'static str,
) -> Result<(), GabbyError> {
    let value = response
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok());
    if is_json_content_type(value) {
        Ok(())
    } else {
        Err(GabbyError::JsonContentType(endpoint))
    }
}

fn is_json_content_type(value: Option<&str>) -> bool {
    value
        .and_then(|value| value.split(';').next())
        .is_some_and(|media_type| media_type.trim().eq_ignore_ascii_case("application/json"))
}

fn validate_resume_headers(
    idempotency_key: Option<&str>,
    last_event_id: Option<&str>,
) -> Result<(), GabbyError> {
    if let Some(key) = idempotency_key {
        if key.is_empty()
            || key.len() > 128
            || !key.bytes().all(|byte| (0x21..=0x7e).contains(&byte))
        {
            return Err(GabbyError::InvalidResumeHeaders(
                "idempotency key must contain 1 to 128 visible ASCII characters",
            ));
        }
    }
    if let Some(event_id) = last_event_id {
        if idempotency_key.is_none()
            || event_id.is_empty()
            || event_id.len() > 20
            || !event_id.bytes().all(|byte| byte.is_ascii_digit())
        {
            return Err(GabbyError::InvalidResumeHeaders(
                "last event ID requires a valid idempotency key and numeric event ID",
            ));
        }
    }
    Ok(())
}

fn validate_route_identifier(name: &str, value: &str) -> Result<(), GabbyError> {
    let valid = !value.is_empty()
        && value.len() <= 64
        && value.as_bytes()[0].is_ascii_alphanumeric()
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'));
    if !valid {
        return Err(GabbyError::InvalidRoute(format!(
            "{name} must be a URL-safe route identifier"
        )));
    }
    Ok(())
}

fn decode_run_response(value: Value) -> Result<RunResponse, GabbyError> {
    let object = value.as_object().ok_or(GabbyError::RunSchema)?;
    let output = object
        .get("output")
        .and_then(Value::as_str)
        .ok_or(GabbyError::RunSchema)?
        .to_owned();
    let trace_id = object
        .get("trace_id")
        .and_then(Value::as_str)
        .ok_or(GabbyError::RunSchema)?
        .to_owned();
    let metadata = match object.get("metadata") {
        None => Value::Object(serde_json::Map::new()),
        Some(value) if value.is_object() => value.clone(),
        _ => return Err(GabbyError::RunSchema),
    };
    let trace = match object.get("trace") {
        None | Some(Value::Null) => None,
        Some(value) if value.is_object() => Some(value.clone()),
        _ => return Err(GabbyError::RunSchema),
    };
    Ok(RunResponse {
        output,
        metadata,
        trace_id,
        trace,
    })
}

fn decode_greeting_response(value: Value) -> Result<Option<String>, GabbyError> {
    let object = value.as_object().ok_or(GabbyError::GreetingSchema)?;
    match object.get("greeting_message") {
        Some(Value::String(greeting)) => Ok(Some(greeting.clone())),
        Some(Value::Null) => Ok(None),
        _ => Err(GabbyError::GreetingSchema),
    }
}

async fn read_bounded_response(
    mut response: Response,
    max_bytes: usize,
) -> Result<Vec<u8>, GabbyError> {
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await? {
        check_response_size(body.len(), chunk.len(), max_bytes, "HTTP")?;
        body.extend_from_slice(&chunk);
    }
    Ok(body)
}

fn check_response_size(
    current_bytes: usize,
    additional_bytes: usize,
    max_bytes: usize,
    kind: &'static str,
) -> Result<(), GabbyError> {
    if current_bytes.saturating_add(additional_bytes) > max_bytes {
        return Err(GabbyError::ResponseTooLarge { max_bytes, kind });
    }
    Ok(())
}

async fn decode_error(response: Response, max_bytes: usize) -> GabbyError {
    let status = response.status();
    let bytes = match read_bounded_response(response, max_bytes).await {
        Ok(bytes) => bytes,
        Err(error) => return error,
    };
    let value = serde_json::from_slice::<Value>(&bytes).unwrap_or(Value::Null);
    let detail = value.get("detail").unwrap_or(&value);
    GabbyError::Http {
        status: status.as_u16(),
        error_type: detail
            .get("error_type")
            .and_then(Value::as_str)
            .unwrap_or("HTTPError")
            .into(),
        message: detail
            .get("error")
            .and_then(Value::as_str)
            .or_else(|| detail.as_str())
            .unwrap_or(status.canonical_reason().unwrap_or("request failed"))
            .into(),
    }
}

fn parse_sse(
    response: Response,
    max_bytes: usize,
) -> impl futures_util::Stream<Item = Result<StreamEvent, GabbyError>> {
    async_stream::try_stream! {
        let mut source = response.bytes_stream();
        let mut buffer = Vec::<u8>::new();
        let mut total_bytes = 0usize;
        while let Some(chunk) = source.next().await {
            let chunk = chunk?;
            check_response_size(total_bytes, chunk.len(), max_bytes, "SSE")?;
            total_bytes += chunk.len();
            buffer.extend_from_slice(&chunk);
            while let Some((boundary, delimiter_len)) = sse_boundary(&buffer) {
                check_response_size(0, boundary + delimiter_len, max_bytes, "SSE")?;
                let block = buffer.drain(..boundary + delimiter_len).collect::<Vec<_>>();
                if let Some(event) = parse_sse_block(&block)? { yield event; }
            }
            check_response_size(0, buffer.len(), max_bytes, "SSE")?;
        }
        if !buffer.is_empty() {
            check_response_size(0, buffer.len(), max_bytes, "SSE")?;
            if let Some(event) = parse_sse_block(&buffer)? { yield event; }
        }
    }
}

fn sse_boundary(buffer: &[u8]) -> Option<(usize, usize)> {
    let lf = buffer
        .windows(2)
        .position(|pair| pair == b"\n\n")
        .map(|index| (index, 2));
    let crlf = buffer
        .windows(4)
        .position(|pair| pair == b"\r\n\r\n")
        .map(|index| (index, 4));
    match (lf, crlf) {
        (Some(left), Some(right)) => Some(if left.0 < right.0 { left } else { right }),
        (Some(value), None) | (None, Some(value)) => Some(value),
        (None, None) => None,
    }
}

fn parse_sse_block(block: &[u8]) -> Result<Option<StreamEvent>, GabbyError> {
    let text = std::str::from_utf8(block)?;
    let mut data = Vec::new();
    let mut id = None;
    for line in text.lines() {
        if line.is_empty() || line.starts_with(':') {
            continue;
        }
        let (field, value) = line.split_once(':').unwrap_or((line, ""));
        let value = value.strip_prefix(' ').unwrap_or(value);
        match field {
            "data" => data.push(value),
            "id" => id = Some(value.to_owned()),
            _ => {}
        }
    }
    if data.is_empty() {
        return Ok(None);
    }
    let mut event: StreamEvent = serde_json::from_str(&data.join("\n"))?;
    if event.event_type.is_empty() || !event.data.is_object() {
        return Err(GabbyError::SseSchema);
    }
    if event.event_id.is_none() {
        event.event_id = id;
    }
    Ok(Some(event))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_cross_language_wire_contract_matches_public_types() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../testdata/wire-contract.json"
        ))
        .expect("shared wire fixture is valid JSON");
        let request = RunRequest {
            input: fixture["run_request"]["input"]
                .as_str()
                .expect("fixture input is a string")
                .to_owned(),
            context: Some(fixture["run_request"]["context"].clone()),
            memory: Some(fixture["run_request"]["memory"].clone()),
            metadata: Some(fixture["run_request"]["metadata"].clone()),
            host_context: Some(fixture["run_request"]["host_context"].clone()),
            include_trace: fixture["run_request"]["include_trace"].as_bool(),
        };

        assert_eq!(
            serde_json::to_value(request).expect("request serializes"),
            fixture["run_request"]
        );
        let response = decode_run_response(fixture["run_response"].clone())
            .expect("shared run response matches the public schema");
        assert_eq!(response.output, "Ticket 42 is ready for review.");
        assert_eq!(response.metadata["category"], "support");
        assert_eq!(response.trace_id, "trace-42");
        let trace = response.trace.as_ref().expect("trace exists");
        assert_eq!(trace["trace_id"], "trace-42");
        assert_eq!(trace["events"][0]["kind"], "model_response");

        let sse_block = fixture["sse_block"].as_str().expect("SSE fixture is a string");
        let event = parse_sse_block(sse_block.as_bytes())
            .expect("shared SSE block parses")
            .expect("shared SSE block contains data");
        assert_eq!(event.event_type, "text_delta");
        assert_eq!(event.data["text"], "Ticket 42");
        assert_eq!(event.event_id.as_deref(), Some("7"));
    }

    #[test]
    fn health_uses_public_service_route() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("build async test runtime");
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind test listener");
        let address = listener.local_addr().expect("read listener address");
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().expect("accept health request");
            let mut request = BufReader::new(stream);
            let mut line = String::new();
            request.read_line(&mut line).expect("read request line");
            assert_eq!(line.trim(), "GET /prefix/health HTTP/1.1");
            let mut authorization = false;
            let mut configured_transport = false;
            loop {
                line.clear();
                request.read_line(&mut line).expect("read request headers");
                if line == "\r\n" || line.is_empty() {
                    break;
                }
                authorization |= line.to_ascii_lowercase().starts_with("authorization:");
                if line.to_ascii_lowercase().starts_with("x-sdk-transport:") {
                    assert_eq!(line.trim(), "x-sdk-transport: configured");
                    configured_transport = true;
                }
            }
            assert!(!authorization, "health must not send bearer credentials");
            assert!(configured_transport, "configured HTTP client must be used");
            request
                .get_mut()
                .write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 15\r\nConnection: close\r\n\r\n{\"status\":\"ok\"}",
                )
                .expect("write health response");
        });

        let client = Client::for_route(&format!("http://{address}/prefix"), "team-7", "support")
            .expect("create tenant client")
            .with_bearer_token("test-token");
        let mut headers = header::HeaderMap::new();
        headers.insert(
            "x-sdk-transport",
            header::HeaderValue::from_static("configured"),
        );
        let http = HttpClient::builder()
            .default_headers(headers)
            .build()
            .expect("build configured HTTP client");
        let client = client.with_http_client(http);
        let health = runtime
            .block_on(client.health())
            .expect("health request succeeds");
        assert_eq!(health.status, "ok");
        server.join().expect("health server thread completes");
    }

    #[test]
    fn health_response_respects_configured_size_limit() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("build async test runtime");
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind test listener");
        let address = listener.local_addr().expect("read listener address");
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().expect("accept health request");
            let mut request = BufReader::new(stream);
            let mut line = String::new();
            loop {
                line.clear();
                request.read_line(&mut line).expect("read request");
                if line == "\r\n" || line.is_empty() {
                    break;
                }
            }
            request
                .get_mut()
                .write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 15\r\nConnection: close\r\n\r\n{\"status\":\"ok\"}",
                )
                .expect("write health response");
        });

        let client = Client::new(&format!("http://{address}"), "agent")
            .expect("create client")
            .with_max_response_bytes(8)
            .expect("set response limit");
        let error = runtime
            .block_on(client.health())
            .expect_err("oversized health response is rejected");
        assert!(matches!(
            error,
            GabbyError::ResponseTooLarge {
                max_bytes: 8,
                kind: "HTTP"
            }
        ));
        server.join().expect("health server thread completes");
    }

    #[test]
    fn successful_json_endpoints_reject_non_json_content_types() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("build async test runtime");
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind test listener");
        let address = listener.local_addr().expect("read listener address");
        let server = std::thread::spawn(move || {
            for expected_path in [
                "/health",
                "/v1/agents/agent/greeting",
                "/v1/agents/agent/run",
            ] {
                let (stream, _) = listener.accept().expect("accept API request");
                let mut request = BufReader::new(stream);
                let mut line = String::new();
                request.read_line(&mut line).expect("read request line");
                assert!(line.contains(expected_path), "unexpected request: {line}");
                loop {
                    line.clear();
                    request.read_line(&mut line).expect("read request headers");
                    if line == "\r\n" || line.is_empty() {
                        break;
                    }
                }
                request
                    .get_mut()
                    .write_all(
                        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 8\r\nConnection: close\r\n\r\nnot json",
                    )
                    .expect("write invalid media type response");
            }
        });

        let client = Client::new(&format!("http://{address}"), "agent").expect("create client");
        assert!(matches!(
            runtime.block_on(client.health()),
            Err(GabbyError::JsonContentType("health"))
        ));
        assert!(matches!(
            runtime.block_on(client.greeting()),
            Err(GabbyError::JsonContentType("greeting"))
        ));
        assert!(matches!(
            runtime.block_on(client.run(&RunRequest {
                input: "work".into(),
                ..Default::default()
            })),
            Err(GabbyError::JsonContentType("run"))
        ));
        server.join().expect("test server thread completes");
    }

    #[test]
    fn parses_api_sse_envelope_and_event_id() {
        let event = parse_sse_block(
            b"id: event-7\ndata: {\"type\":\"text_delta\",\"data\":{\"text\":\"hello\"}}\n\n",
        )
        .expect("valid event")
        .expect("event payload");

        assert_eq!(event.event_type, "text_delta");
        assert_eq!(event.data["text"], "hello");
        assert_eq!(event.event_id.as_deref(), Some("event-7"));
    }

    #[test]
    fn rejects_sse_envelopes_outside_public_schema() {
        let error =
            parse_sse_block(b"data: {\"type\":\"\",\"data\":{}}\n\n").expect_err("empty type");
        assert!(matches!(error, GabbyError::SseSchema));
    }

    #[test]
    fn validates_run_response_schema() {
        let result = decode_run_response(serde_json::json!({
            "output": "Done",
            "metadata": {},
            "trace_id": "trace-1",
            "trace": null,
        }))
        .expect("valid response");
        assert_eq!(result.output, "Done");
        assert_eq!(result.trace_id, "trace-1");
        assert!(result.metadata.is_object());
        assert!(result.trace.is_none());

        let result = decode_run_response(serde_json::json!({
            "output": "Done",
            "trace_id": "trace-1",
        }))
        .expect("omitted optional fields");
        assert_eq!(result.metadata, serde_json::json!({}));
        assert!(result.trace.is_none());

        for invalid in [
            serde_json::json!({"output": "Done"}),
            serde_json::json!({
                "output": "Done",
                "metadata": [],
                "trace_id": "trace-1",
                "trace": null,
            }),
            serde_json::json!({
                "output": "Done",
                "metadata": {},
                "trace_id": "trace-1",
                "trace": [],
            }),
        ] {
            assert!(matches!(
                decode_run_response(invalid),
                Err(GabbyError::RunSchema)
            ));
        }
    }

    #[test]
    fn validates_greeting_response_schema() {
        assert_eq!(
            decode_greeting_response(serde_json::json!({"greeting_message": "Hello"}))
                .expect("valid greeting"),
            Some("Hello".into())
        );
        assert_eq!(
            decode_greeting_response(serde_json::json!({"greeting_message": null}))
                .expect("null greeting"),
            None
        );
        for invalid in [
            serde_json::json!({}),
            serde_json::json!({"greeting_message": 42}),
            serde_json::json!([]),
            serde_json::json!(null),
        ] {
            assert!(matches!(
                decode_greeting_response(invalid),
                Err(GabbyError::GreetingSchema)
            ));
        }
    }

    #[test]
    fn custom_headers_are_applied_to_api_requests() {
        let client = Client::new("http://127.0.0.1:8000", "support-agent")
            .expect("create client")
            .with_header("X-Request-ID", "request-7")
            .expect("set custom header")
            .with_bearer_token("test-token");
        let request = client
            .request(
                "run",
                &RunRequest {
                    input: "hello".into(),
                    ..Default::default()
                },
            )
            .build()
            .expect("build run request");
        assert_eq!(request.headers()["x-request-id"], "request-7");
        assert_eq!(
            request.headers()[header::AUTHORIZATION],
            "Bearer test-token"
        );
    }

    #[test]
    fn tenant_route_uses_configured_route_and_model_alias() {
        let client = Client::for_route("https://agents.example.com/prefix", "team-7", "support")
            .expect("create tenant client")
            .with_model_alias("fast")
            .expect("set model alias")
            .with_bearer_token("test-token");
        let request = client
            .request(
                "run",
                &RunRequest {
                    input: "work".into(),
                    ..Default::default()
                },
            )
            .build()
            .expect("build run request");

        assert_eq!(
            request.url().as_str(),
            "https://agents.example.com/prefix/v1/tenants/team-7/routes/support/run"
        );
        assert_eq!(
            request.headers()[header::AUTHORIZATION],
            "Bearer test-token"
        );
        assert_eq!(request.headers()["x-gabby-model"], "fast");
        let stream_request = client
            .request(
                "stream",
                &RunRequest {
                    input: "work".into(),
                    ..Default::default()
                },
            )
            .header(header::ACCEPT, "text/event-stream")
            .build()
            .expect("build stream request");
        assert_eq!(
            stream_request.url().as_str(),
            "https://agents.example.com/prefix/v1/tenants/team-7/routes/support/stream"
        );
        assert_eq!(stream_request.headers()["x-gabby-model"], "fast");
        assert_eq!(
            stream_request.headers()[header::ACCEPT],
            "text/event-stream"
        );
    }

    #[test]
    fn custom_headers_are_applied_to_greeting_requests() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("build async test runtime");
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind test listener");
        let address = listener.local_addr().expect("read listener address");
        let server = std::thread::spawn(move || {
            let (stream, _) = listener.accept().expect("accept greeting request");
            let mut request = BufReader::new(stream);
            let mut line = String::new();
            request.read_line(&mut line).expect("read request line");
            assert_eq!(
                line.trim(),
                "GET /v1/agents/support-agent/greeting HTTP/1.1"
            );
            let mut request_id = false;
            loop {
                line.clear();
                request.read_line(&mut line).expect("read request headers");
                if line == "\r\n" || line.is_empty() {
                    break;
                }
                if line.to_ascii_lowercase().starts_with("x-request-id:") {
                    assert_eq!(line.trim(), "x-request-id: request-42");
                    request_id = true;
                }
            }
            assert!(request_id, "custom request ID header must be sent");
            request
                .get_mut()
                .write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 28\r\nConnection: close\r\n\r\n{\"greeting_message\":\"Hello\"}",
                )
                .expect("write greeting response");
        });

        let client = Client::new(&format!("http://{address}"), "support-agent")
            .expect("create client")
            .with_header("X-Request-ID", "request-42")
            .expect("set custom header");
        let greeting = runtime
            .block_on(client.greeting())
            .expect("greeting request succeeds");
        assert_eq!(greeting.as_deref(), Some("Hello"));
        server.join().expect("greeting server thread completes");
    }

    #[test]
    fn rejects_invalid_and_conflicting_custom_headers() {
        let client = Client::for_route("http://127.0.0.1:8000", "team-7", "support")
            .expect("create tenant client");
        assert!(matches!(
            client.clone().with_header("bad header", "value"),
            Err(GabbyError::InvalidHeader(_))
        ));
        assert!(matches!(
            client
                .with_header("X-Gabby-Model", "manual")
                .expect("set model header")
                .with_model_alias("fast"),
            Err(GabbyError::InvalidHeader(_))
        ));
    }

    #[test]
    fn bounds_http_and_sse_response_sizes() {
        assert!(check_response_size(0, 4, 4, "HTTP").is_ok());
        assert!(matches!(
            check_response_size(4, 1, 4, "HTTP"),
            Err(GabbyError::ResponseTooLarge {
                max_bytes: 4,
                kind: "HTTP"
            })
        ));
        assert!(matches!(
            check_response_size(8, 1, 8, "SSE"),
            Err(GabbyError::ResponseTooLarge {
                max_bytes: 8,
                kind: "SSE"
            })
        ));
        assert!(matches!(
            Client::new("http://127.0.0.1:8000", "agent")
                .expect("create client")
                .with_max_response_bytes(0),
            Err(GabbyError::InvalidResponseLimit)
        ));
    }

    #[test]
    fn validates_sse_content_type() {
        assert!(is_event_stream_content_type(Some("text/event-stream")));
        assert!(is_event_stream_content_type(Some(
            "Text/Event-Stream; charset=utf-8"
        )));
        assert!(!is_event_stream_content_type(None));
        assert!(!is_event_stream_content_type(Some("application/json")));
        assert!(!is_event_stream_content_type(Some("text/event-streaming")));
    }

    #[test]
    fn validates_json_content_type() {
        assert!(is_json_content_type(Some("application/json")));
        assert!(is_json_content_type(Some(
            "Application/JSON; charset=utf-8"
        )));
        assert!(!is_json_content_type(None));
        assert!(!is_json_content_type(Some("text/html")));
        assert!(!is_json_content_type(Some("application/problem+json")));
        assert!(!is_json_content_type(Some("application/jsonp")));
    }

    #[test]
    fn validates_sse_resume_headers() {
        assert!(validate_resume_headers(None, None).is_ok());
        assert!(validate_resume_headers(Some("run-1"), None).is_ok());
        assert!(validate_resume_headers(Some("run-1"), Some("0")).is_ok());
        assert!(validate_resume_headers(Some(&"x".repeat(128)), Some(&"9".repeat(20))).is_ok());
        assert!(validate_resume_headers(Some(""), None).is_err());
        assert!(validate_resume_headers(Some("bad key"), None).is_err());
        assert!(validate_resume_headers(Some(&"x".repeat(129)), None).is_err());
        assert!(validate_resume_headers(None, Some("1")).is_err());
        assert!(validate_resume_headers(Some("run-1"), Some("event-1")).is_err());
        assert!(validate_resume_headers(Some("run-1"), Some(&"1".repeat(21))).is_err());
    }

    #[test]
    fn rejects_http_for_non_loopback_hosts() {
        let error = match Client::new("http://agents.example.com", "support-agent") {
            Ok(_) => panic!("remote HTTP must be rejected"),
            Err(error) => error,
        };
        assert!(matches!(error, GabbyError::InvalidUrl(_)));
    }
}
