-->

# Starter bundles

This directory contains three reviewed source bundles: customer-support triage, a read-only SQL
analyst, and a sandboxed Git assistant. Each includes an `agent.yaml`, a Gabby `skill.yaml`, and an
`AUDIT.md` that states the granted capability and required deployment checks.

The source tree is not itself a publisher-signed release. Signed `.gabskill` artifacts are generated
for tagged releases by `../scripts/build_starter_bundles.py` only when the protected
`starter-bundle-signing` GitHub environment is configured with `GABBY_STARTER_SIGNING_KEY` and
`GABBY_STARTER_SIGNING_KEY_ID`. The workflow attaches the signed packages and public key to the
GitHub release. Until the maintainer provisions that key and enables the release job, no one should
describe these source templates as pre-signed official packages. Never put the private key in this
repository. Consumers should verify package signatures against the published public key and confirm
the release source before trusting that key.

Download the `.gabskill` package, its matching `.gabskill.sig` sidecar, and the publisher's
`<key-id>.pub` file from the same release. Keep the signature beside the package and place the
public key in the trusted-key directory. For example, the files should be laid out like this:

```text
customer-support-triage-1.0.0.gabskill
customer-support-triage-1.0.0.gabskill.sig
trusted-publishers/undreamt-starter-v1.pub
```

Then install the package:

```sh
mkdir -p ./skills ./trusted-publishers
gabby skill install ./customer-support-triage-1.0.0.gabskill \
  --registry ./skills --trusted-key-dir ./trusted-publishers
```

Keep the matching agent configuration next to `skills/`, replace the model placeholder, and supply
model credentials through the host environment (`OPENAI_API_KEY` by default for these
`openai_compatible` templates, or the configured `model.api_key_env`). A served agent also needs
caller authentication.
Installed packages require `gabby-ai[skill-signing]` and a host `SkillTrustPolicy` with the
publisher key; source skills used directly are not signed releases. No bundle config supplies
credentials or external services.

| Bundle | Required host setup and policy |
| --- | --- |
| Customer support triage | Approved model and support policy context; no tools or external service. |
| Read-only SQL analyst | Register `sqlite_query_tool(name="sql_read_only_query")` with a host `Environment` containing an approved, tenant-scoped `sqlite_database` path. Policy explicitly grants `database:read` and `require_sandbox: false` because this is a trusted host handler. The host must authorize tenant access to the database independently. |
| Sandboxed Git assistant | Docker and a reviewed Git image pinned by digest; a disposable checkout under `workspace/` mounted read-only. Gabby registers `shell_run` when the sandbox is configured. Policy grants `shell.execute` and requires sandbox execution. The command prompt is not a command authorization boundary; do not expose secrets or container engine sockets to the container. |

For the SQL bundle, the host wiring is:

```python
from gabby import Agent, Environment, ToolRegistry, sqlite_query_tool

tools = ToolRegistry()
tools.register(sqlite_query_tool(name="sql_read_only_query"))
environment = Environment(
    type="data",
    resources={"sqlite_database": "/path/to/approved-tenant.sqlite3"},
    tools=tools,
    allowed_tools=["sql_read_only_query"],
)
agent = Agent.from_file("agent.yaml", environment=environment)
```

Replace the Git image placeholder before use. The sandbox denies network access by default, but
the read-only mount does not limit which commands run inside the container. Review the bundle's
`AUDIT.md` and enforce deployment-specific controls before serving users.

Build and sign locally with a publisher-managed key:

```sh
GABBY_STARTER_SIGNING_KEY_ID=undreamt-starter-v1 \
GABBY_STARTER_SIGNING_KEY="$GABBY_SKILL_SIGNING_KEY" \
python scripts/build_starter_bundles.py --output dist/starter-bundles
```

The build fails closed unless the Ed25519 key is present, validates all three source skills,
creates detached signatures, verifies each signature against the derived public key, and writes the
public key into the output. Review and test bundle changes before signing a release.
