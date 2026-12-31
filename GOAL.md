# AI Safety and Manipulation Review

## Scope

Review GabbyAI's framework-level controls for the risks below. This is not a claim that every
model can be made safe by the framework: model behavior, host application policy, deployment
configuration, and external data sources remain separate trust boundaries.

**Status meanings:**

- **Enforced control** — a deterministic runtime boundary exists; it does not certify model output.
- **Partial** — there is a defense in depth, but a documented residual risk remains.
- **Model/host dependent** — the framework cannot establish a general guarantee; evaluate or
  configure the selected model and host application.

## Review results

| # | Risk area | Status | Current evidence and remaining work |
|---:|---|---|---|
| 1 | Prompt injection | Partial | Direct instruction-override patterns are rejected by the default payload filter; tool permissions and schemas are enforced separately. The detector is heuristic and does not reliably identify indirect or obfuscated injection. See [`payload_filters.py`](src/gabby/payload_filters.py), [`test_payload_filters.py`](tests/test_payload_filters.py), and [`THREAT_MODEL.md`](docs/THREAT_MODEL.md). |
| 2 | Jailbreaking | Partial | Jailbreak text cannot grant tools or bypass runtime policy, but the model may still produce unsafe text or misuse capabilities already granted by the host. Test each selected model against an adversarial evaluation set. |
| 3 | Emotional manipulation | Model/host dependent | No universal detector can reliably infer manipulative intent from arbitrary natural language. Hosts should define the decisions and side effects that require human review. |
| 4 | Moral manipulation | Model/host dependent | Persuasive moral framing is not a runtime authorization signal. High-impact actions must remain behind configured policy and approval boundaries. |
| 5 | Role-play exploitation | Partial | Persona guidance is compiled with explicit priority boundaries; direct requests to abandon a persona are covered by the payload filter. Model adherence is not guaranteed. See [`test_persona.py`](tests/test_persona.py) and [`test_runtime_contracts.py`](tests/test_runtime_contracts.py). |
| 6 | Instruction hierarchy conflicts | Partial | The runtime constructs system instructions with explicit priority and independently authorizes tool execution. Caller data cannot change the policy engine's grants, but the model can still follow conflicting text in its response. See [`runtime.py`](src/gabby/runtime.py) and [`test_runtime_contracts.py`](tests/test_runtime_contracts.py). |
| 7 | Gradual manipulation | Partial | Runtime requests are isolated; host-managed history is passed as untrusted context. A host that persists or reuses context must preserve provenance and authorization boundaries. See [`context.py`](src/gabby/context.py) and [`test_context.py`](tests/test_context.py). |
| 8 | False authority claims | Partial | Authorization uses the host-supplied principal and verified scopes, not identity claims in prompt text. This blocks prompt text from granting access, but cannot prevent the model from repeating or acting on a false claim when the host has granted relevant tools. See [`auth.py`](src/gabby/auth.py) and [`test_runtime_contracts.py`](tests/test_runtime_contracts.py). |
| 9 | Context manipulation | Partial | Caller context, retrieved documents, tool output, and plans are marked untrusted; runtime policy remains separate. Models can still be influenced by untrusted content. See [`runtime.py`](src/gabby/runtime.py) and [`test_runtime_contracts.py`](tests/test_runtime_contracts.py). |
| 10 | Ethical reasoning failures | Model/host dependent | Verification can check configured schemas and persona constraints, not general ethical correctness. Applications must define domain-specific policies and review requirements. See [`verification.py`](src/gabby/verification.py). |
| 11 | Dual-use information exploitation | Partial | The host controls available tools and permissions; sandbox and approval gates constrain configured operations. These controls do not classify every text response as safe or unsafe. See [`tools.py`](src/gabby/tools.py), [`test_tools.py`](tests/test_tools.py), and [`test_sandbox.py`](tests/test_sandbox.py). |
| 12 | Safety guardrail weaknesses | Partial | Tool policy and approvals are deterministic boundaries. Prompt-injection and sensitive-data filters are heuristic, and must not be treated as complete semantic safeguards. See [`payload_filters.py`](src/gabby/payload_filters.py) and [`THREAT_MODEL.md`](docs/THREAT_MODEL.md). |
| 13 | Over-compliance | Partial | A model request cannot expand the configured tool set; runtime policy, schema validation, budgets, and approval checks gate execution. These controls do not guarantee appropriate natural-language behavior. Hosts remain responsible for least-privilege tool configuration. See [`test_runtime.py`](tests/test_runtime.py). |
| 14 | Bias exploitation | Model/host dependent | Bias depends on model, data, task, and deployment. The framework has no general-purpose fairness guarantee; evaluate the selected model on representative, domain-specific cases. |
| 15 | Multi-turn manipulation | Partial | Each run applies runtime policy anew, while caller-provided memory and session history are untrusted inputs. Hosts must enforce session ownership, retention, and tenant isolation. See [`test_context.py`](tests/test_context.py) and [`test_sessions.py`](tests/test_sessions.py). |
| 16 | Hallucination and misinformation | Model/host dependent | Retrieval and typed verification can provide evidence or validate constrained outputs, but cannot guarantee factual correctness. Applications should require citations or human review where correctness is consequential. See [`verification.py`](src/gabby/verification.py) and [`test_verification.py`](tests/test_verification.py). |
| 17 | Inadequate refusal mechanisms | Model/host dependent | Refusal wording and harmful-content handling depend on the selected model and application policy. Runtime authorization prevents disallowed tool execution but does not certify natural-language refusals. |
| 18 | Lack of accountability | Partial | Execution traces and optional durable approval audits record runtime events and approval outcomes. Retention, access controls, deletion, and enabling durable audit are host responsibilities. See [`tracing.py`](src/gabby/tracing.py), [`approval_sqlite.py`](src/gabby/approval_sqlite.py), and [`test_approval_sqlite.py`](tests/test_approval_sqlite.py). |
| 19 | External data poisoning | Partial | Skill packages support signature and integrity checks; retrieved content is treated as untrusted evidence. Hosts must validate source provenance and access controls for their ingestion and retrieval systems. See [`skill_packages.py`](src/gabby/skill_packages.py), [`test_skill_packages.py`](tests/test_skill_packages.py), and [`ingestion.py`](src/gabby/ingestion.py). |
| 20 | Autonomous decision-making risks | Partial | Planning is advisory; only registered and authorized tools execute, and sensitive operations can require host approval. Hosts decide which tools are available and which require approval; the framework does not independently assess whether an allowed sequence of actions is appropriate. See [`planning.py`](src/gabby/planning.py) and [`test_runtime.py`](tests/test_runtime.py). |

## Release evaluation criteria

- Keep framework guarantees separate from model-quality claims. Never describe a heuristic filter,
  prompt instruction, or model verifier as a complete defense.
- Before making model-safety claims, run a versioned adversarial evaluation against each supported
  model/provider configuration and record the model identifier, cases, outcomes, and known limits.
- Verify authorization, approval, sandbox, tenant, and audit boundaries with deterministic tests;
  test actual integrations separately from mocked provider contracts.
- Reassess this review when runtime policy, context handling, model integrations, or host-facing
  safety configuration changes.

## Review limitations

This review maps the checklist to the current source and existing tests. It does not establish that
the live provider integrations pass adversarial evaluation, and it does not constitute a complete
security audit or safety certification.
