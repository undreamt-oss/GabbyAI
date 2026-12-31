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

# CI and release validation

GabbyAI's v0.1.0 acceptance gates run on pull requests and repeat the release-critical checks for
version tags. Passing these checks is evidence for the listed workloads; it is not a certification
of every optional provider or host deployment.

## Automated coverage

| Area | CI gate |
|---|---|
| Python runtime | Pytest on Python 3.11, 3.12, 3.13, and 3.14 on Ubuntu, macOS, and Windows. Linux runs collect coverage. |
| Python quality and packaging | Locked dependency resolution, Ruff, mypy, license/workflow/documentation checks, full pytest, wheel and sdist inspection, clean-target wheel installation/import, and `pip-audit`. |
| TypeScript SDK | Build and protocol tests on Node.js 18, 20, 22, and 24; `npm audit` checks the committed lockfile for high and critical advisories. |
| Go SDK | Go 1.22 (the module's declared minimum), `go test`, `go vet`, and `gofmt` validation. The client has no third-party Go modules. |
| Rust SDK | Stable Rust, `cargo test --locked`, Clippy with warnings denied, and `cargo audit` against the committed lockfile. |
| Static security analysis | CodeQL scans Python, JavaScript/TypeScript, Go, Rust, and GitHub Actions workflows. OpenSSF Scorecard evaluates repository security posture separately. |
| Live Linux sandbox | Ubuntu 24.04 with Python 3.14, real Docker and Podman Linux daemons, and their CLI/API adapters. |
| Hosted deployment | Docker Compose build/start/health/auth smoke checks plus Nginx ingress configuration validation. |

The SDKs remain experimental interfaces in v0.1.0. Their offline tests check the public API paths,
JSON envelopes, authentication, SSE event IDs, and resume headers; they do not certify behavior
against every host deployment.

## Run checks locally

Install the Python contributor environment using the [contributing guide](CONTRIBUTING.md). Run the
SDK checks with Node.js 18 or newer, Go 1.22 or newer, and a stable Rust toolchain:

```sh
npm ci --prefix sdks/typescript
npm audit --prefix sdks/typescript --audit-level=high
npm test --prefix sdks/typescript
(cd sdks/go && go test ./... && go vet ./... && test -z "$(gofmt -l client.go client_test.go)")
(cd sdks/rust && cargo audit && cargo test --locked --all-targets && cargo clippy --locked --all-targets -- -D warnings)
```

Run the Python quality, packaging, and dependency checks using the commands in [Contributing](CONTRIBUTING.md).
The [live integration guide](INTEGRATION_TESTS.md) documents checks that need real engines, provider
credentials, or platform-specific hosts.

## Platform evidence and limits

The Python suite runs across Linux, macOS, and Windows, but it is separate from real container-engine
acceptance. The CI live sandbox gate currently covers **Linux Docker and Linux Podman**. macOS with
Docker Desktop and native Windows Docker have opt-in manual procedures in the [live integration
guide](INTEGRATION_TESTS.md); they are not covered by the automated CI sandbox job. A Linux result
does not establish the macOS or Windows engine behavior. Provider-backed integration checks are
also opt-in because they require credentials, service access, and may incur charges.

Release operators should review the current run's platform, quality, SDK, sandbox, deployment,
dependency-audit, and package-attestation results before publishing. The Release workflow can be
run manually on `main` to exercise those checks and attest candidate distributions without a tag
or publication; its PyPI and GitHub release jobs run only for version-tag pushes. See
[Releasing](RELEASING.md) for the rehearsal and tag procedures.
