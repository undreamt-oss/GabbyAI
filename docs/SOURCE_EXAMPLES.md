# Example source files

These pages show the source for the examples referenced by the guides. The files remain maintained
in the repository; MkDocs includes them here at build time so readers can inspect them without
leaving the documentation site.

## Domain agents

```python
--8<-- "examples/domain_agents.py"
```

## Agent composition

```python
--8<-- "examples/agent_composition.py"
```

## Planning revisions

```python
--8<-- "examples/planning_revisions.py"
```

## Approval audit

```python
--8<-- "examples/approval_audit.py"
```

## SQLite data agent

```python
--8<-- "examples/sqlite_data_agent.py"
```

## Sandboxed Python agent

```python
--8<-- "examples/python_sandboxed_agent.py"
```

## Hosted service

```python
--8<-- "examples/hosted_service.py"
```

## Hosted agent configuration

```yaml
--8<-- "examples/hosted-agent.yaml"
```

## Stateless SSE client

```python
--8<-- "examples/stateless_sse_client.py"
```

## Redis skill revocation

```python
--8<-- "examples/redis_skill_revocation.py"
```

## n8n HTTP node template

```json
--8<-- "examples/n8n/gabby-http-node.json"
```

## Host-orchestrated pipeline

```python
--8<-- "examples/host_orchestrated_pipeline/orchestrator.py"
```

### Nginx configuration

```nginx
--8<-- "deploy/nginx.conf"
```

## Starter bundles

The [starter bundle guide](STARTER_BUNDLES.md) covers editable source packs and the optional
signed release packages separately. Their manifests and skill instructions remain beside the
[source packs](../bundles/README.md) for review.
