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

package gabby

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"reflect"
	"strings"
	"testing"
)

func FuzzDecodeError(f *testing.F) {
	f.Add([]byte(`{"detail":"request failed"}`))
	f.Add([]byte(`{"detail":{"error":"request failed","error_type":"BadRequest"}}`))
	f.Add([]byte{0xff, 0x00, '{'})
	f.Fuzz(func(t *testing.T, body []byte) {
		response := &http.Response{
			StatusCode: http.StatusBadRequest,
			Status:     "400 Bad Request",
			Body:       io.NopCloser(bytes.NewReader(body)),
		}
		if err := decodeError(response, 1<<20); err == nil {
			t.Fatal("decodeError returned nil for an error response")
		}
	})
}

func TestSharedCrossLanguageWireContract(t *testing.T) {
	type fixture struct {
		RunRequest  json.RawMessage `json:"run_request"`
		RunResponse json.RawMessage `json:"run_response"`
		SSEBlock    string          `json:"sse_block"`
	}
	data, err := os.ReadFile("testdata/wire-contract.json")
	if err != nil {
		t.Fatal(err)
	}
	var contract fixture
	if err := json.Unmarshal(data, &contract); err != nil {
		t.Fatal(err)
	}

	assertRequest := func(t *testing.T, body []byte) {
		t.Helper()
		var received, expected any
		if err := json.Unmarshal(body, &received); err != nil {
			t.Errorf("decode received request: %v", err)
			return
		}
		if err := json.Unmarshal(contract.RunRequest, &expected); err != nil {
			t.Errorf("decode request fixture: %v", err)
			return
		}
		if !reflect.DeepEqual(received, expected) {
			t.Errorf("request body = %#v, want fixture %#v", received, expected)
		}
	}
	var runRequest Request
	if err := json.Unmarshal(contract.RunRequest, &runRequest); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		body, err := io.ReadAll(request.Body)
		if err != nil {
			t.Errorf("read request body: %v", err)
		}
		assertRequest(t, body)
		switch request.URL.Path {
		case "/v1/agents/contract-agent/stream":
			writer.Header().Set("Content-Type", "text/event-stream")
			_, _ = writer.Write([]byte(contract.SSEBlock))
		case "/v1/agents/contract-agent/run":
			writer.Header().Set("Content-Type", "application/json")
			_, _ = writer.Write(contract.RunResponse)
		default:
			http.NotFound(writer, request)
		}
	}))
	defer server.Close()

	client, err := New(server.URL, "contract-agent")
	if err != nil {
		t.Fatal(err)
	}
	response, err := client.Run(context.Background(), runRequest)
	if err != nil {
		t.Fatal(err)
	}
	responseJSON, err := json.Marshal(response)
	if err != nil {
		t.Fatal(err)
	}
	var receivedResponse, expectedResponse any
	if err := json.Unmarshal(responseJSON, &receivedResponse); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(contract.RunResponse, &expectedResponse); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(receivedResponse, expectedResponse) {
		t.Fatalf("Run() response = %#v, want fixture %#v", receivedResponse, expectedResponse)
	}
	events, streamErrors, err := client.Stream(context.Background(), runRequest, "contract-run", "")
	if err != nil {
		t.Fatal(err)
	}
	event := <-events
	if event.ID != "7" || event.Type != "text_delta" || event.Data["text"] != "Ticket 42" {
		t.Fatalf("shared SSE event = %#v", event)
	}
	if streamErr := <-streamErrors; streamErr != nil {
		t.Fatal(streamErr)
	}
}

func TestHealthUsesPublicServiceEndpoint(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		writer.Header().Set("Content-Type", "application/json")
		if request.Method != http.MethodGet || request.URL.Path != "/health" {
			t.Errorf("health request = %s %s", request.Method, request.URL.Path)
		}
		if request.Header.Get("Authorization") != "" {
			t.Errorf("health request unexpectedly sent authorization: %v", request.Header)
		}
		if request.Header.Get("Accept") != "application/json" {
			t.Errorf("health Accept header = %q", request.Header.Get("Accept"))
		}
		_, _ = writer.Write([]byte(`{"status":"ok"}`))
	}))
	defer server.Close()

	client, err := NewForRoute(server.URL, "team-7", "support")
	if err != nil {
		t.Fatal(err)
	}
	client.Token = "test-token"

	health, err := client.Health(context.Background())
	if err != nil || health.Status != "ok" {
		t.Fatalf("Health() = %#v, %v", health, err)
	}
}

