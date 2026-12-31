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

# GabbyAI maintainer handoff

## Current state

GabbyAI is a pre-1.0, async-first Python runtime in the `undreamt-oss` organization. Its development
environment supports Python 3.11–3.14, managed with `uv` and the committed `uv.lock`. This handoff
records maintainer-owned repository and release setup that cannot be established from source files
alone; it is not a product-readiness assessment.

## Repository and release settings

These controls live in GitHub or PyPI settings and cannot be guaranteed by repository files alone:

- Confirm the user or team configured in `.github/CODEOWNERS` exists and has the required access.
- Protect the default branch with pull-request review, code-owner review, and the exact stable CI
  status checks reported by GitHub. Keep force-push and deletion restrictions enabled.
- Confirm CodeQL and OpenSSF Scorecard publish reliable pull-request and default-branch results;
  require them only after those checks are stable.
- Configure the protected `pypi` environment, tag restrictions, and PyPI Trusted Publisher described
  in [RELEASING.md](docs/RELEASING.md). Do not store a long-lived PyPI token in repository secrets.
- Confirm the security advisory reporting route and Dependabot alerts are enabled for the repository.

Repository files describe the expected controls but do not prove that hosted jobs, branch rules,
team permissions, or publisher trust have been configured or passed. Verify these settings directly
in GitHub and PyPI when maintaining the repository.

## Local release gate

Before a release, follow [CONTRIBUTING.md](CONTRIBUTING.md) and
[RELEASING.md](docs/RELEASING.md). Review hosted CI results, provider acceptance, and platform
validation separately from local results.
