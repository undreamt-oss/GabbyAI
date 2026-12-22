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

# GabbyAI project scorecard

This scorecard preserves a dated estimate against the long-term production-grade OSS objective.
Keep category weights fixed so reports remain comparable. Update a category only when implementation
or evidence changes; do not count roadmap items as delivered.

## Method

Each category is scored from 0–100 based on acceptance criteria that are implemented, documented,
and verified at the stated scope. A prototype or unit test for a narrower case earns partial credit.
The overall score is the sum of `weight × category score`, divided by 100. The score tracks product
readiness, not lines of code or test count. Fixed weights, category scores, and evidence summaries
are maintained in [`project-scorecard.toml`](https://github.com/undreamt-oss/gabby/blob/main/docs/project-scorecard.toml), the machine-readable source of
truth for the **historical** assessment below. Validate it and this report with
`python scripts/check_scorecard.py`; CI runs the same check. The historical weighted percentage is
not a current v0.1.0 readiness rating.

## Current v0.1.0 status (2026-12-07)

| Capability class | Evidence on the merged main tree | Remaining release evidence |
|---|---|---|
| Core | Stateless runtime, policy-checked tool loop, Python/API contracts, local retrieval, and source skills are implemented. The merged beta-version commit passed all 12 Python platform jobs, four quality jobs, and a non-publishing release rehearsal with distribution attestations. | Repeat and review the gates on the future stable-version release commit before tagging. |
| Optional | Authentication, signing, sandboxing, MCP, tracing, audit, embedded routing, and host extensions have implementations and configuration guides. Starter source packs validate; temporary-key package verification and installation passed locally. | Verify the actual published assets against a separately trusted publisher key; run deployment-specific security and integration acceptance. |
| Experimental | Generated TypeScript, Go, and Rust SDK sources, warm sandbox pool, starter packs, and public interfaces outside the named beta-supported v0.1.x set are present. The merged beta-version commit passed hosted SDK, Linux sandbox, and Compose/Nginx gates in both CI and the release rehearsal. | Repeat the gates on the future stable-version release commit and run live acceptance for each claimed provider, platform, engine, and deployment. |
| Host-owned | GabbyAI exposes hooks and reference deployments for authentication, tenant routing, storage, retrieval, approvals, and telemetry. | The application must supply identity, tenant-safe resources, credentials, durable state, fleet-wide quotas, TLS, monitoring, and operational response. |

See the [feature classification](FEATURES.md#capability-classification),
[v0.1.x contract](API_STABILITY.md), and [roadmap](ROADMAP_DETAILS.md). No current weighted readiness score
has been assigned; the percentages below remain a dated assessment.

### Release evidence reviewed on 2026-12-07

Merged `main` commit `114aed24b95ce275b1a591be64641384342c5f74` passed
[CI](https://github.com/undreamt-oss/GabbyAI/actions/runs/47689681697),
[CodeQL](https://github.com/undreamt-oss/GabbyAI/actions/runs/47689681676), and
[OpenSSF Scorecard](https://github.com/undreamt-oss/GabbyAI/actions/runs/47689681726).
Its manual [Release rehearsal](https://github.com/undreamt-oss/GabbyAI/actions/runs/47690128079)
passed the 12 Python platform jobs, four quality jobs, TypeScript/Go/Rust SDK checks, live Linux
Docker/Podman sandbox checks, Compose/Nginx validation, distribution build, clean-target wheel
import, and provenance and runtime SBOM attestation jobs. The downloaded wheel and source archive
passed `scripts/check_package.py`; `gh attestation verify` accepted both distributions' SLSA
provenance and CycloneDX SBOM attestations. Provenance identifies the same merged commit and
rehearsal run. The downloaded CycloneDX 1.5 SBOM identifies `gabby-ai` version `0.1.0b5` and 26
dependency components. The PyPI `publish` and GitHub `release-assets` jobs were skipped. This is
pre-release evidence for a beta-version commit, not verification of the future stable release
commit, the external publisher settings, or any production deployment.

### Earlier release evidence reviewed on 2026-12-06

The merged readiness commit `0c19cdf5f2526eed4302a6a3ec9505c2d40733f7` exposed a
[Windows Python 3.14 CI failure](https://github.com/undreamt-oss/GabbyAI/actions/runs/47676773911)
in SQLite stream replay: a read could observe event rows before the producer finished, then observe
the finished flag afterward and stop before replaying the final events. The follow-up readiness
branch reads both values from one SQLite statement and keeps PyPI publishing gated on successful
release asset packaging. Its local Linux/Python 3.14 suite passed with **1,709 passed and 27
opt-in skips**, including a deterministic replay regression; Ruff, mypy, workflow checks, and
package archive checks passed. The follow-up merged commit
`2b5eaa87262c7b72dffde86b8c0dce6ad7ecca1f` has successful
[CI](https://github.com/undreamt-oss/GabbyAI/actions/runs/47678729968),
[CodeQL](https://github.com/undreamt-oss/GabbyAI/actions/runs/47678730012), and
[OpenSSF Scorecard](https://github.com/undreamt-oss/GabbyAI/actions/runs/47678729870) runs.
The CI run passed its 12 Python platform jobs, quality checks, live Linux Docker/Podman sandbox,
Compose/Nginx, and TypeScript, Go, and Rust SDK jobs. It is still a beta-version commit rather
than the exact stable release commit, and its push did not run the tag-only attestation jobs.

The merged `main` commit `0570c2316cfb9b96477491ab498fecee60fd2774` has successful
[CI](https://github.com/undreamt-oss/GabbyAI/actions/runs/47662664638),
[CodeQL](https://github.com/undreamt-oss/GabbyAI/actions/runs/47662664570), and
[OpenSSF Scorecard](https://github.com/undreamt-oss/GabbyAI/actions/runs/47662664653) runs.
The earlier documentation commit `c269c226a93e84128b1939eddeb5a0e3a50c7ce4` also has a
successful [CI run](https://github.com/undreamt-oss/GabbyAI/actions/runs/47645711812),
including Python platform, quality, live Linux sandbox, and Compose jobs. Neither commit declares
the final `0.1.0` version or is a stable release tag.

The existing `v0.1.0b5` [release run](https://github.com/undreamt-oss/GabbyAI/actions/runs/43759176915)
published to PyPI and passed its platform, sandbox, quality, build, and Compose jobs, but the
client SDK job failed with HTTP 422 while adding assets to an immutable GitHub release. The
published GitHub release has no assets. The `pypi` GitHub environment currently has no reviewer
protection or deployment branch policy, and the only active repository ruleset targets the default
branch. Those settings need correction and independent verification before a stable tag.

On the upstream-based readiness branch before PR review, a local Linux Python 3.14 run completed
with **1,708 passed and 27 opt-in skips**. Ruff, mypy, lockfile, package archive, clean-target
wheel import, documentation, workflow, and license checks passed. The Python and npm dependency
audits reported no known vulnerabilities. TypeScript protocol tests, Go tests and vet, and all six
live Podman CLI/API sandbox cases passed. The local host has no usable Rust toolchain or Docker
daemon; those checks require the PR CI runners. These local results are working-tree evidence, not
results from the exact future release commit.

This evidence does not cover live macOS or Windows container isolation, provider or reranker
quality on representative data, or any host deployment's tenant boundaries. Those remain explicit
acceptance work rather than completed release gates.

## Historical snapshot (2026-10-03)

This scorecard is a historical snapshot. Its percentages and evidence describe an earlier tree and
are not a score or inventory of the current project. Use the current, criterion-by-criterion
[OpenSSF practice audit](OPENSSF_AUDIT.md) for present evidence and outstanding verification.

| Category | Weight | Score | Main evidence and remaining work |
|---|---:|---:|---|
| Architecture and contracts | 15% | 95% | Async core, stateless contract, policies with a run-scoped injectable policy-engine factory and typed async authorization contract, with principal delivery, denial, sanitization, and run-deadline tests, immutable resolved plan with shared YAML/programmatic definition and skill validation, bounded finite-JSON configuration snapshots that reject cycles, unsupported objects, excessive depth and size, construction-time global instructions with explicit precedence, fail-closed unknown-key checks for GabbyAI-owned configuration, `/v1` boundary, durable fenced writer ownership for hybrid index generations, request-scoped ToolContext with construction-validated per-tool environment resource grants, matching bounded HTTP/embedded run-input validation with JSON-normalized request snapshots, mandatory input/output JSON Schemas validated at construction and runtime, stable ToolErrorCode contracts across observations, traces, and SSE, and a named v1 core Python export contract with package-root regression coverage exist. Behavioral contract tests for all promised lifecycle and failure semantics, exact optional integration support per release, and v1.0 release-note confirmation remain. |
| Agent runtime and skills | 20% | 99% | Tool loop with per-run `max_tool_calls` budget that rejects oversized batches before execution and optional bounded concurrent dispatch for complete batches of explicitly `parallel_safe` host handlers, with sequential defaults, deterministic tool-result ordering, and tracer-preserving fallback, opt-in typed transient model retries across reasoning, planning, and skill-selection calls with deadline-bound backoff and no partial stream replay, shared global and agent instructions applied to built-in model-based skill selection and planning, typed host-injected human approval with deny-by-default behavior for marked tools, an injectable async skill selector with deterministic and model-driven strategies, an opt-in planner with bounded structured plans and up to three opt-in revisions from bounded tool observations, validated results, traced selector and planner usage, and end-to-end model-planned tool execution through observation to final response with combined usage and trace evidence, dependency activation, portable SemVer skill packages with exact agent and dependency pins and registry version selection, deterministic local ZIP packing, bounded checksum-verified install with persisted signer evidence, v2 detached Ed25519 signatures binding archive and canonical manifest, trusted-key installed-content audit with tamper detection and revoked-key reporting, and exact-version uninstall, programmatic skill metadata capped at 1 MiB and 10,000 values, detached Ed25519 publisher signatures required by default for package installation and inspection, verified against host-managed trust keys with bounded KEY_ID.pub directory loading, an async static HTTPS registry client with bounded catalog search, exact-version discovery, host-provided auth headers, same-origin artifact retrieval, mandatory signature checks, and package identity validation, plus `gabby skill catalog build` and `build_static_skill_registry()` for bounded generation of signed static artifact trees and validated catalogs, confined Markdown instructions and activation-scoped examples, typed verifier results, per-run state, event streaming, stable coded tool failures with handler-detail redaction, and bounded sync callback workers that skip queued work after timeout or cancellation, plus a request-scoped cooperative tool cancellation token and an `AgentTool` adapter for explicit stateless child-agent delegation with direct and indirect cycle/depth, timeout, and byte bounds and opt-in principal forwarding, are implemented. The opt-in `sqlite_query_tool()` provides parameterized, read-only local database access through a named host resource, with permission checks and query/result bounds. The opt-in `python_run_tool()` executes bounded source in the configured per-run sandbox through a private read-only input mount and returns bounded stdout/stderr. Bounded skill package inspection reports validated capability claims and file digests with optional trusted-key verification without installing into a consumer registry. Signed remote skill dependency-closure fetching validates exact pins, signatures, and the complete bounded graph before retry-safe per-package installation. Trusted installed skills are reverified before every run and stream, with fail-closed integrity errors and successful checks recorded in traces. Static catalogs receive a generation timestamp, and consumers can require a maximum age through the Python API or CLI; timestamps remain unsigned discovery metadata. YAML and programmatic agent definitions can also require bounded JSON Schema validated final outputs; strict parsing, duplicate-key rejection, parsed result metadata, and buffered structured streaming are covered. File-backed and programmatic skills also carry bounded Draft 2020-12 input and output schemas; active skill input contracts validate the stateless request envelope before reasoning, output contracts compose with the agent schema, package inspection preserves them, and focused config, runtime, package, and streaming acceptance passes. Registry hosting, multi-instance trust-key and revocation distribution, tamper-proof local provenance, deployment-specific freshness policy, and wider runtime acceptance remain. |
| Model and knowledge providers | 15% | 98% | Hosted and host-injected model providers, SQLite lexical and vector stores, pluggable embedding and reranking providers, hybrid retrieval with generation coordination, bounded retrieval context, and built-in root-confined UTF-8 plain-text/Markdown ingestion. Hosts inject specialized parsers when required. Selected hosted provider acceptance remained. |
| Security and sandboxing | 20% | 77% | Runtime policy enforcement, fail-closed rejection of unknown policy and sandbox keys, bounded agent/skill YAML and text reads with equivalent programmatic-definition validation, cross-platform case-folded and Unicode-normalized skill archive path collision checks, a 256-skill per-agent resolution limit and a model-request-bounded aggregate instruction/text budget capped at 16 MiB, stable sanitized HTTP/SSE execution errors, built-in model/embedding/reranking provider error-body, transport-text, and chained-traceback redaction, per-tool UTF-8 input caps enforced before host/sandbox handler execution and serialized result caps with oversized nested strings rejected before encoding, a shared 1 MiB sandbox stdout/stderr budget that stops CLI engine commands on overflow and removes the run container, optional OCI SHA-256 image digest enforcement, issuer/audience/expiry/subject-validated JWT authentication with bounded HTTPS JWKS retrieval and strict scope-claim parsing, optional fail-closed JWT issuer-scope-to-capability mapping, per-request revocation checks and a durable SQLite revocation store keyed by issuer and token ID with explicit expiration cleanup, route-specific run/stream capability enforcement, a default non-root Linux container identity with numeric per-agent override, bounded, identity-checked detached signature sidecar reads with path-swap and oversized-file regression tests, nonblocking trust-key reads that reject FIFO substitution, concurrent file replacement, symlink entries, and catalogs over the key-count bound; the CLI explicit-key loader rejects path swaps, symlink substitution, FIFO substitution, and key-size changes, optional host-injected `SkillTrustPolicy` enforcement of trusted v2 installed-skill signatures at agent construction, per-execution `SkillRevocationChecker` checks, durable SQLite signer-revocation storage plus a Redis 6.2+ `RedisSkillRevocationStore` over a host-owned async client with bounded SSCAN listing and fail-closed backend errors, with 10 fake-client contract cases and live Redis command acceptance, active-run cancellation at configurable polling intervals, with sanitized in-flight SSE revocation errors, plus signed GitHub build provenance for release distributions are implemented. Docker and Podman CLI/API tests cover enforcement. Linux live acceptance verifies effective UID, CPU, memory, process, network, root filesystem, workspace and private read-only tool-input mounts, custom executable tool calls, and cleanup after success and cancellation. The hosted research service Compose deployment was locally verified running non-root with a read-only root, dropped capabilities, and bounded CPU, memory, and process use. Native Windows launches fail closed before startup unless the Docker server is at least 29.1.4; whole-number CPU and explicit process-limit opt-out tests exist. The Docker API adapter now supports Docker Desktop's local named pipe through the optional `windows-sandbox` extra, with mocked transport tests and opt-in live coverage for both adapters; Windows host validation remains. Redis persistence and read-after-write configuration, multi-instance trust-key distribution, macOS/Windows live isolation evidence, hardened workspace races, deployment-specific ingress and operations controls, and defense against engine, kernel, hypervisor, and malicious configured images remain. Poll-based revocation detection is delayed by the configured interval and checker latency; completed tool effects cannot be rolled back and uncooperative synchronous callbacks may continue. |
| API, CLI, and deployment | 10% | 95% | bounded stateless evaluation API and `gabby evaluate` JSONL CI workflow with output/tool-use expectations, machine-readable knowledge ingest/delete/search over bounded file ingestion, root-confined stale-source cleanup, and SQLite FTS5, `gabby run`/`serve` retriever injection for knowledge-enabled agents with actionable missing-store errors, FastAPI `/v1` run and SSE routes, the async-first/sync-wrapper `GabbyClient` for stateless Python consumers with bounded response parsing and URL transport validation, typed schemas, optional trace bodies that retain trace IDs, CLI-configurable request byte and total receive-time bounds, per-process execution admission before body buffering and authentication for ordinary requests, with separate bounded admission and run-slot lookup for keyed stream reattachment and `/health` excluded, bounded 408 responses for stalled uploads, pluggable bearer and optional issuer-bound JWT authenticators, bounded async OIDC issuer discovery with exact issuer validation, HTTPS JWKS URL checks, duplicate JSON member rejection, and verifier-option validation before discovery requests, configurable five-second default timeout for custom authentication calls with sanitized 503 and capacity-release acceptance, exact JWT scope mapping, host-injected bounded JWT revocation checks, CLI-configured bearer capabilities and route requirements, authenticated principal forwarding into host approval callbacks, shared per-process run capacity with overload responses, ASGI disconnect/send-failure/deadline cancellation and capacity release, fresh stateless retry acceptance, opt-in process-local SSE replay bound to principal and request with sequential IDs and GabbyClient reconnection support, plus a host-owned async `StreamJournal` protocol with a bounded SQLite implementation for same-host cross-worker live replay and completed replay across process restarts, embedded execution, an Nginx ingress reference that enforces TLS 1.2/1.3, suppresses version disclosure, and applies HSTS and browser security headers, with repeatable real-Nginx acceptance for headers and health forwarding, exact request-body rejection, and edge 429 burst limiting against the hosted agent, a Kubernetes hosted-research reference with a digest-pinned image placeholder, single replica, ClusterIP service, TLS ingress, NetworkPolicy, pod security context, bounded resources, and manifest contract tests; and a multi-stage lockfile-based research-agent container whose exact Compose deployment passed local build, hardening, health, and API-authentication checks and accepts environment-configured SHA-256-pinned base images exist. The `gabby knowledge evaluate` CLI exposes those metrics over bounded JSONL datasets and the SQLite store. The gabby embeddings evaluate CLI runs labeled provider evaluations with strict versioned profiles for OpenAI-compatible, Gemini, and Hugging Face providers. The `gabby skill catalog build` command emits validated static registry catalogs and signed exact-version artifacts. `gabby skill inspect` emits machine-readable pre-install package metadata with trusted signature verification required by default. `gabby skill fetch --with-dependencies` provides exact-version remote skill closure installation through the CLI. The static catalog builder can seed a new output tree from a prior registry after validating every cataloged signed artifact. First hosted CI run of Compose, and ingress smoke gates, live Kubernetes/CNI acceptance, deployment-specific TLS and trusted-proxy configuration, custom shared-journal backend acceptance, and deployment runbooks remain. |
| OSS quality and CI | 15% | 80% | `uv` lock, Python version metadata, Python/platform CI, Windows jobs that install the optional Docker Desktop named-pipe dependency, quality gates that audit that optional dependency, OSS policies, explicit repository governance and API compatibility guidance, package build/install validation, CI-checked reports, and unique ADR numbering and index checks are in place. A previous four-version full-suite run passed on Python 3.11–3.14, but predates the current tree. Current Linux Docker/Podman sandbox acceptance passed 14 engine-backed cases across both engines and adapters; sandbox-live workflow gates on pull requests and tagged releases, and a reusable hosted-agent Compose build and runtime smoke workflow called by CI and tagged releases, are configured. The release distribution build waits for the container gate. The tag-gated PyPI Trusted Publishing workflow uses isolated build and publish jobs, signed provenance attestations, and a CycloneDX SBOM attested against wheel and source distributions. Current-tree full-suite acceptance across Python versions, first hosted live-sandbox/Compose/attested-release executions, GitHub environment and PyPI Trusted Publisher setup, the final named v1.0 compatibility set, and macOS/Windows live platform evidence remain. |
| Docs and examples | 5% | 88% | Historical evidence for the 2026-10-03 tree: architecture, ADRs, threat model, extension guidance, security, operations, skills, API and deployment examples, ingestion guidance, public API docstrings, evaluation guides, and registry documentation. Deployment validation, provider/platform evidence, and confirmation of the contract set in v1.0 release notes remained at that snapshot. |

**Weighted progress: 90%.** Exact weighted score: 90.05%. Calculation: (15×95 + 20×99 + 15×98 + 20×77 + 10×95 + 15×80 + 5×88) / 100 = 90.05%. This is the historical score for the dated snapshot above, not a current readiness rating.

The bounded JSON Feed 1.0/1.1 and OPML 1.0/1.1/2.0 parsers were added after this weighted
assessment. They extend the existing knowledge-ingestion evidence without changing the category weights or scores; the next
score revision should follow a deliberate review of the rubric rather than treating one feature as
a whole-category percentage change.

## Verification snapshot

**Run date:** 2026-11-12
**Environment:** Linux x86_64, Python 3.14.8

The full coverage-enabled suite completed with **1,624 passed and 26 skipped**. Branch-aware
coverage was **90.06%**, meeting the configured 90% gate. The final run completed without warnings.

Ruff check and formatting, mypy across source/tests/scripts/examples, documentation checks, license
header checks (340 commentable files), workflow validation, scorecard validation, and
uv lock --check passed. The Go SDK test command completed successfully and reported no Go test
files. TypeScript type-checking passed. The source distribution and wheel built, passed
scripts/check_package.py, and the installed wheel imported successfully. Focused tests for
sandbox-pool lifecycle and worker error paths passed.

This host has no Rust toolchain, so cargo check --locked was not run. pip-audit could not reach
PyPI because DNS/network access was unavailable. The configured CI matrix covers Linux, macOS, and
Windows, but the recorded verification covered Linux only. Live Docker/Podman and hosted-provider
tests were skipped, and hosted checks for the assessed revision were unavailable. These results do
not establish macOS/Windows or live-container acceptance.

The weighted score and category table above remain the dated **2026-10-03 historical snapshot**;
they are not recalculated by this verification run. The current criterion-level status and
outstanding work are in [OPENSSF_AUDIT.md](OPENSSF_AUDIT.md). A passing suite is evidence for
covered behavior, not proof that every OpenSSF criterion or deployment environment is complete.