func TestClientMatchesVersionedAPI(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		writer.Header().Set("Content-Type", "application/json")
		if request.Header.Get("Authorization") != "Bearer test-token" {
			t.Errorf("missing bearer authorization: %v", request.Header)
		}
		switch request.URL.Path {
		case "/v1/agents/support-agent/greeting":
			if request.Method != http.MethodGet {
				t.Errorf("greeting method = %s", request.Method)
			}
			_, _ = writer.Write([]byte(`{"greeting_message":"Hello"}`))
		case "/v1/agents/support-agent/run":
			var body Request
			if err := json.NewDecoder(request.Body).Decode(&body); err != nil {
				t.Errorf("decode run body: %v", err)
			}
			if body.Input != "work" {
				t.Errorf("run input = %q", body.Input)
			}
			_, _ = writer.Write([]byte(`{"output":"Done","metadata":{},"trace_id":"trace-1","trace":{}}`))
		case "/v1/agents/support-agent/stream":
			if request.Header.Get("Accept") != "text/event-stream" ||
				request.Header.Get("Idempotency-Key") != "run-1" ||
				request.Header.Get("Last-Event-ID") != "6" {
				t.Errorf("stream headers = %v", request.Header)
			}
			writer.Header().Set("Content-Type", "text/event-stream")
			_, _ = writer.Write([]byte("id: event-7\ndata: {\"type\":\"text_delta\",\"data\":{\"text\":\"hello\"}}\n\n"))
		default:
			http.NotFound(writer, request)
		}
	}))
	defer server.Close()

	client, err := New(server.URL, "support-agent")
	if err != nil {
		t.Fatal(err)
	}
	client.Token = "test-token"

	greeting, err := client.Greeting(context.Background())
	if err != nil || greeting == nil || *greeting != "Hello" {
		t.Fatalf("Greeting() = %v, %v", greeting, err)
	}
	result, err := client.Run(context.Background(), Request{Input: "work"})
	if err != nil || result.Output != "Done" {
		t.Fatalf("Run() = %#v, %v", result, err)
	}
	events, errors, err := client.Stream(context.Background(), Request{Input: "work"}, "run-1", "6")
	if err != nil {
		t.Fatal(err)
	}
	event := <-events
	if event.Type != "text_delta" || event.ID != "event-7" || event.Data["text"] != "hello" {
		t.Fatalf("Stream() event = %#v", event)
	}
	if streamErr := <-errors; streamErr != nil {
		t.Fatal(streamErr)
	}
}

func TestTenantRouteUsesConfiguredRouteAndModelAlias(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if request.Header.Get("Authorization") != "Bearer test-token" {
			t.Errorf("missing bearer authorization: %v", request.Header)
		}
		if request.Header.Get("X-Gabby-Model") != "fast" {
			t.Errorf("model alias header = %q", request.Header.Get("X-Gabby-Model"))
		}
		switch request.URL.Path {
		case "/prefix/v1/tenants/team-7/routes/support/run":
			if request.Method != http.MethodPost {
				t.Errorf("run method = %s", request.Method)
			}
			writer.Header().Set("Content-Type", "application/json")
			_, _ = writer.Write([]byte(`{"output":"Done","metadata":{},"trace_id":"trace-1","trace":null}`))
		case "/prefix/v1/tenants/team-7/routes/support/stream":
			if request.Method != http.MethodPost || request.Header.Get("Accept") != "text/event-stream" {
				t.Errorf("stream request = %s, headers %v", request.Method, request.Header)
			}
			writer.Header().Set("Content-Type", "text/event-stream")
			_, _ = writer.Write([]byte("id: 7\ndata: {\"type\":\"text_delta\",\"data\":{\"text\":\"hi\"}}\n\n"))
		default:
			http.NotFound(writer, request)
		}
	}))
	defer server.Close()

	client, err := NewForRoute(server.URL+"/prefix", "team-7", "support")
	if err != nil {
		t.Fatal(err)
	}
	client.ModelAlias = "fast"
	client.Token = "test-token"
	result, err := client.Run(context.Background(), Request{Input: "work"})
	if err != nil || result.Output != "Done" {
		t.Fatalf("Run() = %#v, %v", result, err)
	}
	events, errors, err := client.Stream(context.Background(), Request{Input: "work"}, "", "")
	if err != nil {
		t.Fatal(err)
	}
	if event := <-events; event.Type != "text_delta" || event.ID != "7" {
		t.Fatalf("Stream() event = %#v", event)
	}
	if streamErr := <-errors; streamErr != nil {
		t.Fatal(streamErr)
	}
}

