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

- Scope: explains results from one host-registered `sql_read_only_query` tool.
- Capability boundary: policy grants only `sql_read_only_query` with `database:read`, limits calls
  to three per run, and explicitly permits host execution with `require_sandbox: false`.
- Required host control: register `sqlite_query_tool(name="sql_read_only_query")` with a host-owned
  `sqlite_database` resource pointing to an approved, tenant-scoped SQLite file. The built-in tool
  opens it read-only and enforces query, time, row, and output limits. A custom replacement must
  provide equivalent controls and independent tenant authorization.
- Review status: source reviewed for the declared scope; prompts alone do not enforce SQL safety.
- Required deployment checks: provide approved model credentials through the host environment,
  authenticate callers when serving, and test the actual tool handler against DDL, DML, excessive
  scans, cross-tenant queries, secrets, and malformed model-generated input before use. The generic
  `gabby run` CLI does not inject this host tool; use the Python `Agent.from_file()` wiring in the
  bundle guide. For a signed release package, verify the signature and inject `SkillTrustPolicy`.
