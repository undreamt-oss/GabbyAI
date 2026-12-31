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

"""Reproducible local microbenchmarks for the v0.1.0 performance baseline."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from gabby import (
    Agent,
    AgentDefinition,
    Document,
    InMemoryBM25Retriever,
    ModelResponse,
    SandboxDefinition,
    SkillDefinition,
    Tool,
    ToolRegistry,
)
from gabby.sandbox import open_sandbox
from gabby.server import create_app


@dataclass
class Measurement:
    samples: int
    p50_ms: float
    p95_ms: float
    mean_ms: float
    throughput_ops_s: float
    memory_delta_bytes: int | None = None


class MockModel:
    """Provider returning deterministic responses without inference or network calls."""

    name = "benchmark-mock"

    def __init__(self, *, stream: bool = False) -> None:
        self.stream_enabled = stream

    async def complete(self, **_: Any) -> ModelResponse:
        return ModelResponse(content="benchmark response")

    async def stream(self, **_: Any) -> Any:
        from gabby import ModelStreamDelta

        yield ModelStreamDelta(content_delta="benchmark response")


class MockSandboxAdapter:
    """No-I/O adapter for measuring GabbyAI's sandbox setup orchestration only."""

    async def daemon_os(self, *, timeout: float) -> str:
        return "linux"

    async def validate_windows_sandbox_support(self, *, timeout: float) -> None:
        return None

    async def image_os(self, image: str, *, timeout: float) -> str | None:
        return "linux"

    async def pull_image(self, image: str, *, timeout: float) -> None:
        return None

    async def start_container(self, spec: Any, *, timeout: float) -> str:
        return "benchmark-container"

    async def exec(self, container_id: str, argv: Any, *, timeout: float, **kwargs: Any) -> Any:
        raise NotImplementedError

    async def read_archive(self, container_id: str, path: str, *, timeout: float) -> bytes:
        return b""

    async def write_archive(
        self, container_id: str, path: str, archive: bytes, *, timeout: float
    ) -> None:
        return None

    async def remove_container(self, container_id: str, *, timeout: float) -> None:
        return None

    async def aclose(self) -> None:
        return None


def definition(
    *, skills: bool = False, tools: list[str] | None = None, sandbox: Any = None
) -> AgentDefinition:
    return AgentDefinition(
        name="benchmark-agent",
        model={"provider": "fake", "model": "mock"},
        skills=["benchmark-skill@1.0.0"] if skills else [],
        tools=tools or [],
        policies={
            "max_steps": 2,
            "max_tool_calls": 1,
            "timeout_seconds": 10,
            "require_sandbox": sandbox is not None,
            "allowed_tools": tools or [],
        },
        sandbox=sandbox,
    )


