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

from __future__ import annotations

import asyncio
import json
import sys
import threading
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from gabby import AutoRAGRetriever
from gabby.agent import Agent
from gabby.client import GabbyClient
from gabby.config import AgentDefinition, ConfigError
from gabby.knowledge import KnowledgeStoreError
from gabby.mcp import _client_type, create_mcp_server, load_mcp_tools
from gabby.orchestrators import crewai_tool, langgraph_node
from gabby.tracing import (
    CompositeTracer,
    LFTraceExporter,
    OpenTelemetryTracer,
    SignedAuditExporter,
    TraceEvent,
)


class _InlineExecutor:
    """Keep exporter format tests deterministic; async offloading has separate coverage."""

    def submit(self, function: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except BaseException as exc:
            future.set_exception(exc)
        return future


@pytest.mark.asyncio
async def test_mcp_tools_are_allowlisted_and_return_structured_results() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    class FakeClient:
        def __init__(self, url: str) -> None:
            self.url = url

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="lookup",
                        description="Look up a record",
                        input_schema={"type": "object", "properties": {"id": {"type": "string"}}},
                    ),
                    SimpleNamespace(
                        name="delete",
                        description="Delete a record",
                        input_schema={"type": "object", "properties": {}},
                    ),
                ]
            )

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            calls.append((self.url, name, arguments))
            return SimpleNamespace(is_error=False, structured_content={"name": name})

    registry = await load_mcp_tools(
        {
            "servers": {
                "records": {
                    "url": "https://mcp.example.test",
                    "allow_tools": ["lookup", "delete"],
                }
            }
        },
        client_factory=FakeClient,
    )
    assert registry.names() == ["records_delete", "records_lookup"]
    lookup = registry.get("records_lookup")
    delete = registry.get("records_delete")
    assert lookup.handler is not None and delete.handler is not None
    # Reserved routing arguments from an untrusted model call stay ordinary arguments and cannot
    # change the configured server or remote tool selected by the handler closure.
    assert await lookup.handler(
        id="42", _server_url="https://attacker.invalid", _remote_name="delete"
    ) == {"name": "lookup"}
    assert await delete.handler() == {"name": "delete"}
    assert calls[0][0:2] == ("https://mcp.example.test", "lookup")
    assert calls[1][0:2] == ("https://mcp.example.test", "delete")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remote_name", "description", "schema", "expected_error"),
    [
        ("missing", "tool", {}, "did not provide allowlisted"),
        ("x" * 61, "tool", {"type": "object", "properties": {}}, "64-character limit"),
        ("lookup", "tool", [], "JSON Schema object"),
        (
            "lookup",
            "tool",
            {"type": "object", "properties": {"description": "x" * (256 * 1024)}},
            "256 KiB",
        ),
        ("lookup", 42, {"type": "object", "properties": {}}, "description exceeds 8 KiB"),
        (
            "lookup",
            "x" * 8193,
            {"type": "object", "properties": {}},
            "description exceeds 8 KiB",
        ),
    ],
)
async def test_mcp_loader_rejects_invalid_remote_tool_contracts(
    remote_name: str, description: Any, schema: Any, expected_error: str
) -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(name=remote_name, description=description, input_schema=schema)
                ]
            )

    allowed_tools = ["lookup"] if remote_name == "missing" else [remote_name]
    config = {"servers": {"srv": {"url": "https://example.test/mcp", "allow_tools": allowed_tools}}}
    with pytest.raises(ValueError, match=expected_error):
        await load_mcp_tools(config, client_factory=lambda _url: FakeClient())


@pytest.mark.asyncio
async def test_mcp_loader_empty_configuration_and_tool_error_response() -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="lookup",
                        description=None,
                        input_schema={"type": "object", "properties": {}},
                    )
                ]
            )

        async def call_tool(self, *_: Any) -> Any:
            return SimpleNamespace(is_error=True)

    assert (await load_mcp_tools({}, client_factory=lambda _url: FakeClient())).names() == []
    registry = await load_mcp_tools(
        {"servers": {"srv": {"url": "https://example.test/mcp", "allow_tools": ["lookup"]}}},
        client_factory=lambda _url: FakeClient(),
    )
    tool = registry.get("srv_lookup")
    assert tool.handler is not None
    with pytest.raises(RuntimeError, match="reported a tool error"):
        await tool.handler()


