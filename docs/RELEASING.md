-->

# Releasing Gabby

Gabby publishes the `gabby-ai` distribution to PyPI through GitHub Actions Trusted
Publishing. Release builds run the platform and quality checks before building the wheel and source
distribution. The isolated build job creates a signed SLSA provenance attestation for both files and
generates a CycloneDX SBOM from the locked runtime dependency graph. GitHub's OIDC-backed Sigstore
integration attests that SBOM against both distributions. The SBOM is retained as a separate
workflow artifact so the PyPI publisher receives only installable distributions. The publishing job
receives a separate OIDC token only after those checks pass and the `pypi` GitHub environment
approves the deployment.

The checkout currently declares PEP 440 version `0.1.0b5`, and the `v0.1.0b5` tag exists. That is
a Python pre-release; installers may need an explicit version pin to select it. The v0.1.0 stable
target requires a future source change to `version = "0.1.0"`, final release notes, and a matching
`v0.1.0` tag. The planned notes are in the [changelog](../CHANGELOG.md#planned-v010-stable).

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

1. Update `project.version` in `pyproject.toml` to `0.1.0` and replace the planned heading in
   `CHANGELOG.md` with a dated release heading. Confirm the named v0.1.x compatibility policy,
   actual fixes, limitations, platform evidence, and migration guidance in those final notes.
2. Merge the release commit into `main` and wait for normal CI to pass.
3. Create and push the matching annotated `v0.1.0` tag on that commit. Do not reuse an existing tag
   or publish a stable tag while package metadata still declares a beta version.
4. The Release workflow repeats Python platform tests, SDK checks, security and quality gates for the tagged source, confirms the
   tag is on `main` and matches `project.version`, builds wheel and source distribution files,
   creates signed provenance attestations for both distributions, and generates and attests a
   CycloneDX SBOM from the production dependency graph in `uv.lock`.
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

   Confirm the PyPI release and its provenance. The SDK-archive job creates a GitHub release with
   generated notes if none exists, or uploads to the existing release. The optional protected
   starter-bundle signing job can do the same. Review the generated release text and attached assets
   against the finalized changelog; edit the GitHub release notes if needed. A GitHub release may
   appear before PyPI publication succeeds, so check both outcomes independently.

The SBOM describes the resolved core, `server`, and `auth` extra dependency graph selected by the
lockfile and includes Gabby's package as the root component. It does not describe optional
development tools or prove that dependencies are safe. `uv export` emits CycloneDX 1.5 through its
SBOM export feature; CI checks that this export remains part of the release workflow.

The workflow does not create or move Git tags or edit the changelog. It can create a GitHub release
when attaching SDK archives or signed starter bundles. A failed required build gate blocks PyPI
publishing; a GitHub release created by an asset job may still need correction or withdrawal.
Correct the source and issue a new version tag rather than reusing a published version.

See GitHub's [`actions/attest` documentation](https://github.com/actions/attest),
[`uv export` documentation](https://docs.astral.sh/uv/concepts/projects/export/), and
[`gh attestation verify` manual](https://cli.github.com/manual/gh_attestation_verify) for
attestation generation and verification behavior.
