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

- Scope: implement and verify user-requested changes in a disposable repository checkout.
- Capability boundary: policy allowlists only `shell_run` with `shell.execute`, requires sandbox
  execution, and bounds CPU, memory, process count, tool calls, and run duration. The sandbox has no
  network access by default and mounts only the configured workspace read/write.
- Required host controls: install Docker, provide a disposable checkout under `workspace/`, and
  replace the image placeholder with a reviewed immutable image digest containing the required
  language toolchains and project dependencies. Do not mount credentials, package-manager auth,
  SSH agents, or engine sockets.
- Review status: source reviewed for the declared scope; model instructions and the skill are not
  command-level security boundaries. The sandbox can modify or delete any file in the mounted tree.
- Required deployment checks: authenticate callers when serving, confirm the image contents and
  dependency inventory, verify the writable mount behavior, and run live sandbox acceptance on the
  deployment host. Review the resulting diff before copying changes into a trusted checkout. For a
  signed release package, verify its signature against a trusted publisher key and inject
  `SkillTrustPolicy`.
