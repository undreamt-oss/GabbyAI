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

# v0.1.0 performance baseline

Generated: 2026-12-06 18:29:57 IST

Environment: Python 3.14.10, Linux-7.2.15+kali-amd64-x86_64-with-glibc2.43, CPUs=12, iterations=300, warmup=50, concurrency=16.
All model interactions use a deterministic in-process mock.

| Benchmark | Samples | p50 | p95 | Mean | Throughput | Heap delta |
|---|---:|---:|---:|---:|---:|---:|
| agent_construction_warm | 300 | 0.045 | 0.074 | 0.054 | 18378.1 | 8503 |
| skill_resolution_warm | 300 | 0.074 | 0.107 | 0.082 | 12209.3 | 10176 |
| retrieval_1000_documents_filter_10_percent | 300 | 0.090 | 0.103 | 0.092 | 10814.3 | 11238 |
| tool_dispatch_one_host_tool_and_two_mock_model_round_trips | 300 | 0.472 | 0.659 | 0.495 | 2020.0 | 29452 |
| sse_in_process_asgi_time_to_first_body_event | 300 | 0.073 | 0.835 | 0.243 | 4117.0 | 27090 |
| sandbox_startup_mock_adapter_no_engine_or_image_io | 300 | 0.006 | 0.006 | 0.006 | 172057.0 | 3486 |
| cold_process_start_import_and_agent_construction | 20 | 349.310 | 359.878 | 351.230 | 2.8 | None |
| concurrent_runs_memory | 16 | n/a | n/a | 15.520 | 1030.9 | 135578 bytes peak |

## Scope and limitations

- Sandbox startup uses a mock adapter; daemon, image pull, and engine are excluded.
- SSE TTFE uses in-process ASGI; sockets, proxies, and network buffering are excluded.
- Memory is Python heap peak via tracemalloc; native allocations and RSS are excluded.
- Tool dispatch uses one host handler and two low-latency mock model round trips.