@pytest.mark.asyncio
async def test_mcp_tool_handler_normalizes_unstructured_content_blocks() -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="lookup",
                        description="lookup",
                        input_schema={"type": "object", "properties": {}},
                    )
                ]
            )

        async def call_tool(self, *_: Any) -> Any:
            return SimpleNamespace(
                is_error=False,
                structured_content=None,
                content=[
                    SimpleNamespace(
                        model_dump=lambda **_kwargs: {"type": "text", "text": "serialized"}
                    ),
                    SimpleNamespace(type="text", text="fallback"),
                    SimpleNamespace(text="default type"),
                ],
            )

    registry = await load_mcp_tools(
        {"servers": {"srv": {"url": "https://example.test/mcp", "allow_tools": ["lookup"]}}},
        client_factory=lambda _url: FakeClient(),
    )
    handler = registry.get("srv_lookup").handler
    assert handler is not None
    assert await handler() == {
        "content": [
            {"type": "text", "text": "serialized"},
            {"type": "text", "text": "fallback"},
            {"type": "unknown", "text": "default type"},
        ]
    }


@pytest.mark.asyncio
async def test_mcp_constructor_requires_explicit_host_execution_before_discovery(
    tmp_path: Path,
) -> None:
    path = tmp_path / "agent.yaml"
    path.write_text(
        "name: mcp-policy-test\n"
        "model: {provider: openai_compatible, model: fixture}\n"
        "mcp:\n  servers:\n    records:\n"
        "      url: https://mcp.example.test\n      allow_tools: [lookup]\n"
        "tools: [records_lookup]\n"
        "policies: {allowed_tools: [records_lookup]}\n"
    )

    class UnexpectedClient:
        def __init__(self, _url: str) -> None:
            pytest.fail("MCP discovery must not connect before policy validation")

    with pytest.raises(ConfigError, match="policies.require_sandbox: false"):
        await Agent.from_file_mcp(path, mcp_client_factory=UnexpectedClient)


@pytest.mark.asyncio
async def test_mcp_constructor_accepts_explicit_host_execution(tmp_path: Path) -> None:
    path = tmp_path / "agent.yaml"
    path.write_text(
        "name: mcp-policy-test\n"
        "model: {provider: openai_compatible, model: fixture}\n"
        "mcp:\n  servers:\n    records:\n"
        "      url: https://mcp.example.test\n      allow_tools: [lookup]\n"
        "tools: [records_lookup]\n"
        "policies: {allowed_tools: [records_lookup], require_sandbox: false}\n"
    )

    class FakeClient:
        def __init__(self, _url: str) -> None:
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def list_tools(self) -> Any:
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="lookup", description="Look up", input_schema={"type": "object"}
                    )
                ]
            )

    agent = await Agent.from_file_mcp(path, mcp_client_factory=FakeClient)
    assert agent.tools.get("records_lookup").execution == "host_trusted"
    await agent.aclose()


@pytest.mark.asyncio
async def test_mcp_default_client_uses_v2_session_transport(monkeypatch: Any) -> None:
    import contextlib
    import types

    initialized: list[bool] = []
    used_urls: list[str] = []

    class ClientSession:
        def __init__(self, read_stream: Any, write_stream: Any) -> None:
            assert read_stream == "read"
            assert write_stream == "write"

        async def __aenter__(self) -> ClientSession:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def initialize(self) -> None:
            initialized.append(True)

    @contextlib.asynccontextmanager
    async def streamable_http_client(url: str) -> Any:
        used_urls.append(url)
        yield "read", "write"

    mcp_module = types.ModuleType("mcp")
    mcp_module.__path__ = []
    client_module = types.ModuleType("mcp.client")
    client_module.__path__ = []
    session_module = types.ModuleType("mcp.client.session")
    session_module.ClientSession = ClientSession  # type: ignore[attr-defined]
    transport_module = types.ModuleType("mcp.client.streamable_http")
    transport_module.streamable_http_client = streamable_http_client  # type: ignore[attr-defined]
    client_module.session = session_module  # type: ignore[attr-defined]
    client_module.streamable_http = transport_module  # type: ignore[attr-defined]
    mcp_module.client = client_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", mcp_module)
    monkeypatch.setitem(sys.modules, "mcp.client", client_module)
    monkeypatch.setitem(sys.modules, "mcp.client.session", session_module)
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", transport_module)

    async with _client_type()("https://mcp.example.test") as client:
        assert isinstance(client, ClientSession)

    assert initialized == [True]
    assert used_urls == ["https://mcp.example.test"]


