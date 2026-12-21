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
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestHealthUsesPublicServiceEndpoint(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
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
				request.Header.Get("Last-Event-ID") != "event-6" {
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
	events, errors, err := client.Stream(context.Background(), Request{Input: "work"}, "run-1", "event-6")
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

func TestClientRequiresHTTPSOutsideLoopback(t *testing.T) {
	if _, err := New("http://example.com", "agent"); err == nil || !strings.Contains(err.Error(), "HTTPS") {
		t.Fatalf("New() error = %v, want HTTPS validation error", err)
	}
}
