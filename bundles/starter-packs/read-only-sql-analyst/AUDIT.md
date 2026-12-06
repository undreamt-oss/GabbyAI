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