func TestSuccessfulJSONEndpointsRequireJSONContentType(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		writer.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = writer.Write([]byte("<html>unexpected</html>"))
	}))
	defer server.Close()

	client, err := New(server.URL, "support-agent")
	if err != nil {
		t.Fatal(err)
	}
	calls := []struct {
		name string
		call func() error
	}{
		{name: "health", call: func() error { _, err := client.Health(context.Background()); return err }},
		{name: "greeting", call: func() error { _, err := client.Greeting(context.Background()); return err }},
		{name: "run", call: func() error { _, err := client.Run(context.Background(), Request{Input: "work"}); return err }},
	}
	for _, item := range calls {
		t.Run(item.name, func(t *testing.T) {
			if err := item.call(); err == nil || !strings.Contains(err.Error(), "did not return application/json") {
				t.Fatalf("call error = %v, want JSON content type error", err)
			}
		})
	}
}

func TestDecodeRunResponseValidatesPublicSchema(t *testing.T) {
	tests := []struct {
		name    string
		body    string
		wantErr bool
	}{
		{
			name: "valid response",
			body: `{"output":"Done","metadata":{},"trace_id":"trace-1","trace":null}`,
		},
		{
			name: "omitted optional fields",
			body: `{"output":"Done","trace_id":"trace-1"}`,
		},
		{
			name:    "missing required field",
			body:    `{"output":"Done"}`,
			wantErr: true,
		},
		{
			name:    "non-object metadata",
			body:    `{"output":"Done","metadata":[],"trace_id":"trace-1","trace":null}`,
			wantErr: true,
		},
		{
			name:    "non-object trace",
			body:    `{"output":"Done","metadata":{},"trace_id":"trace-1","trace":[]}`,
			wantErr: true,
		},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			result, err := decodeRunResponse(strings.NewReader(test.body))
			if (err != nil) != test.wantErr {
				t.Fatalf("decodeRunResponse() error = %v, wantErr %v", err, test.wantErr)
			}
			if !test.wantErr && (result.Output != "Done" || result.TraceID != "trace-1" || result.Metadata == nil || result.Trace != nil) {
				t.Fatalf("decodeRunResponse() = %#v", result)
			}
		})
	}
}

func TestDecodeGreetingResponseValidatesPublicSchema(t *testing.T) {
	tests := []struct {
		name    string
		body    string
		want    *string
		wantErr bool
	}{
		{name: "string greeting", body: `{"greeting_message":"Hello"}`, want: stringPointer("Hello")},
		{name: "null greeting", body: `{"greeting_message":null}`},
		{name: "missing greeting", body: `{}`, wantErr: true},
		{name: "wrong greeting type", body: `{"greeting_message":42}`, wantErr: true},
		{name: "non-object response", body: `[]`, wantErr: true},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			got, err := decodeGreetingResponse(strings.NewReader(test.body))
			if (err != nil) != test.wantErr {
				t.Fatalf("decodeGreetingResponse() error = %v, wantErr %v", err, test.wantErr)
			}
			if !test.wantErr && (got == nil) != (test.want == nil) {
				t.Fatalf("decodeGreetingResponse() = %v, want %v", got, test.want)
			}
			if got != nil && *got != *test.want {
				t.Fatalf("decodeGreetingResponse() = %q, want %q", *got, *test.want)
			}
		})
	}
}

func stringPointer(value string) *string { return &value }

func TestClientRequiresHTTPSOutsideLoopback(t *testing.T) {
	if _, err := New("http://example.com", "agent"); err == nil || !strings.Contains(err.Error(), "HTTPS") {
		t.Fatalf("New() error = %v, want HTTPS validation error", err)
	}
}

