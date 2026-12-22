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

# Releasing GabbyAI

GabbyAI publishes the `gabby-ai` distribution to PyPI through GitHub Actions Trusted
Publishing. Release builds run the platform and quality checks before building the wheel and source
distribution. The isolated build job creates a signed SLSA provenance attestation for both files and
generates a CycloneDX SBOM from the locked runtime dependency graph. GitHub's OIDC-backed Sigstore
integration attests that SBOM against both distributions. The SBOM is retained as a separate
workflow artifact so the PyPI publisher receives only installable distributions. The publishing job
receives a separate OIDC token only after those checks pass and any `pypi` GitHub environment
protection rules allow the deployment. Reviewer protection still needs to be configured and verified
before any publishing tag is pushed.

The checkout declares PEP 440 version `0.1.0b7` as an unpublished beta candidate. The published
`v0.1.0b6` tag remains the latest Python pre-release until the next tag workflow succeeds;
installers may need an explicit version pin to select a pre-release. The v0.1.0 stable release
remains separate and still requires exact-commit validation, final notes, a matching `v0.1.0` tag,
and post-publication verification. Candidate notes are in the [changelog](/CHANGELOG#planned-0-1-0b7-beta).

## v0.1.0 acceptance gates

Pull requests and version tags run the acceptance matrix in [CI and release validation](CI.md).
Before publishing, review the run's Python 3.11–3.14 Linux/macOS/Windows matrix, Python quality and
package checks, Python and SDK dependency audits, TypeScript/Go/Rust SDK tests,
live Linux Docker/Podman sandbox checks, and hosted Compose/Nginx validation. The tag workflow also
checks package version alignment, installs and imports the built wheel, inspects both archives,
generates provenance and SBOM attestations, and gates PyPI publishing on the protected environment.
Review CodeQL and other repository security checks from the tagged commit's normal CI separately;
they are not jobs in the tag workflow.

Automated sandbox evidence covers Linux Docker and Linux Podman. macOS Docker Desktop and native
Windows Docker acceptance remain manual; they must be recorded as unverified for a release until
those procedures pass on the corresponding host. A mocked sandbox test is not live acceptance
evidence.

## One-time repository setup

1. Create a GitHub environment named `pypi` and require maintainer approval before deployment.
   Restrict deployments to version tags matching `v*`.
2. Configure PyPI Trusted Publishing for the `gabby-ai` project with this GitHub owner,
   repository, workflow filename `.github/workflows/release.yml`, and environment `pypi`.
3. Protect the `main` branch and version tags so only maintainers can change release inputs.
4. Do not add a PyPI API token to GitHub secrets. The publishing job uses GitHub OIDC.
5. To publish signed starter packs, protect the `starter-bundle-signing` environment, set the
   repository variable `GABBY_STARTER_BUNDLE_SIGNING_ENABLED=true`, provide a publisher-managed
   `GABBY_STARTER_SIGNING_KEY` secret, and set `GABBY_STARTER_SIGNING_KEY_ID` as a variable. Without
   the enable variable, the starter-pack job is skipped; a tag does not imply signed starter assets
   exist. Missing signing material causes that enabled job to fail. Distribute the
   publisher public key identity through a separate trusted channel. See the
   [starter bundle guide](STARTER_BUNDLES.md).

See PyPI's [Trusted Publishers guide](https://docs.pypi.org/trusted-publishers/) and the
[GitHub Actions OIDC guide for PyPI](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-pypi)
for configuring the external trust relationship.

## Release procedure

### Rehearse on main without publishing

After merging a candidate commit and confirming normal CI, run the Release workflow manually on
`main` to exercise the platform, sandbox, container, SDK, quality, package-build, provenance, and
SBOM attestation jobs without creating a tag, PyPI distribution, or GitHub release:

```sh
gh workflow run release.yml --repo undreamt-oss/GabbyAI --ref main
gh run list --repo undreamt-oss/GabbyAI --workflow release.yml --limit 5
```

Review the run for the **exact main commit** intended for release. The manual workflow checks that
its build runs on `main`; tag-alignment checks apply only to a pushed version tag. Its `publish` and
`release-assets` jobs are skipped. Download and inspect the distribution and SBOM artifacts and
verify their attestations before proceeding. An enabled starter-bundle signing job may require
approval of its own protected environment; it still does not publish assets during this rehearsal.
Repeat the rehearsal after any candidate change. A passing rehearsal does not verify PyPI Trusted
Publisher settings or replace the tag workflow and post-publication checks below.

### Publish the next beta after approval

For `0.1.0b7`, first merge the reviewed beta-preparation PR and wait for normal CI. Rehearse the
Release workflow on that exact merged commit, and review its gates, built distributions, and
attestations. Before pushing a tag, verify that the `pypi` environment requires approval by the
designated reviewer and restricts deployments to version tags, and that the `gabby-ai` PyPI Trusted
Publisher matches this repository, workflow, and environment. Push an annotated `v0.1.0b7` tag
pointing to the verified commit only after those controls are in place. Review the tagged run,
approve its protected deployment, and verify the PyPI files, attestations, and GitHub release as
described below. Do not tag `v0.1.0` for a beta.

### Publish the stable release after approval

1. Confirm `project.version` in `pyproject.toml` is `0.1.0` and replace the planned heading in
   `CHANGELOG.md` with a dated release heading. Confirm the named v0.1.x compatibility policy,
   actual fixes, limitations, platform evidence, and migration guidance in those final notes.
2. Merge the release commit into `main` and wait for normal CI to pass.
3. Create and push the matching annotated `v0.1.0` tag on that commit. Do not reuse an existing tag
   or publish a stable tag while package metadata still declares a beta version.
4. The Release workflow repeats Python platform tests, SDK checks, security and quality gates for the tagged source, confirms the
   tag is on `main` and matches `project.version`, builds wheel and source distribution files,
   creates signed provenance attestations for both distributions, and generates and attests a
   CycloneDX SBOM from the production dependency graph in `uv.lock`. SDK archives and enabled
   signed starter bundles must also be packaged before PyPI publishing can begin.
5. Review and approve the deployment in the protected `pypi` environment. The publisher uploads
   only the prebuilt distributions and does not check out or execute project code.
6. Download each PyPI distribution and verify its GitHub attestation, for example:

   ```sh
   gh attestation verify dist/gabby_ai-<version>-py3-none-any.whl --repo OWNER/REPO
   gh attestation verify dist/gabby_ai-<version>.tar.gz --repo OWNER/REPO
   ```

   Download the `gabby-runtime-sbom` artifact from the same Release workflow run and verify that its
   SBOM attestation is associated with each distribution:

   ```sh
   gh attestation verify dist/gabby_ai-<version>-py3-none-any.whl \
     --repo OWNER/REPO --predicate-type https://cyclonedx.org/bom
   gh attestation verify dist/gabby_ai-<version>.tar.gz \
     --repo OWNER/REPO --predicate-type https://cyclonedx.org/bom
   ```

   Confirm the PyPI release and its provenance. After publishing succeeds, the release-assets job
   downloads the distributions, client SDK archives, and any signed starter bundles, then creates
   one GitHub release with all assets. Do not create a GitHub release before that job: this
   repository enables immutable releases, which reject assets added after publication. Review the
   generated notes and assets against the finalized changelog.

The SBOM describes the resolved core, `server`, and `auth` extra dependency graph selected by the
lockfile and includes GabbyAI's package as the root component. It does not describe optional
development tools or prove that dependencies are safe. `uv export` emits CycloneDX 1.5 through its
SBOM export feature; CI checks that this export remains part of the release workflow.

The workflow does not create or move Git tags or edit the changelog. A failed required build gate
blocks PyPI publishing; a failed release-assets job can leave PyPI published without a complete
GitHub release. Inspect both outcomes before claiming the release is complete.
Correct the source and issue a new version tag rather than reusing a published version.

See GitHub's [`actions/attest` documentation](https://github.com/actions/attest),
[`uv export` documentation](https://docs.astral.sh/uv/concepts/projects/export/), and
[`gh attestation verify` manual](https://cli.github.com/manual/gh_attestation_verify) for
attestation generation and verification behavior.
