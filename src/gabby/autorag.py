# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Copyright 2026-present Gabby Contributors.

"""AutoRAG retrieval over its read-only Model Context Protocol interface."""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from .knowledge import Document, KnowledgeStoreError
from .mcp import _client_type

MAX_AUTORAG_RESULTS = 100
MAX_AUTORAG_DOCUMENT_CHARS = 100_000


class AutoRAGRetriever:
    """Retrieve tenant-scoped AutoRAG chunks through its read-only MCP endpoint.

    Create one instance per tenant and bind it to that tenant's AutoRAG endpoint, token,
    and index. AutoRAG's HTTP owner token grants access to the server's whole configuration;
    this class does not accept a tenant identifier from the model or select an index per query.
    The MCP server must expose ``autorag.search`` and should be configured for read-only access.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        token: str,
        datasource_ids: Sequence[str] | None = None,
        scope: str | None = None,
        client_factory: Callable[[str], Any] | None = None,
        max_document_chars: int = MAX_AUTORAG_DOCUMENT_CHARS,
    ) -> None:
        if not isinstance(endpoint, str):
            raise TypeError("endpoint must be a URL string")
        parsed = urlsplit(endpoint)
        try:
            _ = parsed.port
        except ValueError:
            raise ValueError("endpoint must contain a valid port") from None
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("endpoint must be an absolute HTTP(S) URL")
        if parsed.username is not None or parsed.password is not None or parsed.fragment:
            raise ValueError("endpoint must not contain credentials or a fragment")
        try:
            loopback = (
                parsed.hostname.casefold() == "localhost"
                or ipaddress.ip_address(parsed.hostname).is_loopback
            )
        except ValueError:
            loopback = parsed.hostname.casefold() == "localhost"
        if parsed.scheme != "https" and not loopback:
            raise ValueError("AutoRAG endpoints outside loopback must use HTTPS")
        if (
            not isinstance(token, str)
            or len(token) < 32
            or not token.isascii()
            or any(not character.isprintable() or character.isspace() for character in token)
        ):
            raise ValueError("token must be at least 32 printable non-space ASCII characters")
        if datasource_ids is not None:
            if not isinstance(datasource_ids, Sequence) or isinstance(datasource_ids, (str, bytes)):
                raise TypeError("datasource_ids must be a sequence of non-empty strings")
            if not datasource_ids or any(
                not isinstance(item, str) or not item.strip() for item in datasource_ids
            ):
                raise ValueError("datasource_ids must contain at least one non-empty string")
        if scope is not None and (not isinstance(scope, str) or not scope.strip()):
            raise ValueError("scope must be a non-empty string when provided")
        if client_factory is not None and not callable(client_factory):
            raise TypeError("client_factory must be callable")
        if (
            isinstance(max_document_chars, bool)
            or not isinstance(max_document_chars, int)
            or not 1 <= max_document_chars <= MAX_AUTORAG_DOCUMENT_CHARS
        ):
            raise ValueError(
                f"max_document_chars must be from 1 through {MAX_AUTORAG_DOCUMENT_CHARS}"
            )

        self.endpoint = endpoint
        self._token = token
        self.datasource_ids = tuple(datasource_ids) if datasource_ids is not None else None
        self.scope = scope
        self._client_factory = client_factory
        self.max_document_chars = max_document_chars

    async def retrieve(
        self,
        query: str,
        *,
        limit: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[Document]:
        """Search the bound AutoRAG index and return source-attributed chunks."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 0 <= limit <= MAX_AUTORAG_RESULTS
        ):
            raise ValueError(f"limit must be from 0 through {MAX_AUTORAG_RESULTS}")
        if filters is not None and not isinstance(filters, dict):
            raise TypeError("filters must be a mapping")
        if filters:
            raise ValueError("AutoRAG filters use datasource_ids and scope, not per-query filters")
        if limit == 0:
            return []

        client_factory = self._client_factory or _client_type(
            headers={"Authorization": f"Bearer {self._token}"}
        )
        arguments: dict[str, Any] = {
            "query": query,
            "topK": limit,
            "includeFullContent": True,
        }
        if self.datasource_ids is not None:
            arguments["datasourceIds"] = list(self.datasource_ids)
        if self.scope is not None:
            arguments["scope"] = self.scope
        async with client_factory(self.endpoint) as client:
            result = await client.call_tool("autorag.search", arguments)
        if getattr(result, "is_error", False):
            raise KnowledgeStoreError("AutoRAG search returned an MCP tool error")
        payload = self._response_payload(result)
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            raise KnowledgeStoreError("AutoRAG search response did not contain a results list")
        if len(raw_results) > limit:
            raise KnowledgeStoreError("AutoRAG search returned more results than requested")

        documents: list[Document] = []
        for index, raw in enumerate(raw_results, start=1):
            if not isinstance(raw, Mapping):
                raise KnowledgeStoreError(f"AutoRAG result {index} was not an object")
            source = raw.get("source")
            text = raw.get("content")
            if not isinstance(source, str) or not source.strip():
                raise KnowledgeStoreError(f"AutoRAG result {index} has no source attribution")
            if not isinstance(text, str):
                raise KnowledgeStoreError(f"AutoRAG result {index} has no text content")
            raw_metadata = raw.get("metadata", {})
            if not isinstance(raw_metadata, Mapping):
                raise KnowledgeStoreError(f"AutoRAG result {index} has invalid metadata")
            metadata = dict(raw_metadata)
            for key in ("method", "score", "number"):
                if key in raw:
                    metadata[key] = raw[key]
            truncated = len(text) > self.max_document_chars
            if truncated:
                text = text[: self.max_document_chars]
                metadata["gabby_truncated"] = True
            number = raw.get("number", index)
            documents.append(
                Document(
                    text=text,
                    source=source,
                    metadata=metadata,
                    id=f"{source}#{number}",
                )
            )
        return documents

    @staticmethod
    def _response_payload(result: Any) -> Mapping[str, Any]:
        structured = getattr(result, "structured_content", None)
        if isinstance(structured, Mapping):
            return structured
        for block in getattr(result, "content", ()):
            text = getattr(block, "text", None)
            if isinstance(text, str):
                try:
                    decoded = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(decoded, Mapping):
                    return decoded
        raise KnowledgeStoreError("AutoRAG MCP response did not contain a structured search result")