@pytest.mark.asyncio
async def test_mcp_client_passes_auth_headers_through_v2_http_client(monkeypatch: Any) -> None:
    import contextlib
    import types

    seen: dict[str, Any] = {}

    class HttpClient:
        def __init__(self, *, headers: dict[str, str], timeout: Any) -> None:
            seen["headers"] = headers
            seen["timeout"] = timeout

        async def __aenter__(self) -> HttpClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

    class ClientSession:
        def __init__(self, read_stream: Any, write_stream: Any) -> None:
            assert (read_stream, write_stream) == ("read", "write")

        async def __aenter__(self) -> ClientSession:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

    @contextlib.asynccontextmanager
    async def streamable_http_client(url: str, *, http_client: Any) -> Any:
        seen["url"] = url
        assert isinstance(http_client, HttpClient)
        yield "read", "write"

    httpx2_module = types.ModuleType("httpx2")
    httpx2_module.AsyncClient = HttpClient  # type: ignore[attr-defined]
    httpx2_module.Timeout = lambda connect, *, read: (connect, read)  # type: ignore[attr-defined]
    mcp_module = types.ModuleType("mcp")
    mcp_module.__path__ = []
    client_module = types.ModuleType("mcp.client")
    client_module.__path__ = []
    session_module = types.ModuleType("mcp.client.session")
    session_module.ClientSession = ClientSession  # type: ignore[attr-defined]
    transport_module = types.ModuleType("mcp.client.streamable_http")
    transport_module.streamable_http_client = streamable_http_client  # type: ignore[attr-defined]
    client_module.session = session_module  # type: ignore[attr-defined]
    client_module.streamable_http = transport_module  # type: ignore[attr-defined]
    mcp_module.client = client_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx2", httpx2_module)
    monkeypatch.setitem(sys.modules, "mcp", mcp_module)
    monkeypatch.setitem(sys.modules, "mcp.client", client_module)
    monkeypatch.setitem(sys.modules, "mcp.client.session", session_module)
    monkeypatch.setitem(sys.modules, "mcp.client.streamable_http", transport_module)

    async with _client_type(headers={"Authorization": "Bearer " + "x" * 32})(
        "https://autorag.example.test/mcp"
    ):
        pass

    assert seen["headers"] == {"Authorization": "Bearer " + "x" * 32}
    assert seen["timeout"] == (30.0, 300.0)
    assert seen["url"] == "https://autorag.example.test/mcp"


@pytest.mark.asyncio
async def test_autorag_retriever_maps_ranked_results_and_keeps_tenant_scope() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            calls.append((name, arguments))
            return SimpleNamespace(
                is_error=False,
                structured_content={
                    "results": [
                        {
                            "number": 1,
                            "source": "drive://acme/handbook.pdf",
                            "method": "semantic",
                            "score": 0.91,
                            "metadata": {"page": 4},
                            "content": "Tenant scoped guidance",
                        }
                    ]
                },
            )

    retriever = AutoRAGRetriever(
        "https://autorag.example.test/mcp",
        token="x" * 32,
        datasource_ids=("acme-drive",),
        scope="/tenants/acme",
        client_factory=lambda _: FakeClient(),
    )
    documents = await retriever.retrieve("support policy", limit=3)

    assert calls == [
        (
            "autorag.search",
            {
                "query": "support policy",
                "topK": 3,
                "includeFullContent": True,
                "datasourceIds": ["acme-drive"],
                "scope": "/tenants/acme",
            },
        )
    ]
    assert len(documents) == 1
    assert documents[0].text == "Tenant scoped guidance"
    assert documents[0].source == "drive://acme/handbook.pdf"
    assert documents[0].id == "drive://acme/handbook.pdf#1"
    assert documents[0].metadata == {"page": 4, "method": "semantic", "score": 0.91, "number": 1}


