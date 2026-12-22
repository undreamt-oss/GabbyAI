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

# Bundle review

- Scope: read-only inspection of a caller-provided repository checkout.
- Capability boundary: agent policy allowlists only `shell_run` with `shell.execute` and requires
  sandbox execution; container networking is disabled by default and CPU, memory, process count,
  and run duration are bounded.
- Required host controls: install and run Docker, place a disposable checkout under `workspace/`,
  keep credentials and engine sockets out of the sandbox, and replace the image placeholder with
  a reviewed immutable image digest containing Git. `require_image_digest: true` rejects mutable
  image tags, but the checked-in all-zero digest is only a placeholder. GabbyAI registers `shell_run`
  automatically when the sandbox is configured.
- Review status: source reviewed for the declared scope; the skill prompt cannot prevent arbitrary
  shell arguments by itself.
- Required deployment checks: provide approved model credentials through the host environment,
  authenticate callers when serving, verify image contents, and test the actual sandbox on the
  deployment's container engine. The checkout must be rooted at `/workspace`; a read-only mount
  does not restrict commands inside the container. Verify a signed release package against a trusted
  publisher key and inject `SkillTrustPolicy` when using an installed skill.
