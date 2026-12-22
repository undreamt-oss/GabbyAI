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

"""Tenant-bound HTTP routes with an explicit, bounded model selection."""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from fastapi import FastAPI, HTTPException
from starlette.requests import Request
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from .agent import Agent
from .auth import Authenticator, Principal
from .server import (
    DEFAULT_AUTHENTICATOR_TIMEOUT_SECONDS,
    DEFAULT_MAX_HTTP_REQUEST_BYTES,
    DEFAULT_MAX_HTTP_RESPONSE_BYTES,
    DEFAULT_REQUEST_BODY_TIMEOUT_SECONDS,
    _RunCapacity,
    create_app,
)

_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_MAX_ROUTES = 128
_MAX_MODELS_PER_ROUTE = 16
_MAX_MODEL_BINDINGS = 256
_MODEL_HEADER = b"x-gabby-model"
_SELECTION_ERROR_STATE = "_gabby_route_selection_error"


def _validate_segment(value: object, *, name: str) -> str:
    if not isinstance(value, str) or _SEGMENT.fullmatch(value) is None:
        raise ValueError(f"{name} must be a 1–64 character URL-safe identifier")
    return value


def _validate_scopes(value: object, *, name: str) -> tuple[str, ...]:
    if not isinstance(value, tuple):
        raise ValueError(f"{name} must be a tuple of scope tokens")
    try:
        scopes = frozenset(value)
        Principal("route-validation", scopes)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain valid scope tokens") from exc
    if len(scopes) != len(value):
        raise ValueError(f"{name} must not contain duplicate scopes")
    return value


@dataclass(frozen=True)
class TenantRoute:
    """One tenant's named agent route and its approved model aliases.

    All model variants share the same resolved agent contract except for model configuration.
    A distinct :class:`Agent` instance is required for every tenant/route/model binding.
    """

    tenant_id: str
    name: str
    models: Mapping[str, Agent]
    default_model: str | None = None
    run_scopes: tuple[str, ...] = ()
    stream_scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_segment(self.tenant_id, name="tenant_id")
        _validate_segment(self.name, name="route name")
        _validate_scopes(self.run_scopes, name="run_scopes")
        _validate_scopes(self.stream_scopes, name="stream_scopes")
        if (
            not isinstance(self.models, Mapping)
            or not 1 <= len(self.models) <= _MAX_MODELS_PER_ROUTE
        ):
            raise ValueError(f"models must contain 1–{_MAX_MODELS_PER_ROUTE} model aliases")
        models: dict[str, Agent] = {}
        contract: Any = None
        for alias, agent in self.models.items():
            _validate_segment(alias, name="model alias")
            if not isinstance(agent, Agent):
                raise ValueError("each model alias must reference a constructed Agent")
            _validate_segment(agent.definition.name, name="agent name")
            if any(agent is existing for existing in models.values()):
                raise ValueError("each model alias requires a distinct Agent instance")
            model_contract = replace(agent.definition, model={}, source_path=None)
            if contract is not None and model_contract != contract:
                raise ValueError("model variants on one route must share the same agent contract")
            contract = model_contract
            models[alias] = agent
        if self.default_model is not None and self.default_model not in models:
            raise ValueError("default_model must name a configured model alias")
        object.__setattr__(self, "models", MappingProxyType(models))


class _TenantAuthenticator:
    """Bind an already authenticated principal to one configured tenant."""

    def __init__(self, authenticator: Authenticator, tenant_id: str) -> None:
        self._authenticator = authenticator
        self._tenant_id = tenant_id

    async def authenticate(self, request: Request) -> Principal | None:
        principal = await self._authenticator.authenticate(request)
        if isinstance(principal, Principal) and principal.tenant_id == self._tenant_id:
            return principal
        return None