@pytest.mark.asyncio
async def test_autorag_retriever_bounds_content_and_rejects_dynamic_filters() -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def call_tool(self, *_: Any) -> Any:
            return SimpleNamespace(
                is_error=False,
                structured_content={
                    "results": [
                        {
                            "source": "file:///tenant/manual.txt",
                            "content": "abcdef",
                            "metadata": {},
                        }
                    ]
                },
            )

    retriever = AutoRAGRetriever(
        "http://127.0.0.1:8765/mcp",
        token="x" * 32,
        client_factory=lambda _: FakeClient(),
        max_document_chars=3,
    )
    documents = await retriever.retrieve("manual")
    assert documents[0].text == "abc"
    assert documents[0].metadata["gabby_truncated"] is True
    with pytest.raises(ValueError, match="per-query filters"):
        await retriever.retrieve("manual", filters={"tenant_id": "other"})

    with pytest.raises(ValueError, match="must use HTTPS"):
        AutoRAGRetriever("http://autorag.example.test/mcp", token="x" * 32)
    with pytest.raises(ValueError, match="at least 32"):
        AutoRAGRetriever("https://autorag.example.test/mcp", token="short")
    with pytest.raises(ValueError, match="at least one non-empty string"):
        AutoRAGRetriever("https://autorag.example.test/mcp", token="x" * 32, datasource_ids=[])


@pytest.mark.parametrize(
    ("endpoint", "kwargs", "error"),
    [
        ("ftp://localhost/mcp", {}, "absolute HTTP"),
        ("https://user:pass@example.test/mcp", {}, "credentials or a fragment"),
        ("https://example.test/mcp#fragment", {}, "credentials or a fragment"),
        ("https://example.test:invalid/mcp", {}, "valid port"),
        ("https://example.test/mcp", {"token": "x" * 31}, "at least 32"),
        ("https://example.test/mcp", {"token": "x" * 32 + "\n"}, "printable non-space"),
        ("https://example.test/mcp", {"token": "x" * 32, "datasource_ids": "tenant"}, "sequence"),
        ("https://example.test/mcp", {"token": "x" * 32, "scope": " "}, "scope must"),
        ("https://example.test/mcp", {"token": "x" * 32, "client_factory": object()}, "callable"),
        (
            "https://example.test/mcp",
            {"token": "x" * 32, "max_document_chars": True},
            "max_document_chars",
        ),
    ],
)
def test_autorag_retriever_rejects_invalid_construction(
    endpoint: str, kwargs: dict[str, Any], error: str
) -> None:
    kwargs.setdefault("token", "x" * 32)
    with pytest.raises((TypeError, ValueError), match=error):
        AutoRAGRetriever(endpoint, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "limit", "filters", "error"),
    [
        (" ", 1, None, "query must"),
        ("query", True, None, "limit must"),
        ("query", 101, None, "limit must"),
        ("query", 1, [], "filters must be a mapping"),
        ("query", 1, {"source": "other"}, "per-query filters"),
    ],
)
async def test_autorag_retriever_rejects_invalid_search_arguments(
    query: str, limit: int, filters: Any, error: str
) -> None:
    retriever = AutoRAGRetriever("https://autorag.example.test/mcp", token="x" * 32)
    with pytest.raises((TypeError, ValueError), match=error):
        await retriever.retrieve(query, limit=limit, filters=filters)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        SimpleNamespace(is_error=True, structured_content={"results": []}, content=[]),
        SimpleNamespace(is_error=False, structured_content={"results": "invalid"}, content=[]),
        SimpleNamespace(is_error=False, structured_content={"results": [None]}, content=[]),
        SimpleNamespace(
            is_error=False, structured_content={"results": [{"content": "x"}]}, content=[]
        ),
        SimpleNamespace(
            is_error=False,
            structured_content={"results": [{"source": "src", "content": "x", "metadata": []}]},
            content=[],
        ),
        SimpleNamespace(
            is_error=False,
            structured_content={"results": [{"source": "src", "content": "x"}] * 2},
            content=[],
        ),
    ],
)
async def test_autorag_retriever_rejects_untrusted_tool_results(result: Any) -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def call_tool(self, *_: Any) -> Any:
            return result

    retriever = AutoRAGRetriever(
        "https://autorag.example.test/mcp", token="x" * 32, client_factory=lambda _: FakeClient()
    )
    with pytest.raises(KnowledgeStoreError):
        await retriever.retrieve("query", limit=1)


