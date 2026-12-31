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

# ADR 0137: Interactive CLI command contract

- **Status:** Proposed
- **Date:** 2026-12-20
- **Decision owners:** GabbyAI maintainers

## Context

GabbyAI exposes agent setup, validation, local execution, knowledge operations, evaluation, and
serving through the `gabby` command. Users also need a guided terminal path for common workflows.
The CLI needs interactive prompts and clear help while preserving existing command-line invocations,
including argument delimiters and exit statuses used by scripts.

## Decision

- Keep `gabby.cli:main` as the installed command entry point.
- Use Typer for top-level command routing and root help, and Rich for guided terminal output and
  prompts.
- Add `gabby interactive` for agent creation, validation, execution, local knowledge ingestion or
  search, and evaluation. Credentials remain environment-configured; prompts do not request secret
  values.
- Preserve the existing command names, options, output behavior, and exit statuses by forwarding
  each existing command's original argument tail, including `--`, to the existing parser and
  dispatcher.
- Retain both `-h` and `--help` at the root. Existing commands continue to be available directly;
  the interactive command is additive.
- Treat any future removal or observable change to an existing command as a separate public contract
  change. That change must name affected callers, document a migration path, and receive its own
  maintainer review before implementation.

## Consequences

Existing scripts and users can continue invoking the current commands without migration. New users
can use the guided workflow without learning command options first. The command entry point has one
top-level help and routing layer, while the established parser continues to own existing command
semantics during this compatibility period.

The bridge is temporary only in the sense that it permits later implementation changes; its removal
is not authorized by this decision. A later proposal must specify replacement behavior and migration
guidance before any observable command is removed or changed.

## Verification

CLI contract tests cover root help aliases, usage error exit codes, argument forwarding across `--`,
and the guided creation and validation workflow. Repository quality and platform CI validate the
installed entry point and supported Python versions.