class _ModelDispatch:
    """Select a configured model without reading or changing the request body."""

    def __init__(self, route: TenantRoute, apps: Mapping[str, FastAPI], operation: str) -> None:
        self._route = route
        self._apps = apps
        self._operation = operation

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        values = [
            value for name, value in scope.get("headers", ()) if name.lower() == _MODEL_HEADER
        ]
        selection_error: tuple[int, str] | None = None
        if len(values) > 1:
            selection_error = (400, "X-Gabby-Model must appear once")
            alias = next(iter(self._apps))
        elif values:
            try:
                alias = values[0].decode("ascii")
            except UnicodeDecodeError:
                alias = ""
            if _SEGMENT.fullmatch(alias) is None:
                selection_error = (400, "X-Gabby-Model is invalid")
        elif self._route.default_model is not None:
            alias = self._route.default_model
        elif len(self._apps) == 1:
            alias = next(iter(self._apps))
        else:
            selection_error = (400, "X-Gabby-Model is required")
            alias = next(iter(self._apps))
        app = self._apps.get(alias)
        if app is None:
            if selection_error is None:
                selection_error = (404, "model alias not found")
            alias = next(iter(self._apps))
            app = self._apps[alias]
        agent = self._route.models[alias]
        child_scope = dict(scope)
        child_path = f"/v1/agents/{agent.definition.name}/{self._operation}"
        child_scope["path"] = child_path
        child_scope["raw_path"] = child_path.encode("ascii")
        child_scope["root_path"] = ""
        child_scope["path_params"] = {}
        child_scope["state"] = dict(scope.get("state", {}))
        child_scope["state"][_SELECTION_ERROR_STATE] = selection_error
        await app(child_scope, receive, send)


def _reject_invalid_model_selection(request: Request) -> None:
    error = request.scope.get("state", {}).get(_SELECTION_ERROR_STATE)
    if error is not None:
        status, detail = error
        raise HTTPException(status_code=status, detail=detail)