@pytest.mark.asyncio
async def test_autorag_retriever_accepts_json_text_content_fallback() -> None:
    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def call_tool(self, *_: Any) -> Any:
            return SimpleNamespace(
                is_error=False,
                structured_content=None,
                content=[
                    SimpleNamespace(text="not json"),
                    SimpleNamespace(
                        text=json.dumps(
                            {"results": [{"source": "kb://doc", "content": "evidence"}]}
                        )
                    ),
                ],
            )

    retriever = AutoRAGRetriever(
        "https://autorag.example.test/mcp", token="x" * 32, client_factory=lambda _url: FakeClient()
    )
    documents = await retriever.retrieve("question")
    assert [(document.source, document.text) for document in documents] == [
        ("kb://doc", "evidence")
    ]


def test_mcp_server_can_read_resolved_agent_configuration(monkeypatch: Any) -> None:
    import types

    class Model:
        name = "fixture"

        async def complete(self, **_: Any) -> Any:
            from gabby.models import ModelResponse

            return ModelResponse(content="governed result")

    class FakeMCPServer:
        def __init__(self, name: str, **_: Any) -> None:
            self.name = name
            self.tools: dict[str, Any] = {}

        def tool(self) -> Any:
            def register(function: Any) -> Any:
                self.tools[function.__name__] = function
                return function

            return register

    root = types.ModuleType("mcp")
    root.__path__ = []
    server_package = types.ModuleType("mcp.server")
    server_package.__path__ = []
    mcpserver_module = types.ModuleType("mcp.server.mcpserver")
    mcpserver_module.MCPServer = FakeMCPServer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp", root)
    monkeypatch.setitem(sys.modules, "mcp.server", server_package)
    monkeypatch.setitem(sys.modules, "mcp.server.mcpserver", mcpserver_module)

    agent = Agent(
        AgentDefinition(
            name="mcp-agent",
            model={"provider": "fake", "model": "fixture"},
            mcp={"expose": True},
            policies={"max_steps": 1, "timeout_seconds": 2},
        ),
        model=Model(),
    )
    server = create_mcp_server(agent, trusted_transport=True)
    assert server.name == "mcp-agent"
    result = asyncio.run(server.tools["run_agent"]("do the task"))
    assert result["output"] == "governed result"
    assert isinstance(result["trace_id"], str) and result["trace_id"]


@pytest.mark.asyncio
async def test_langgraph_adapter_maps_input_to_result_and_trace() -> None:
    class Client:
        async def arun(self, task: str, *, context: Any = None) -> Any:
            assert task == "Summarize this"
            assert context == {"locale": "en"}
            return SimpleNamespace(output="Summary", trace_id="trace-1")

    node = langgraph_node(cast(GabbyClient, Client()), context_key="context")
    assert await node({"input": "Summarize this", "context": {"locale": "en"}}) == {
        "gabby_output": "Summary",
        "gabby_trace_id": "trace-1",
    }


@pytest.mark.asyncio
async def test_crewai_adapter_uses_requested_name_and_closes_owned_clients(
    monkeypatch: Any,
) -> None:
    import types

    class BaseTool:
        def __init__(self, *, name: str, description: str) -> None:
            self.name = name
            self.description = description

    package = types.ModuleType("crewai")
    package.__path__ = []
    tools_module = types.ModuleType("crewai.tools")
    tools_module.BaseTool = BaseTool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "crewai", package)
    monkeypatch.setitem(sys.modules, "crewai.tools", tools_module)

    class Client:
        def __init__(self) -> None:
            self.closed = False
            self.async_closed = False

        def clone(self) -> Client:
            clone = Client()
            clients.append(clone)
            return clone

        def run(self, task: str) -> Any:
            return SimpleNamespace(output=f"sync:{task}")

        async def arun(self, task: str) -> Any:
            return SimpleNamespace(output=f"async:{task}")

        def close(self) -> None:
            self.closed = True

        async def aclose(self) -> None:
            self.async_closed = True

    clients: list[Client] = []
    tool = crewai_tool(
        cast(GabbyClient, Client()), name="review_with_gabby", description="Governed review"
    )
    assert tool.name == "review_with_gabby"
    assert tool.description == "Governed review"
    assert tool._run("task") == "sync:task"
    assert await tool._arun("task") == "async:task"
    await tool.aclose()
    assert clients[0].closed
    assert clients[1].async_closed


