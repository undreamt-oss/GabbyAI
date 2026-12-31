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

"""Tenant and model route selection across the existing HTTP execution boundary."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.requests import Request

from gabby.agent import Agent
from gabby.auth import Principal
from gabby.client import GabbyClient
from gabby.config import AgentDefinition
from gabby.models import ModelResponse, ModelStreamDelta
from gabby.routing import TenantRoute, create_multi_tenant_app
from gabby.server import create_app


class RecordingModel:
    name = "recording"

    def __init__(self, label: str) -> None:
        self.label = label
        self.calls: list[str] = []

    async def complete(self, *, model: str, **_: Any) -> ModelResponse:
        self.calls.append(model)
        return ModelResponse(content=self.label)

    async def stream(self, *, model: str, **_: Any) -> Any:
        self.calls.append(model)
        yield ModelStreamDelta(content_delta=self.label)


class TokenAuthenticator:
    def __init__(self) -> None:
        self.tokens = {
            "Bearer acme": Principal("alice", frozenset({"agent:run"}), "acme"),
            "Bearer acme-limited": Principal("bob", tenant_id="acme"),
            "Bearer beta": Principal("alice", frozenset({"agent:run"}), "beta"),
        }

    async def authenticate(self, request: Request) -> Principal | None:
        return self.tokens.get(request.headers.get("authorization", ""))


def make_agent(label: str, *, name: str = "assistant", instructions: str = "Be concise") -> Agent:
    return Agent(
        AgentDefinition(
            name=name,
            model={"provider": "fake", "model": label},
            instructions=instructions,
            policies={"max_steps": 1, "timeout_seconds": 2},
        ),
        model=RecordingModel(label),
    )


@pytest.mark.asyncio
async def test_one_tenant_route_selects_two_models_without_cross_tenant_access() -> None:
    fast = make_agent("fast")
    careful = make_agent("careful")
    beta = make_agent("beta")
    app = create_multi_tenant_app(
        [
            TenantRoute(
                "acme",
                "support",
                {"fast": fast, "careful": careful},
                run_scopes=("agent:run",),
            ),
            TenantRoute("beta", "support", {"standard": beta}),
        ],
        authenticator=TokenAuthenticator(),
    )
    path = "/v1/tenants/acme/routes/support/run"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        fast_response = await client.post(
            path,
            headers={"Authorization": "Bearer acme", "X-Gabby-Model": "fast"},
            json={"input": "hello"},
        )
        careful_response = await client.post(
            path,
            headers={"Authorization": "Bearer acme", "X-Gabby-Model": "careful"},
            json={"input": "hello"},
        )
        beta_response = await client.post(
            "/v1/tenants/beta/routes/support/run",
            headers={"Authorization": "Bearer beta"},
            json={"input": "hello"},
        )
        cross_tenant = await client.post(
            "/v1/tenants/beta/routes/support/run",
            headers={"Authorization": "Bearer acme"},
            json={"input": "hello"},
        )
        missing_scope = await client.post(
            path,
            headers={"Authorization": "Bearer acme-limited", "X-Gabby-Model": "fast"},
            json={"input": "hello"},
        )
        missing_model = await client.post(
            path, headers={"Authorization": "Bearer acme"}, json={"input": "hello"}
        )
        unknown_model = await client.post(
            path,
            headers={"Authorization": "Bearer acme", "X-Gabby-Model": "unapproved"},
            json={"input": "hello"},
        )
        unauthorized_unknown_model = await client.post(
            path,
            headers={"Authorization": "Bearer beta", "X-Gabby-Model": "unapproved"},
            json={"input": "hello"},
        )
        legacy_path = await client.post(
            "/v1/agents/assistant/run",
            headers={"Authorization": "Bearer acme"},
            json={"input": "hello"},
        )

    assert fast_response.status_code == 200, fast_response.text
    assert fast_response.json()["output"] == "fast"
    assert careful_response.status_code == 200, careful_response.text
    assert careful_response.json()["output"] == "careful"
    assert beta_response.status_code == 200, beta_response.text
    assert beta_response.json()["output"] == "beta"
    fast_model, careful_model, beta_model = fast.model, careful.model, beta.model
    assert isinstance(fast_model, RecordingModel)
    assert isinstance(careful_model, RecordingModel)
    assert isinstance(beta_model, RecordingModel)
    assert fast_model.calls == ["fast"]
    assert careful_model.calls == ["careful"]
    assert beta_model.calls == ["beta"]
    assert cross_tenant.status_code == 401
    assert missing_scope.status_code == 403
    assert missing_model.status_code == 400
    assert unknown_model.status_code == 404
    assert unauthorized_unknown_model.status_code == 401
    assert legacy_path.status_code == 404


@pytest.mark.asyncio
async def test_model_route_rejects_ambiguous_headers_and_preserves_body_limits() -> None:
    app = create_multi_tenant_app(
        [TenantRoute("acme", "support", {"one": make_agent("one"), "two": make_agent("two")})],
        authenticator=TokenAuthenticator(),
        max_request_bytes=100,
    )
    path = "/v1/tenants/acme/routes/support/run"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        duplicate = await client.post(
            path,
            headers=[
                ("Authorization", "Bearer acme"),
                ("X-Gabby-Model", "one"),
                ("X-Gabby-Model", "two"),
            ],
            json={"input": "hello"},
        )
        oversized = await client.post(
            path,
            headers={"Authorization": "Bearer acme", "X-Gabby-Model": "one"},
            json={"input": "x" * 200},
        )
    assert duplicate.status_code == 400
    assert oversized.status_code == 413


@pytest.mark.asyncio
async def test_model_route_streams_and_scopes_resumable_sessions_per_model(tmp_path: Path) -> None:
    one = make_agent("one")
    two = make_agent("two")
    app = create_multi_tenant_app(
        [TenantRoute("acme", "support", {"one": one, "two": two})],
        authenticator=TokenAuthenticator(),
        stream_journal_directory=tmp_path,
    )
    path = "/v1/tenants/acme/routes/support/stream"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        first = await client.post(
            path,
            headers={
                "Authorization": "Bearer acme",
                "X-Gabby-Model": "one",
                "Idempotency-Key": "same-key",
            },
            json={"input": "hello"},
        )
        second = await client.post(
            path,
            headers={
                "Authorization": "Bearer acme",
                "X-Gabby-Model": "two",
                "Idempotency-Key": "same-key",
            },
            json={"input": "hello"},
        )
        replay = await client.post(
            path,
            headers={
                "Authorization": "Bearer acme",
                "X-Gabby-Model": "one",
                "Idempotency-Key": "same-key",
                "Last-Event-ID": "0",
            },
            json={"input": "hello"},
        )
    assert first.status_code == second.status_code == replay.status_code == 200
    assert '"output":"one"' in first.text
    assert '"output":"two"' in second.text
    assert replay.text == first.text
    one_model, two_model = one.model, two.model
    assert isinstance(one_model, RecordingModel)
    assert isinstance(two_model, RecordingModel)
    assert one_model.calls == ["one"]
    assert two_model.calls == ["two"]
    assert len(list(tmp_path.glob("*.sqlite3"))) == 2


def test_tenant_route_rejects_contract_drift_and_shared_agent_instances() -> None:
    shared = make_agent("one")
    with pytest.raises(ValueError, match="same agent contract"):
        TenantRoute(
            "acme",
            "support",
            {"one": shared, "two": make_agent("two", instructions="Different policy")},
        )
    with pytest.raises(ValueError, match="distinct Agent"):
        TenantRoute("acme", "support", {"one": shared, "two": shared})
    with pytest.raises(ValueError, match="cannot be shared"):
        create_multi_tenant_app(
            [
                TenantRoute("acme", "support", {"one": shared}),
                TenantRoute("beta", "support", {"one": shared}),
            ],
            authenticator=TokenAuthenticator(),
        )
    with pytest.raises(ValueError, match="unique"):
        create_multi_tenant_app(
            [
                TenantRoute("acme", "support", {"one": make_agent("one")}),
                TenantRoute("acme", "support", {"two": make_agent("two")}),
            ],
            authenticator=TokenAuthenticator(),
        )


def test_tenant_route_validates_identifiers_defaults_and_authenticator() -> None:
    with pytest.raises(ValueError, match="tenant_id"):
        TenantRoute("../other", "support", {"one": make_agent("one")})
    with pytest.raises(ValueError, match="model alias"):
        TenantRoute("acme", "support", {"bad/alias": make_agent("one")})
    with pytest.raises(ValueError, match="default_model"):
        TenantRoute("acme", "support", {"one": make_agent("one")}, default_model="two")
    with pytest.raises(ValueError, match="authenticator"):
        create_multi_tenant_app(
            [TenantRoute("acme", "support", {"one": make_agent("one")})],
            authenticator=None,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("scopes", "message"),
    [
        (["agent:run"], "tuple"),
        (("agent:run", "agent:run"), "duplicate"),
        (("bad scope",), "valid scope"),
    ],
)
def test_tenant_route_rejects_ambiguous_or_untrusted_scopes(scopes: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        TenantRoute("acme", "support", {"one": make_agent("one")}, run_scopes=scopes)


def test_tenant_route_rejects_invalid_model_catalogs_and_snapshots_valid_ones() -> None:
    with pytest.raises(ValueError, match="models must contain"):
        TenantRoute("acme", "support", {})
    with pytest.raises(ValueError, match="constructed Agent"):
        TenantRoute("acme", "support", {"one": object()})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="agent name"):
        TenantRoute("acme", "support", {"one": make_agent("one", name="bad/name")})

    original = {"one": make_agent("one")}
    route = TenantRoute("acme", "support", original)
    original["two"] = make_agent("two")
    assert set(route.models) == {"one"}


def test_multi_tenant_factory_rejects_invalid_route_and_capacity_configuration() -> None:
    route = TenantRoute("acme", "support", {"one": make_agent("one")})
    for routes, message in (("invalid", "sequence"), ([], "1–128"), ([None], "TenantRoute")):
        with pytest.raises(ValueError, match=message):
            create_multi_tenant_app(routes, authenticator=TokenAuthenticator())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="1–128"):
        create_multi_tenant_app([route] * 129, authenticator=TokenAuthenticator())
    for limit in (False, 0, "8"):
        with pytest.raises(ValueError, match="max_concurrent_runs"):
            create_multi_tenant_app(
                [route],
                authenticator=TokenAuthenticator(),
                max_concurrent_runs=limit,  # type: ignore[arg-type]
            )
    with pytest.raises(ValueError, match="stream_journal_directory"):
        create_multi_tenant_app(
            [route], authenticator=TokenAuthenticator(), stream_journal_directory=""
        )
    for argument in ("request_guard", "shared_run_capacity", "shared_resumable_request_capacity"):
        with pytest.raises(ValueError, match=argument):
            invalid_option: dict[str, Any] = {argument: "invalid"}
            create_app(
                make_agent("one"),
                allow_unauthenticated=True,
                **invalid_option,
            )


@pytest.mark.asyncio
async def test_default_model_and_invalid_header_are_checked_after_authentication() -> None:
    app = create_multi_tenant_app(
        [
            TenantRoute(
                "acme",
                "support",
                {"fast": make_agent("fast"), "detailed": make_agent("detailed")},
                default_model="detailed",
            )
        ],
        authenticator=TokenAuthenticator(),
    )
    path = "/v1/tenants/acme/routes/support/run"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        health = await client.get("/health")
        defaulted = await client.post(
            path, headers={"Authorization": "Bearer acme"}, json={"input": "hello"}
        )
        malformed = await client.post(
            path,
            headers=[(b"authorization", b"Bearer acme"), (b"x-gabby-model", b"\xff")],
            json={"input": "hello"},
        )
        unauthenticated_malformed = await client.post(
            path,
            headers=[(b"authorization", b"Bearer beta"), (b"x-gabby-model", b"\xff")],
            json={"input": "hello"},
        )
    assert health.json() == {"status": "ok"}
    assert defaulted.status_code == 200
    assert defaulted.json()["output"] == "detailed"
    assert malformed.status_code == 400
    assert unauthenticated_malformed.status_code == 401


@pytest.mark.asyncio
async def test_python_client_selects_tenant_route_model_and_clone_keeps_selection() -> None:
    app = create_multi_tenant_app(
        [TenantRoute("acme", "support", {"fast": make_agent("fast"), "deep": make_agent("deep")})],
        authenticator=TokenAuthenticator(),
    )
    async with (
        app.router.lifespan_context(app),
        GabbyClient(
            "http://localhost",
            tenant_id="acme",
            route_name="support",
            model_alias="deep",
            bearer_token="acme",
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        result = await client.arun("hello")
        streamed = [event async for event in client.astream("hello again")]
        async with client.clone() as cloned:
            cloned_result = await cloned.arun("hello again")
    assert result.output == cloned_result.output == "deep"
    assert any(
        event.type == "text_delta" and event.data.get("text") == "deep" for event in streamed
    )


def test_python_client_rejects_ambiguous_or_invalid_route_selection() -> None:
    with pytest.raises(ValueError, match="route_name"):
        GabbyClient("http://localhost", tenant_id="acme", route_name="../other")
    with pytest.raises(ValueError, match="agent_name cannot be combined"):
        GabbyClient("http://localhost", "assistant", tenant_id="acme", route_name="support")
    with pytest.raises(ValueError, match="model_alias requires"):
        GabbyClient("http://localhost", "assistant", model_alias="fast")
    with pytest.raises(ValueError, match="set model_alias or X-Gabby-Model"):
        GabbyClient(
            "http://localhost",
            tenant_id="acme",
            route_name="support",
            model_alias="fast",
            headers={"x-gabby-model": "deep"},
        )
    with pytest.raises(ValueError, match="agent_name"):
        GabbyClient("http://localhost")
    with pytest.raises(ValueError, match="tenant_id"):
        GabbyClient("http://localhost", route_name="support")
    with pytest.raises(ValueError, match="route_name"):
        GabbyClient("http://localhost", tenant_id="acme")
    with pytest.raises(ValueError, match="model_alias"):
        GabbyClient(
            "http://localhost", tenant_id="acme", route_name="support", model_alias="../bad"
        )


@pytest.mark.asyncio
async def test_multi_tenant_routes_share_a_process_execution_limit() -> None:
    class BlockingModel:
        name = "blocking"

        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def complete(self, **_: Any) -> ModelResponse:
            self.started.set()
            await self.release.wait()
            return ModelResponse(content="first")

    blocking = BlockingModel()
    first = Agent(
        AgentDefinition(
            name="first",
            model={"provider": "fake", "model": "first"},
            policies={"max_steps": 1, "timeout_seconds": 3},
        ),
        model=blocking,
    )
    second = make_agent("second", name="second")
    app = create_multi_tenant_app(
        [
            TenantRoute("acme", "first", {"one": first}),
            TenantRoute("acme", "second", {"one": second}),
        ],
        authenticator=TokenAuthenticator(),
        max_concurrent_runs=1,
    )
    headers = {"Authorization": "Bearer acme"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        first_task = asyncio.create_task(
            client.post("/v1/tenants/acme/routes/first/run", headers=headers, json={"input": "hi"})
        )
        await asyncio.wait_for(blocking.started.wait(), timeout=2)
        rejected = await client.post(
            "/v1/tenants/acme/routes/second/run", headers=headers, json={"input": "hi"}
        )
        blocking.release.set()
        first_result = await first_task
        after_release = await client.post(
            "/v1/tenants/acme/routes/second/run", headers=headers, json={"input": "hi"}
        )
    assert first_result.status_code == 200
    assert rejected.status_code == 429
    assert after_release.status_code == 200
