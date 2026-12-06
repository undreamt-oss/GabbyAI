-->

# Bundle review

- Scope: read-only inspection of a caller-provided repository checkout.
- Capability boundary: agent policy allowlists only `shell_run` with `shell.execute` and requires
  sandbox execution; container networking is disabled by default and CPU, memory, process count,
  and run duration are bounded.
- Required host controls: install and run Docker, place a disposable checkout under `workspace/`,
  keep credentials and engine sockets out of the sandbox, and replace the image placeholder with
  a reviewed immutable image digest containing Git. `require_image_digest: true` rejects mutable
  image tags, but the checked-in all-zero digest is only a placeholder. Gabby registers `shell_run`
  automatically when the sandbox is configured.
- Review status: source reviewed for the declared scope; the skill prompt cannot prevent arbitrary
  shell arguments by itself.
- Required deployment checks: provide approved model credentials through the host environment,
  authenticate callers when serving, verify image contents, and test the actual sandbox on the
  deployment's container engine. The checkout must be rooted at `/workspace`; a read-only mount
  does not restrict commands inside the container. Verify a signed release package against a trusted
  publisher key and inject `SkillTrustPolicy` when using an installed skill.
