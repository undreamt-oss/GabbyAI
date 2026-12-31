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

# Starter bundles

The repository contains four reviewed **source** packs. Each has an `agent.yaml`, a versioned
`skills/<name>/skill.yaml`, and an `AUDIT.md`. The source tree is editable and is not a signed
release. Review the pack and its audit note before running it; YAML validation alone does not make
an agent production-ready.

## Prepare a source pack

From a repository checkout, install GabbyAI and copy the chosen pack into a disposable directory:

```sh
uv sync --frozen --extra skill-signing
cp -R bundles/starter-packs/customer-support-triage ./customer-support-demo
```

The same procedure applies to `read-only-sql-analyst`, `sandboxed-git-assistant`, and
`sandboxed-coding-agent`. Edit the copied `agent.yaml` and choose a model configuration supported by
the service. GabbyAI offers the same bundle with GPT, Claude, or Gemini by changing the `model` block:

```yaml
# GPT
model:
  provider: openai_compatible
  model: your-openai-model-id
```

```yaml
# Claude
model:
  provider: anthropic
  model: your-claude-model-id
```

```yaml
# Gemini
model:
  provider: gemini
  model: your-gemini-model-id
```

Provide the matching `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `GEMINI_API_KEY` through the host
environment (or set `model.api_key_env` to a host-managed variable). Do not put credentials in YAML.
The source skill is read directly from the adjacent `skills/` directory; do not give it a publisher
trust policy.

For customer support, supply approved support policies and category definitions in the request
context. It has no tools or knowledge source and must not be treated as an action-taking support
system. After configuring the model, validate and try one local request:

```sh
uv run --no-sync gabby validate ./customer-support-demo/agent.yaml
uv run --no-sync gabby run ./customer-support-demo/agent.yaml "Summarize this support request"
```

## Use a signed release pack

The protected `starter-bundle-signing` release job runs only when maintainers configure
`GABBY_STARTER_BUNDLE_SIGNING_ENABLED`, `GABBY_STARTER_SIGNING_KEY`, and
`GABBY_STARTER_SIGNING_KEY_ID`. Check that the selected GitHub release actually contains the
`.gabskill`, adjacent `.gabskill.sig`, matching `<key-id>.pub`, agent YAML, and audit note. If those
assets are absent, use the source pack; do not assume an official signed pack exists. The release
assets are flat files, so create the trust directory yourself. Confirm the key's identity through a
trusted publisher channel before relying on it; a key downloaded beside a package cannot establish
its own authority.

Install `gabby-ai[skill-signing]` (or use the checkout's `uv sync --frozen --extra skill-signing`).
Download the five matching assets into one directory, then place the public key in
`trusted-publishers/<key-id>.pub` and leave the signature beside its package. From that directory:

```sh
mkdir -p ./trusted-publishers ./skills
mv ./publisher-key-id.pub ./trusted-publishers/publisher-key-id.pub
gabby skill verify ./customer-support-triage-1.0.0.gabskill \
  --trusted-key-dir ./trusted-publishers
gabby skill install ./customer-support-triage-1.0.0.gabskill \
  --registry ./skills --trusted-key-dir ./trusted-publishers
gabby skill audit --registry ./skills --trusted-key-dir ./trusted-publishers
```

Replace `publisher-key-id` with the actual key ID. Repeat verification and installation for each
pack you use. Keep `<pack>.agent.yaml` beside `skills/`; its relative skill path resolves there.
Edit its model placeholder and provide model credentials as above. The CLI can then validate or run
the customer-support and Git packs with `--trusted-key-dir ./trusted-publishers`. In an embedded
host, pass `SkillTrustPolicy.from_directory("./trusted-publishers")` to `Agent.from_file()` for
installed packages. Construction fails without that host trust policy. The signature protects the
`.gabskill` archive; the copied agent YAML and audit note are not covered by that signature, so
review them against the release source.

For example, after editing and provisioning the customer-support agent:

```sh
gabby validate ./customer-support-triage.agent.yaml \
  --trusted-key-dir ./trusted-publishers
gabby run ./customer-support-triage.agent.yaml "Summarize this support request" \
  --trusted-key-dir ./trusted-publishers
