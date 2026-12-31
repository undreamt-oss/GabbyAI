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

# Repository governance and branch protection

GabbyAI uses reviewed pull requests, automated checks, and protected branches to maintain release
quality and security. GitHub rulesets live in repository settings. This guide records the intended
policy for maintainers.

GabbyAI is maintained in the `undreamt-oss` GitHub organization. Its repository-specific safeguards
include Apache-2.0 licensing, public contribution and conduct policies, private vulnerability
reporting, reviewed pull requests, issue and pull-request templates, `CODEOWNERS`, Dependabot, pinned
GitHub Actions, CodeQL, OpenSSF Scorecard, a supported-Python CI matrix, lockfile-based development,
and OIDC-backed PyPI Trusted Publishing. Project-specific workflows can add checks required by
GabbyAI's agent, sandbox, and provider boundaries. They should preserve least-privilege permissions,
review, supply-chain, and release controls.

## Default-branch protection

Use an active ruleset for the default branch and keep its bypass list empty during normal operation.
Limit emergency bypass access to maintainers and document each use in the relevant incident or
release record. The ruleset should:

- require pull requests and review from a maintainer or designated code owner;
- require the stable CI checks reported by GitHub, including the supported-Python matrix and quality
  jobs;
- block force pushes and branch deletion;
- require linear history when it matches the repository's merge strategy; and
- require signed commits, deployments, or a merge queue only when contributor instructions and the
  corresponding verification service are maintained.

Use the exact job names reported by GitHub after a successful pull request. Require CodeQL and
OpenSSF Scorecard only when their pull-request results are reliable. Workflow files do not enforce
repository rulesets; verify branch protection, code-owner access, and release-environment policies
in GitHub settings.

## Workflow and supply-chain policy

Pull-request and release workflows should retain the following controls:

- lockfile validation and supported-Python coverage;
- lint, formatting, strict type checking, tests, and the configured coverage threshold;
- documentation, license, package-integrity, and dependency-audit checks;
- CodeQL and OpenSSF Scorecard on pull requests, default-branch updates, and scheduled runs;
- explicit least-privilege workflow and job permissions, pinned third-party actions, job timeouts,
  and checkout steps with persisted Git credentials disabled;
- isolated release builds and a separate PyPI Trusted Publishing job using GitHub OIDC.

A successful workflow proves only that its checks passed for the tested source. It does not certify
an untested model provider, sandbox host, or production deployment. Record external setup such as
branch rules, protected release environments, and PyPI Trusted Publisher configuration in the
[release guide](RELEASING.md) and [maintainer handoff](HANDOFF.md).

## Contributor expectations

Pull requests should identify the GabbyAI boundary that owns the change and include focused regression
coverage, relevant documentation, and public API docstrings. Architectural changes need an ADR.
Changes to branch protection or release evidence should update this governance guide. Keep
credentials, generated environments, coverage output, and unrelated formatting changes out of
commits.