def percentile(samples: list[float], q: float) -> float:
    ordered = sorted(samples)
    position = (len(ordered) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def summarize(samples: list[float], *, memory_delta_bytes: int | None = None) -> Measurement:
    mean = statistics.fmean(samples)
    return Measurement(
        samples=len(samples),
        p50_ms=percentile(samples, 0.50) * 1000,
        p95_ms=percentile(samples, 0.95) * 1000,
        mean_ms=mean * 1000,
        throughput_ops_s=1 / mean if mean else 0,
        memory_delta_bytes=memory_delta_bytes,
    )


async def timed(
    operation: Callable[[], Awaitable[Any]], iterations: int, warmup: int
) -> Measurement:
    for _ in range(warmup):
        await operation()
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        await operation()
        samples.append(time.perf_counter() - started)
    tracemalloc.start()
    before, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    await operation()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return summarize(samples, memory_delta_bytes=max(0, peak - before))


async def construction(iterations: int, warmup: int) -> Measurement:
    model = MockModel()

    async def once() -> None:
        agent = Agent(definition(), model=model)
        await agent.aclose()

    return await timed(once, iterations, warmup)


async def skill_resolution(iterations: int, warmup: int) -> Measurement:
    model = MockModel()
    skills = {
        "benchmark-skill": SkillDefinition(
            name="benchmark-skill", version="1.0.0", instructions="Use benchmark fixtures."
        )
    }

    async def once() -> None:
        agent = Agent(definition(skills=True), model=model, skill_registry=skills)
        await agent.aclose()

    return await timed(once, iterations, warmup)


async def retrieval(iterations: int, warmup: int) -> Measurement:
    retriever = InMemoryBM25Retriever(
        [
            Document(
                text=(
                    f"Policy document {index} covers refunds, billing, account access, "
                    "and service conditions."
                ),
                source=f"doc-{index}.md",
                metadata={"tenant": index % 10},
            )
            for index in range(1000)
        ]
    )

    async def once() -> None:
        await retriever.retrieve("billing refund policy", limit=5, filters={"tenant": 3})

    return await timed(once, iterations, warmup)


async def tool_dispatch(iterations: int, warmup: int) -> Measurement:
    async def handler(*, item: str) -> dict[str, str]:
        return {"item": item}

    registry = ToolRegistry()
    registry.register(
        Tool(
            name="lookup",
            description="Lookup fixture item",
            parameters={
                "type": "object",
                "properties": {"item": {"type": "string"}},
                "required": ["item"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=handler,
        )
    )

    class ToolModel(MockModel):
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, **_: Any) -> ModelResponse:
            self.calls += 1
            if self.calls % 2:
                return ModelResponse(
                    tool_calls=[
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": '{"item":"fixture"}'},
                        }
                    ]
                )
            return ModelResponse(content="done")

    model = ToolModel()
    agent = Agent(definition(tools=["lookup"]), model=model, tools=registry)

    async def once() -> None:
        await agent.arun("lookup fixture")

    result = await timed(once, iterations, warmup)
    await agent.aclose()
    return result


async def sse_ttfe(iterations: int, warmup: int) -> Measurement:
    agent = Agent(definition(), model=MockModel(stream=True))
    app = create_app(agent, allow_unauthenticated=True)

    async def once() -> None:
        payload = json.dumps({"input": "measure first event"}).encode()
        events: asyncio.Queue[MutableMapping[str, Any]] = asyncio.Queue()
        delivered = False

        async def receive() -> dict[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await asyncio.Future()
            return {"type": "http.disconnect"}

        async def send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.body" and message.get("body"):
                await events.put(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/agents/benchmark-agent/stream",
            "raw_path": b"/v1/agents/benchmark-agent/stream",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 12345),
            "server": ("test", 80),
        }
        await app(scope, receive, send)
        await events.get()

    return await timed(once, iterations, warmup)


async def sandbox_startup(iterations: int, warmup: int) -> Measurement:
    sandbox = SandboxDefinition(
        engine="custom",
        adapter="custom",
        image="local/mock:1",
        keepalive_argv=("sleep", "infinity"),
        process_limit=64,
    )
    adapter = MockSandboxAdapter()

    async def once() -> None:
        async with open_sandbox(
            sandbox, deadline=asyncio.get_running_loop().time() + 10, adapter=adapter
        ):
            pass

    return await timed(once, iterations, warmup)


async def concurrent_memory(concurrency: int, warmup: int) -> dict[str, Any]:
    model = MockModel()
    agent = Agent(definition(), model=model)

    async def one_run() -> None:
        await agent.arun("concurrent memory fixture " + "x" * 2048)

    for _ in range(warmup):
        await one_run()
    tracemalloc.start()
    tracemalloc.reset_peak()
    before, _ = tracemalloc.get_traced_memory()
    started = time.perf_counter()
    await asyncio.gather(*(one_run() for _ in range(concurrency)))
    elapsed = time.perf_counter() - started
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    await agent.aclose()
    return {
        "concurrency": concurrency,
        "completed_runs": concurrency,
        "wall_ms": elapsed * 1000,
        "throughput_runs_s": concurrency / elapsed if elapsed else 0,
        "python_heap_peak_delta_bytes": max(0, peak - before),
        "python_heap_retained_delta_bytes": max(0, current - before),
        "peak_delta_per_concurrent_run_bytes": max(0, peak - before) // concurrency,
    }


def cold_process_construction(iterations: int) -> Measurement:
    source_root = Path(__file__).resolve().parents[1] / "src"
    child = (
        "from gabby import Agent, AgentDefinition\n"
        "model = type('M', (), {'name': 'mock', 'complete': lambda self, **kw: None})()\n"
        "Agent(AgentDefinition(name='cold', model={'provider': 'fake', 'model': 'mock'}), "
        "model=model)\n"
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(source_root) + os.pathsep + environment.get("PYTHONPATH", "")
    samples: list[float] = []
    for _ in range(min(iterations, 20)):
        started = time.perf_counter()
        subprocess.run(
            [sys.executable, "-c", child],
            cwd=source_root.parent,
            env=environment,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        samples.append(time.perf_counter() - started)
    return summarize(samples)


async def run(iterations: int, warmup: int, concurrency: int) -> dict[str, Any]:
    operations: dict[str, Callable[[], Awaitable[Measurement]]] = {
        "agent_construction_warm": lambda: construction(iterations, warmup),
        "skill_resolution_warm": lambda: skill_resolution(iterations, warmup),
        "retrieval_1000_documents_filter_10_percent": lambda: retrieval(iterations, warmup),
        "tool_dispatch_one_host_tool_and_two_mock_model_round_trips": lambda: tool_dispatch(
            iterations, warmup
        ),
        "sse_in_process_asgi_time_to_first_body_event": lambda: sse_ttfe(iterations, warmup),
        "sandbox_startup_mock_adapter_no_engine_or_image_io": lambda: sandbox_startup(
            iterations, warmup
        ),
    }
    results = {name: asdict(await operation()) for name, operation in operations.items()}
    results["cold_process_start_import_and_agent_construction"] = asdict(
        cold_process_construction(iterations)
    )
    results["concurrent_runs_memory"] = await concurrent_memory(concurrency, warmup)
    return {
        "version": "v0.1.0",
        "environment": {
            "python": sys.version,
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "iterations": iterations,
            "warmup_iterations": warmup,
            "concurrency": concurrency,
            "model": "deterministic in-process mock; no network or inference",
        },
        "results": results,
        "limitations": [
            "Sandbox startup uses a mock adapter; daemon, image pull, and engine are excluded.",
            "SSE TTFE uses in-process ASGI; sockets, proxies, and network buffering are excluded.",
            "Memory is Python heap peak via tracemalloc; native allocations and RSS are excluded.",
            "Tool dispatch uses one host handler and two low-latency mock model round trips.",
        ],
    }


def markdown(report: dict[str, Any]) -> str:
    environment = report["environment"]
    rows = [
        "# v0.1.0 performance baseline",
        "",
        f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}",
        "",
        f"Environment: Python {platform.python_version()}, {platform.platform()}, "
        f"CPUs={os.cpu_count()}, "
        f"iterations={environment['iterations']}, warmup={environment['warmup_iterations']}, "
        f"concurrency={environment['concurrency']}.",
        "All model interactions use a deterministic in-process mock.",
        "",
        "| Benchmark | Samples | p50 | p95 | Mean | Throughput | Heap delta |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, result in report["results"].items():
        if "p50_ms" in result:
            rows.append(
                f"| {name} | {result['samples']} | {result['p50_ms']:.3f} | "
                f"{result['p95_ms']:.3f} | {result['mean_ms']:.3f} | "
                f"{result['throughput_ops_s']:.1f} | "
                f"{result.get('memory_delta_bytes', 'n/a')} |"
            )
        else:
            rows.append(
                f"| {name} | {result['completed_runs']} | n/a | n/a | {result['wall_ms']:.3f} | "
                f"{result['throughput_runs_s']:.1f} | "
                f"{result['python_heap_peak_delta_bytes']} bytes peak |"
            )
    rows.extend(["", "## Scope and limitations", ""])
    rows.extend(f"- {limitation}" for limitation in report["limitations"])
    return "\n".join(rows) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--output", type=Path, default=Path("docs/performance/v0.1.0-baseline.md"))
    args = parser.parse_args()
    if args.iterations < 2 or args.warmup < 0 or args.concurrency < 1:
        parser.error("iterations must be >=2, warmup >=0, and concurrency >=1")
    report = asyncio.run(run(args.iterations, args.warmup, args.concurrency))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(markdown(report), encoding="utf-8")
    args.output.with_suffix(".json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(args.output)
    print(args.output.with_suffix(".json"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