def create_multi_tenant_app(
    routes: Sequence[TenantRoute],
    *,
    authenticator: Authenticator,
    max_request_bytes: int = DEFAULT_MAX_HTTP_REQUEST_BYTES,
    request_body_timeout_seconds: float = DEFAULT_REQUEST_BODY_TIMEOUT_SECONDS,
    authenticator_timeout_seconds: float = DEFAULT_AUTHENTICATOR_TIMEOUT_SECONDS,
    max_response_bytes: int = DEFAULT_MAX_HTTP_RESPONSE_BYTES,
    max_concurrent_runs: int = 8,
    max_concurrent_runs_per_tenant: int | None = None,
    max_resumable_streams_per_model: int | None = None,
    stream_session_ttl_seconds: float = 600.0,
    stream_journal_directory: str | Path | None = None,
) -> FastAPI:
    """Serve many tenant routes, with one or more selectable model variants per route.

    The host supplies a trusted authenticator that returns a signed or otherwise verified
    ``Principal.tenant_id``. Each model uses the existing bounded single-agent HTTP app.
    ``X-Gabby-Model`` selects an alias when a route has multiple models and no default.
    Optional SQLite journals use a separate stable file per tenant/route/model binding.
    ``max_concurrent_runs_per_tenant`` applies across all bindings for one tenant while
    ``max_concurrent_runs`` remains the shared process-wide cap.
    """
    if not isinstance(routes, Sequence) or isinstance(routes, (str, bytes)):
        raise ValueError("routes must be a sequence of TenantRoute entries")
    if not 1 <= len(routes) <= _MAX_ROUTES:
        raise ValueError(f"routes must contain 1–{_MAX_ROUTES} entries")
    if not callable(getattr(authenticator, "authenticate", None)):
        raise ValueError("authenticator must provide an async authenticate() method")
    if (
        isinstance(max_concurrent_runs, bool)
        or not isinstance(max_concurrent_runs, int)
        or max_concurrent_runs < 1
    ):
        raise ValueError("max_concurrent_runs must be a positive integer")
    if max_concurrent_runs_per_tenant is not None and (
        isinstance(max_concurrent_runs_per_tenant, bool)
        or not isinstance(max_concurrent_runs_per_tenant, int)
        or max_concurrent_runs_per_tenant < 1
        or max_concurrent_runs_per_tenant > max_concurrent_runs
    ):
        raise ValueError(
            "max_concurrent_runs_per_tenant must be a positive integer no greater than "
            "max_concurrent_runs"
        )
    if stream_journal_directory is not None and (
        not isinstance(stream_journal_directory, (str, Path))
        or not str(stream_journal_directory).strip()
    ):
        raise ValueError("stream_journal_directory must be a non-empty path")

    seen_routes: set[tuple[str, str]] = set()
    seen_agents: set[int] = set()
    shared_run_capacity = _RunCapacity(max_concurrent_runs)
    shared_request_capacity = _RunCapacity(max_concurrent_runs)
    tenant_run_capacities: dict[str, _RunCapacity] = {}
    tenant_request_capacities: dict[str, _RunCapacity] = {}
    tenant_run_limit = (
        max_concurrent_runs
        if max_concurrent_runs_per_tenant is None
        else max_concurrent_runs_per_tenant
    )
    child_apps: list[FastAPI] = []
    bindings: list[tuple[TenantRoute, Mapping[str, FastAPI]]] = []
    for route in routes:
        if not isinstance(route, TenantRoute):
            raise ValueError("routes must contain TenantRoute entries")
        key = (route.tenant_id, route.name)
        if key in seen_routes:
            raise ValueError("tenant route names must be unique")
        seen_routes.add(key)
        if route.tenant_id not in tenant_run_capacities:
            tenant_run_capacities[route.tenant_id] = _RunCapacity(
                tenant_run_limit, parent=shared_run_capacity
            )
            tenant_request_capacities[route.tenant_id] = _RunCapacity(
                tenant_run_limit, parent=shared_request_capacity
            )
        children: dict[str, FastAPI] = {}
        for alias, agent in route.models.items():
            if id(agent) in seen_agents:
                raise ValueError("an Agent instance cannot be shared across route bindings")
            seen_agents.add(id(agent))
            if len(seen_agents) > _MAX_MODEL_BINDINGS:
                raise ValueError(f"routes cannot contain more than {_MAX_MODEL_BINDINGS} models")
            journal_path: Path | None = None
            if stream_journal_directory is not None:
                identity = f"{route.tenant_id}\0{route.name}\0{alias}"
                filename = hashlib.sha256(identity.encode("utf-8")).hexdigest() + ".sqlite3"
                journal_path = Path(stream_journal_directory) / filename
            child = create_app(
                agent,
                max_request_bytes=max_request_bytes,
                request_body_timeout_seconds=request_body_timeout_seconds,
                authenticator_timeout_seconds=authenticator_timeout_seconds,
                max_response_bytes=max_response_bytes,
                max_concurrent_runs=max_concurrent_runs,
                max_resumable_streams=max_resumable_streams_per_model,
                stream_session_ttl_seconds=stream_session_ttl_seconds,
                stream_journal_path=journal_path,
                authenticator=_TenantAuthenticator(authenticator, route.tenant_id),
                run_scopes=route.run_scopes,
                stream_scopes=route.stream_scopes,
                request_guard=_reject_invalid_model_selection,
                shared_run_capacity=tenant_run_capacities[route.tenant_id],
                shared_resumable_request_capacity=tenant_request_capacities[route.tenant_id],
            )
            children[alias] = child
            child_apps.append(child)
        bindings.append((route, MappingProxyType(children)))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            for child in child_apps:
                await stack.enter_async_context(child.router.lifespan_context(child))
            yield

    app = FastAPI(title="GabbyAI Multi-Tenant Agent API", version="1.0.0", lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    for route, bound_apps in bindings:
        prefix = f"/v1/tenants/{route.tenant_id}/routes/{route.name}"
        for operation in ("run", "stream"):
            app.router.routes.append(
                Route(
                    f"{prefix}/{operation}",
                    endpoint=_ModelDispatch(route, bound_apps, operation),
                    methods=["POST"],
                )
            )
    return app
