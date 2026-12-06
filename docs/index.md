<div class="gabby-docs-home" markdown>

<div class="docs-home-hero" markdown>

<div class="docs-home-eyebrow">AGENT RUNTIME · GOVERNED EXECUTION</div>

# Build agents with clear boundaries.

Gabby gives applications a place to define agent capabilities, govern tool access and run tasks
within explicit limits. These docs cover how to use it, how its runtime is put together, and what
to check before operating it.

<div class="docs-home-actions" markdown>

[Start with the user guide](README_GUIDE.md){ .md-button .md-button--primary }
[Explore all features](FEATURES.md){ .md-button }
[Understand the architecture](ARCHITECTURE.md){ .md-button }

</div>
</div>

## Find the right guide

<div class="grid cards" markdown>

-   **Get started**

    ---

    Install Gabby, configure an agent and run it through the Python or HTTP interface.

    [Feature catalog](FEATURES.md) · [User guide](README_GUIDE.md) · [HTTP client](CLIENT.md) · [Multi-tenant routes](MULTI_TENANT_ROUTING.md)

-   **Understand the runtime**

    ---

    Follow the request lifecycle, state ownership, policy checks and public contracts.

    [Architecture](ARCHITECTURE.md) · [API stability](API_STABILITY.md)

-   **Add capabilities**

    ---

    Explore the full feature map, extend providers and tools, and work with personas, approvals, skills, knowledge, and structured output.

    [Feature catalog](FEATURES.md) · [Persona builder](PERSONA_BUILDER.md) · [Approvals](APPROVALS.md) · [Structured output](STRUCTURED_OUTPUT.md) · [Skill registry](SKILL_REGISTRY.md)

-   **Operate with care**

    ---

    Review the threat model, deployment boundaries and operational responsibilities.

    [Threat model](THREAT_MODEL.md) · [Operations](OPERATIONS.md)

</div>

## Project status

!!! warning "Pre-1.0 beta"
    This tree declares `0.1.0b5` and targets v0.1.0 stable; the target is not yet a published release.
    Public extension APIs may change before 1.0. Tests and
    static checks cover only the behaviors they exercise. Review the [API stability policy](API_STABILITY.md),
    [threat model](THREAT_MODEL.md) and [readiness scorecard](PROJECT_SCORECARD.md) when evaluating
    Gabby for a deployment.

## More to explore

- [Knowledge and evaluation](FEATURES.md#knowledge-retrieval-and-evaluation), [examples](EXAMPLES.md), and [starter bundles](STARTER_BUNDLES.md)
- [Runtime integrations](INTEGRATIONS.md), [language SDKs](../sdks/README.md), and [host-orchestrated pipelines](HOST_ORCHESTRATED_PIPELINES.md)
- [Contributing guide](CONTRIBUTING.md) and [architecture decisions](architecture/adr/README.md)
- [CI and release validation](CI.md) and [release procedure](RELEASING.md)
- [Build or preview this documentation](BUILDING_DOCS.md)

</div>