```

## Pack-specific host prerequisites

| Pack | Required setup and boundary |
| --- | --- |
| Customer support triage | Approved model, credentials, support policy and category context. No tools or external service are configured. Authenticate callers if served. |
| Read-only SQL analyst | Approved, tenant-scoped SQLite file and host-registered `sqlite_query_tool(name="sql_read_only_query")`. The agent grants only `database:read`, caps tool calls, and explicitly sets `require_sandbox: false` for this trusted host handler. The host must authorize database access per tenant and authenticate served callers. The generic `gabby run` CLI cannot inject this tool. |
| Sandboxed Git assistant | Docker daemon and a reviewed Git image pinned by a real SHA-256 digest. Replace the all-zero digest placeholder; `require_image_digest: true` rejects mutable tags. Place a disposable, credential-free checkout directly in `workspace/`, with no engine sockets or secrets. The mount is read-only and GabbyAI registers `shell_run`. Authenticate served callers and run live sandbox acceptance on the deployment host. |
| Sandboxed coding agent | Docker daemon and a reviewed coding image pinned by a real SHA-256 digest. Replace the placeholder and provide the language tools and project dependencies in that image; the sandbox has no network access. Place a disposable checkout in `workspace/`. Its writable mount lets `shell_run` edit files and run checks, so inspect the diff before copying changes into a trusted checkout. Never mount credentials, package-manager auth, SSH agents, or engine sockets. Authenticate served callers and run live sandbox acceptance on the deployment host. |

For the Git pack, create `workspace/` beside the agent YAML and populate its root with the
disposable checkout. After replacing the image and model placeholders, validate and run it on a
host whose Docker daemon has passed live acceptance:

```sh
gabby validate ./sandboxed-git-assistant.agent.yaml \
  --trusted-key-dir ./trusted-publishers
gabby run ./sandboxed-git-assistant.agent.yaml "Explain the current Git status" \
  --trusted-key-dir ./trusted-publishers
```

For code changes, use the separate `sandboxed-coding-agent` pack. Prepare a disposable checkout at
`workspace/`, replace the image placeholder with an approved digest-pinned image containing the
project's toolchain and dependencies, then run:

```sh
gabby validate ./sandboxed-coding-agent.agent.yaml \
  --trusted-key-dir ./trusted-publishers
gabby run ./sandboxed-coding-agent.agent.yaml "Fix the failing parser test and report the checks run" \
  --trusted-key-dir ./trusted-publishers
```

The coding pack cannot fetch dependencies because sandbox networking is disabled. Bake required
tools and dependencies into the reviewed image. Treat the workspace as disposable: the runtime
permits the agent to change or delete files there, and its prompt does not enforce command-level
restrictions.

For the SQL pack, construct the host-owned tool and environment explicitly. Use the source
`read-only-sql-analyst/agent.yaml` path for a source copy, or the release
`read-only-sql-analyst.agent.yaml` path **with** the trust policy for an installed package:

```python
from gabby import Agent, Environment, ToolRegistry, sqlite_query_tool
from gabby.skill_trust import SkillTrustPolicy

tools = ToolRegistry()
tools.register(sqlite_query_tool(name="sql_read_only_query"))
environment = Environment(
    type="data",
    resources={"sqlite_database": "/path/to/approved-tenant.sqlite3"},
    tools=tools,
    allowed_tools=["sql_read_only_query"],
)
agent = Agent.from_file(
    "read-only-sql-analyst.agent.yaml",
    environment=environment,
    skill_trust_policy=SkillTrustPolicy.from_directory("./trusted-publishers"),
)
try:
    print(agent.run("Summarize the approved data").output)
finally:
    agent.close()
```

The SQLite tool enforces read-only queries and bounded rows, time, and output; test its actual
handler against DDL, DML, excessive scans, cross-tenant access, and malformed input for your data.
The Git sandbox denies network access by default, but model instructions cannot constrain shell
commands. Use only a disposable checkout. Linux Docker has automated live acceptance; other
host/engine combinations require their own live checks before a deployment claim.

## Publisher signing

Maintainers can build and sign locally with a publisher-managed, base64-encoded raw Ed25519 key:

```sh
GABBY_STARTER_SIGNING_KEY_ID=publisher-key-id \
GABBY_STARTER_SIGNING_KEY="$GABBY_SKILL_SIGNING_KEY" \
python scripts/build_starter_bundles.py --output dist/starter-bundles
```

The build validates all four source configurations and pinned skill references before writing
output. It signs and verifies each package against the derived public key and emits that key under
`trusted-publishers/`. Keep the private key outside this repository and review the source before
signing. A valid package signature proves archive integrity and signer identity, not safe behavior.
