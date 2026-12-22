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

# ADR 0138: AutoRAG knowledge retrieval

- **Status:** Proposed
- **Date:** 2026-12-20

## Context

GabbyAI defines a provider-neutral `Retriever` protocol and an optional MCP client. AutoRAG provides
document indexing and connected datasource search through its model-free MCP server. An integration
should preserve GabbyAI's configured model path, expose source-attributed results through the existing
knowledge contract, and keep tenant data authorization with the consuming host.

## Decision

- Provide `AutoRAGRetriever` as an optional-MCP adapter to AutoRAG Lite's `autorag.search` tool over
  Streamable HTTP.
- Restrict the adapter to read-only search. It does not expose AutoRAG's indexing, refresh, report,
  conversion, or model-backed `ask` tools.
- Bind the endpoint, owner token, optional datasource IDs, and optional search scope at construction.
  Do not accept tenant selection or other source-routing values from model-controlled retrieval
  arguments.
- Map each ranked result to GabbyAI's `Document`, preserving its source and metadata. Bound retrieval
  to 100 documents and each document to 100,000 characters.
- Require HTTPS outside loopback and an AutoRAG owner token of at least 32 printable non-space
  ASCII characters.
  The host remains responsible for token storage, client lifecycle, AutoRAG process deployment, and
  index refresh.
- Require a separately configured AutoRAG server and index for each tenant whose sources differ.
  AutoRAG's owner token authorizes access to the complete server configuration and is not a
  per-caller identity token.

## Consequences

GabbyAI can use AutoRAG's format parsers and connected sources without importing AutoRAG's indexing
runtime or selecting a model provider inside the adapter. Each tenant's host configuration must
bind the correct AutoRAG endpoint and credentials. Operators must follow AutoRAG's platform and
datasource requirements and refresh its index before serving read-only retrieval.