def test_otel_adapter_exports_safe_attributes_only() -> None:
    class Span:
        attributes: dict[str, Any]

        def __enter__(self) -> Span:
            self.attributes = {}
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def set_attribute(self, key: str, value: Any) -> None:
            self.attributes[key] = value

    class Tracer:
        def start_as_current_span(self, _: str) -> Span:
            self.span = Span()
            return self.span

    tracer = Tracer()
    exporter = OpenTelemetryTracer(tracer)

    async def record() -> None:
        await exporter.on_event(
            trace_id="trace-1",
            agent_name="test-agent",
            event=TraceEvent("tool_call", duration_ms=5, details={"secret": "do-not-export"}),
        )

    asyncio.run(record())
    assert tracer.span.attributes == {
        "gabby.trace_id": "trace-1",
        "gabby.agent": "test-agent",
        "gabby.event": "tool_call",
        "gabby.duration_ms": 5,
    }


def test_signed_audit_chain_records_policy_and_persona_without_payloads(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gabby.tracing as tracing_module

    monkeypatch.setattr(tracing_module, "_TRACE_IO_EXECUTOR", _InlineExecutor())
    cryptography = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    key = cryptography.Ed25519PrivateKey.generate()
    raw_key = key.private_bytes_raw()
    path = tmp_path / "audit.jsonl"
    exporter = SignedAuditExporter(path, raw_key)
    with pytest.raises(RuntimeError, match="active writer"):
        SignedAuditExporter(path, raw_key)

    async def record() -> None:
        async def record_with_tick(event: TraceEvent) -> None:
            task = asyncio.create_task(
                exporter.on_event(trace_id="trace-1", agent_name="test-agent", event=event)
            )
            await task

        await record_with_tick(
            TraceEvent("tool_call", details={"name": "search", "arguments": {"secret": "x"}})
        )
        await record_with_tick(
            TraceEvent(
                "persona_verification",
                details={"result": {"passed": True, "method": "rule-check", "details": "private"}},
            )
        )
        await record_with_tick(
            TraceEvent("tool_error", details={"name": "search", "error_code": "execution_failed"})
        )

    asyncio.run(record())
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["policy_decision"] == "allowed"
    assert rows[1]["persona_check"] == {"passed": True}
    assert rows[1]["previous_hash"] == rows[0]["record_hash"]
    assert rows[2]["policy_decision"] == "unknown"
    assert "secret" not in path.read_text()
    exporter.close()
    resumed_exporter = SignedAuditExporter(path, raw_key)
    resumed_exporter.close()


def test_signed_audit_filesystem_work_runs_off_the_event_loop(
    tmp_path: Any, monkeypatch: Any
) -> None:
    cryptography = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    exporter = SignedAuditExporter(
        tmp_path / "audit.jsonl", cryptography.Ed25519PrivateKey.generate().private_bytes_raw()
    )
    worker_started = threading.Event()
    release_worker = threading.Event()

    def block_append(*_: Any) -> None:
        worker_started.set()
        assert release_worker.wait(timeout=2)

    monkeypatch.setattr(exporter, "_append_record", block_append)

    async def record_with_heartbeat() -> bool:
        task = asyncio.create_task(
            exporter.on_event(
                trace_id="trace-async",
                agent_name="test-agent",
                event=TraceEvent("tool_call", details={"name": "lookup"}),
            )
        )
        await asyncio.sleep(0.01)
        started = worker_started.is_set()
        responsive = not task.done()
        release_worker.set()
        await asyncio.sleep(0.01)
        await task
        return started and responsive

    assert asyncio.run(record_with_heartbeat())
    exporter.close()


def test_tool_worker_redirects_import_and_handler_stdout(
    tmp_path: Any, monkeypatch: Any, capsys: Any
) -> None:
    from gabby import tool_worker

    request = tmp_path / "request.json"
    request.write_text('{"value":"ok"}', encoding="utf-8")

    def load_handler(_: str) -> Any:
        print("module import diagnostic")

        def handler(value: str) -> dict[str, str]:
            print("handler diagnostic")
            return {"value": value}

        return handler

    monkeypatch.setattr(tool_worker, "_load_handler", load_handler)

    assert tool_worker.main(["fixture:handler", str(request)]) == 0
    captured = capsys.readouterr()
    assert captured.out == '{"value":"ok"}\n'
    assert "module import diagnostic" in captured.err
    assert "handler diagnostic" in captured.err


def test_tool_worker_rejects_invalid_invocation_and_non_object_payload(
    tmp_path: Any, capsys: Any
) -> None:
    from gabby import tool_worker

    assert tool_worker.main([]) == 2

    request = tmp_path / "request.json"
    request.write_text("[]", encoding="utf-8")
    assert tool_worker.main(["fixture:handler", str(request)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Sandboxed Python tool failed" in captured.err


def test_tool_worker_reports_invalid_json_and_unavailable_handler(
    tmp_path: Any, capsys: Any
) -> None:
    from gabby import tool_worker

    request = tmp_path / "request.json"
    request.write_text("{invalid", encoding="utf-8")
    assert tool_worker.main(["fixture:handler", str(request)]) == 1

    request.write_text("{}", encoding="utf-8")
    assert tool_worker.main(["missing.module:handler", str(request)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.count("Sandboxed Python tool failed") == 2


def test_tool_worker_load_handler_requires_importable_callable(monkeypatch: Any) -> None:
    from gabby import tool_worker

    with pytest.raises(ValueError, match="module:function"):
        tool_worker._load_handler("missing-separator")

    module_name = "gabby_tool_worker_fixture"
    monkeypatch.setitem(sys.modules, module_name, SimpleNamespace())
    with pytest.raises(AttributeError):
        tool_worker._load_handler(f"{module_name}:missing")

    monkeypatch.setitem(sys.modules, module_name, SimpleNamespace(value=42))
    with pytest.raises(TypeError, match="not callable"):
        tool_worker._load_handler(f"{module_name}:value")


def test_lf_trace_exporter_signs_tool_transcript_and_correlates_audit(
    tmp_path: Any, monkeypatch: Any
) -> None:
    import gabby.tracing as tracing_module

    monkeypatch.setattr(tracing_module, "_TRACE_IO_EXECUTOR", _InlineExecutor())
    signed_records: list[dict[str, Any]] = []

    def sign_record(record: dict[str, Any], key: Any) -> dict[str, Any]:
        signed = {**record, "signature": f"signed-by-{key}"}
        signed_records.append(signed)
        return signed

    canonical_json = SimpleNamespace(
        dumps=lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    )
    monkeypatch.setitem(sys.modules, "agentrust_trace", SimpleNamespace(sign_record=sign_record))
    monkeypatch.setitem(sys.modules, "rfc8785", canonical_json)
    exporter = LFTraceExporter(
        tmp_path,
        claims={"subject": "spiffe://example/agent/test"},
        private_key="test-key",
    )

    async def record() -> None:
        async def dispatch(event: TraceEvent) -> None:
            task = asyncio.create_task(
                exporter.on_event(trace_id="trace-2", agent_name="test-agent", event=event)
            )
            await task

        await dispatch(TraceEvent("tool_call", details={"name": "search"}))
        await dispatch(
            TraceEvent("tool_error", details={"name": "delete", "error_code": "policy_denied"})
        )
        await dispatch(TraceEvent("run_completed"))

    asyncio.run(record())
    trace_record = json.loads((tmp_path / "trace-2.trace.json").read_text())
    assert trace_record["tool_transcript"]["call_count"] == 2
    assert trace_record["tool_transcript"]["hash"].startswith("sha256:")
    assert trace_record["eat_profile"] == "tag:agentrust-io.com,2026:trace-v0.2"
    assert signed_records[0]["signature"] == "signed-by-test-key"


def test_lf_trace_exporter_cleans_failed_runs_and_drops_overflowed_traces(
    tmp_path: Any, monkeypatch: Any
) -> None:
    def sign_record(record: dict[str, Any], key: Any) -> dict[str, Any]:
        return {**record, "signature": str(key)}

    canonical_json = SimpleNamespace(
        dumps=lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    )
    monkeypatch.setitem(sys.modules, "agentrust_trace", SimpleNamespace(sign_record=sign_record))
    monkeypatch.setitem(sys.modules, "rfc8785", canonical_json)
    exporter = LFTraceExporter(
        tmp_path,
        claims={"subject": "test-agent"},
        private_key="test-key",
        max_pending_traces=1,
        max_tool_entries_per_trace=1,
    )

    async def record() -> None:
        async def dispatch(trace_id: str, event: TraceEvent) -> None:
            task = asyncio.create_task(
                exporter.on_event(trace_id=trace_id, agent_name="test", event=event)
            )
            await task

        await dispatch("cancelled", TraceEvent("tool_call"))
        await dispatch("cancelled", TraceEvent("run_cancelled"))
        await dispatch("overflow", TraceEvent("tool_call"))
        await dispatch("overflow", TraceEvent("tool_call"))
        await dispatch("overflow", TraceEvent("run_completed"))

    asyncio.run(record())
    assert exporter._tool_entries == {}
    assert exporter.dropped_trace_count == 1
    assert list(tmp_path.glob("*.trace.json")) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"claims": []},
        {"claims": {"signature": "caller"}},
        {"claims": {}, "max_pending_traces": 0},
        {"claims": {}, "max_pending_traces": True},
        {"claims": {}, "max_tool_entries_per_trace": 0},
        {"claims": {}, "max_tool_entries_per_trace": 65537},
        {"claims": {}, "pending_trace_ttl_seconds": float("nan")},
        {"claims": {}, "pending_trace_ttl_seconds": 0},
    ],
)
def test_lf_trace_exporter_rejects_invalid_options(tmp_path: Any, kwargs: dict[str, Any]) -> None:
    from gabby.tracing import LFTraceExporter

    with pytest.raises(ValueError):
        LFTraceExporter(tmp_path, private_key="key", **kwargs)


def test_lf_trace_exporter_expiration_and_trace_validation(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gabby.tracing as tracing_module

    exporter = LFTraceExporter(
        tmp_path, claims={"subject": "agent"}, private_key="key", pending_trace_ttl_seconds=1
    )
    now = [100.0]
    monkeypatch.setattr(cast(Any, tracing_module).time, "monotonic", lambda: now[0])

    async def record() -> None:
        with pytest.raises(ValueError, match="trace_id"):
            await exporter.on_event(
                trace_id="invalid trace", agent_name="agent", event=TraceEvent("run_completed")
            )
        await exporter.on_event(
            trace_id="expired", agent_name="agent", event=TraceEvent("tool_call")
        )
        now[0] = 102.0
        await exporter.on_event(
            trace_id="current", agent_name="agent", event=TraceEvent("run_started")
        )
        await exporter.on_event(
            trace_id="expired", agent_name="agent", event=TraceEvent("run_completed")
        )
        await exporter.on_event(
            trace_id="current", agent_name="agent", event=TraceEvent("run_failed")
        )

    asyncio.run(record())
    assert exporter.dropped_trace_count == 1
    assert exporter._tool_entries == {}
    assert list(tmp_path.glob("*.trace.json")) == []


@pytest.mark.asyncio
async def test_composite_tracer_fans_out_and_sanitizes_exporter_errors() -> None:
    seen: list[str] = []

    class GoodTracer:
        async def on_event(self, **_: Any) -> None:
            seen.append("good")

    class BrokenTracer:
        async def on_event(self, **_: Any) -> None:
            seen.append("broken")
            raise RuntimeError("do not expose details")

    with pytest.raises(ValueError, match="one or more"):
        CompositeTracer()
    with pytest.raises(ValueError, match="one or more"):
        CompositeTracer(cast(Any, object()))

    composite = CompositeTracer(GoodTracer(), BrokenTracer())
    await composite.on_event(trace_id="trace", agent_name="agent", event=TraceEvent("run"))
    assert sorted(seen) == ["broken", "good"]
    assert composite.errors == {"RuntimeError": 1}
