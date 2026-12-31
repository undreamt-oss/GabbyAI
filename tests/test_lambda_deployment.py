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

"""Exercise the Lambda adapter without external model calls."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from pytest import MonkeyPatch


def test_lambda_adapter_health_and_authentication(monkeypatch: MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("GABBY_AGENT_CONFIG", str(root / "examples" / "hosted-agent.yaml"))
    monkeypatch.setenv("GABBY_API_TOKEN", "lambda-test-token")
    monkeypatch.setenv("MODEL_API_KEY", "unused-placeholder")
    spec = importlib.util.spec_from_file_location(
        "gabby_lambda_handler", root / "deploy" / "lambda_handler.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    context = SimpleNamespace(aws_request_id="test-request")
    base: dict[str, Any] = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/health",
        "rawQueryString": "",
        "headers": {"host": "lambda.test"},
        "requestContext": {
            "http": {
                "method": "GET",
                "path": "/health",
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "lambda-test",
            }
        },
        "isBase64Encoded": False,
    }
    assert module.handler(base, context)["statusCode"] == 200
    run = {
        **base,
        "rawPath": "/v1/agents/research-synthesizer/run",
        "routeKey": "POST /v1/agents/research-synthesizer/run",
        "requestContext": {
            "http": {
                **base["requestContext"]["http"],
                "method": "POST",
                "path": "/v1/agents/research-synthesizer/run",
            }
        },
        "body": "{}",
        "headers": {"host": "lambda.test", "content-type": "application/json"},
    }
    assert module.handler(run, context)["statusCode"] == 401
    run["headers"] = {**run["headers"], "authorization": "Bearer lambda-test-token"}
    assert module.handler(run, context)["statusCode"] == 401
    run["headers"] = {**run["headers"], "x-gabby-token": "lambda-test-token"}
    assert module.handler(run, context)["statusCode"] == 422
