-->

# Bundle review

- Scope: classifies and drafts from the current request only; no tools or knowledge sources.
- Capability boundary: the agent definition grants no tools and caps the run at four steps.
- Sensitive data: instructions prohibit asking for credentials and require supplied support policy
  to determine entitlement or escalation.
- Review status: source reviewed for the declared scope; this is not a security certification or a
  guarantee that model output will always comply.
- Required deployment checks: configure an approved model and host-managed model credentials,
  authenticate callers when serving, run organization-specific support policy tests, and review
  the final skill package signature against the publisher trust key. No external service or tool is
  configured by this source bundle.
