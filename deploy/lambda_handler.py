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

"""Single-agent AWS Lambda adapter for the hosted research example."""

from __future__ import annotations

import hmac
import os

from mangum import Mangum
from starlette.requests import Request

from gabby import Agent, BearerTokenAuthenticator, Principal, create_app


class _FunctionUrlAuthenticator:
    """Keep the AWS SigV4 Authorization header separate from GabbyAI's token."""

    def __init__(self) -> None:
        self._token = os.environ["GABBY_API_TOKEN"]
        BearerTokenAuthenticator(self._token)  # Validate the deployment-owned token.

    async def authenticate(self, request: Request) -> Principal | None:
        credential = request.headers.get("x-gabby-token")
        if (
            credential is not None
            and credential.isascii()
            and hmac.compare_digest(credential, self._token)
        ):
            return Principal("lambda-smoke")
        return None


def _create_handler() -> Mangum:
    agent = Agent.from_file(os.environ.get("GABBY_AGENT_CONFIG", "/var/task/agent.yaml"))
    app = create_app(
        agent,
        authenticator=_FunctionUrlAuthenticator(),
        max_concurrent_runs=2,
    )
    return Mangum(app, lifespan="off")


handler = _create_handler()