func TestResponseBodyUsesConfigurableLimit(t *testing.T) {
	client, err := New("http://127.0.0.1:8000", "agent")
	if err != nil {
		t.Fatal(err)
	}
	if client.MaxResponseBytes != DefaultMaxResponseBytes {
		t.Fatalf("default response limit = %d, want %d", client.MaxResponseBytes, DefaultMaxResponseBytes)
	}
	client.MaxResponseBytes = 4
	if body, err := readResponseBody(strings.NewReader("four"), client.responseLimit(), false); err != nil || string(body) != "four" {
		t.Fatalf("readResponseBody() = %q, %v", body, err)
	}
	_, err = readResponseBody(strings.NewReader("oversized"), client.responseLimit(), false)
	var limitErr *ResponseLimitError
	if !errors.As(err, &limitErr) || limitErr.MaxBytes != 4 || limitErr.Stream {
		t.Fatalf("readResponseBody() error = %#v, want HTTP response limit error", err)
	}
}

func TestStreamUsesConfigurableResponseLimit(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		writer.Header().Set("Content-Type", "text/event-stream")
		_, _ = writer.Write([]byte("data: {\"type\":\"text_delta\",\"data\":{}}\n\n"))
	}))
	defer server.Close()

	client, err := New(server.URL, "agent")
	if err != nil {
		t.Fatal(err)
	}
	client.MaxResponseBytes = 8
	_, streamErrors, err := client.Stream(context.Background(), Request{Input: "work"}, "", "")
	if err != nil {
		t.Fatal(err)
	}
	err = <-streamErrors
	var limitErr *ResponseLimitError
	if !errors.As(err, &limitErr) || !limitErr.Stream || limitErr.MaxBytes != 8 {
		t.Fatalf("Stream() error = %#v, want SSE response limit error", err)
	}
}

func TestStreamRequiresEventStreamContentType(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		writer.Header().Set("Content-Type", "application/json")
		_, _ = writer.Write([]byte(`{"type":"text_delta","data":{}}`))
	}))
	defer server.Close()

	client, err := New(server.URL, "agent")
	if err != nil {
		t.Fatal(err)
	}
	_, _, err = client.Stream(context.Background(), Request{Input: "work"}, "", "")
	if err == nil || err.Error() != "Gabby stream endpoint did not return text/event-stream" {
		t.Fatalf("Stream() error = %v, want content-type error", err)
	}
}

func TestValidateStreamContentType(t *testing.T) {
	for _, value := range []string{"text/event-stream", "text/event-stream; charset=utf-8"} {
		if err := validateStreamContentType(value); err != nil {
			t.Errorf("validateStreamContentType(%q) error = %v", value, err)
		}
	}
	for _, value := range []string{"", "application/json", "text/event-streaming"} {
		if err := validateStreamContentType(value); err == nil {
			t.Errorf("validateStreamContentType(%q) succeeded, want error", value)
		}
	}
}

func TestValidateJSONContentType(t *testing.T) {
	for _, value := range []string{"application/json", "Application/JSON; charset=utf-8"} {
		if err := validateJSONContentType(value, "run"); err != nil {
			t.Errorf("validateJSONContentType(%q) error = %v", value, err)
		}
	}
	for _, value := range []string{"", "text/html", "application/problem+json", "application/jsonp"} {
		if err := validateJSONContentType(value, "run"); err == nil {
			t.Errorf("validateJSONContentType(%q) succeeded, want error", value)
		}
	}
}

func TestValidateResumeHeaders(t *testing.T) {
	valid := []struct {
		key, eventID string
	}{
		{},
		{"run-1", ""},
		{"run-1", "0"},
		{strings.Repeat("x", 128), strings.Repeat("9", 20)},
	}
	for _, item := range valid {
		if err := validateResumeHeaders(item.key, item.eventID); err != nil {
			t.Errorf("validateResumeHeaders(%q, %q) error = %v", item.key, item.eventID, err)
		}
	}
	invalid := []struct {
		key, eventID string
	}{
		{"bad key", ""},
		{"bad\nkey", ""},
		{strings.Repeat("x", 129), ""},
		{"", "1"},
		{"run-1", "event-1"},
		{"run-1", strings.Repeat("1", 21)},
	}
	for _, item := range invalid {
		if err := validateResumeHeaders(item.key, item.eventID); err == nil {
			t.Errorf("validateResumeHeaders(%q, %q) succeeded, want error", item.key, item.eventID)
		}
	}
}
