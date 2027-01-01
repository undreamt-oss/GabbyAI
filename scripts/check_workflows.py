# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Copyright 2026-present Gabby Contributors.

"""Check workflow action pinning, platform coverage, and release publishing gates."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
ACTION = re.compile(r"^\s*(?:-\s+)?uses: [^@\s]+@([a-f0-9]{40})(?:\s+#.*)?$")
LOCAL_WORKFLOW = re.compile(
    r"^\s*(?:-\s+)?uses: (\./\.github/workflows/[A-Za-z0-9_.-]+\.yml)(?:\s+#.*)?$"
)

LINUX_PYTEST_COMMAND = (
    "uv run --no-sync pytest tests --cov=gabby "
    "--cov-report=term-missing --cov-report=json:coverage.json "
    "--junitxml=pytest-results.xml"
)
NON_LINUX_PYTEST_COMMAND = "uv run --no-sync pytest tests --junitxml=pytest-results.xml"
PLATFORM_TEST_COMMANDS = {
    LINUX_PYTEST_COMMAND: "runner.os == 'Linux'",
    NON_LINUX_PYTEST_COMMAND: "runner.os != 'Linux'",
}
PLATFORM_RESULTS_ACTION = "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a"
PLATFORM_RESULTS_NAME = "Upload platform test results"


def platform_test_reporting_errors(platform_job: Any) -> list[str]:
    """Validate that platform pytest steps and report uploads are enabled and paired."""
    failures: list[str] = []
    if not isinstance(platform_job, dict):
        return ["CI platform job must be a mapping."]

    steps = platform_job.get("steps")
    if not isinstance(steps, list):
        return ["CI platform job must define test and report upload steps."]

    test_steps = [
        step
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("run"), str) and "pytest" in step["run"]
    ]
    if len(test_steps) != len(PLATFORM_TEST_COMMANDS):
        failures.append("CI platform job must define exactly two platform pytest steps.")

    for command, condition in PLATFORM_TEST_COMMANDS.items():
        matches = [step for step in test_steps if step.get("run") == command]
        if len(matches) != 1:
            failures.append(f"CI platform job must define one pytest step for {condition!r}.")
            continue
        step = matches[0]
        if step.get("if") != condition:
            failures.append(f"CI platform pytest command must use condition {condition!r}.")
        if step.get("continue-on-error") is True:
            failures.append("CI platform pytest steps must fail the job when tests fail.")

    upload_steps = [
        step
        for step in steps
        if isinstance(step, dict)
        and (
            step.get("name") == PLATFORM_RESULTS_NAME or step.get("uses") == PLATFORM_RESULTS_ACTION
        )
    ]
    if len(upload_steps) != 1:
        failures.append("CI platform job must define one platform test results upload step.")
        return failures

    upload = upload_steps[0]
    if upload.get("name") != PLATFORM_RESULTS_NAME:
        failures.append("CI platform test results upload step must have its expected name.")
    if upload.get("uses") != PLATFORM_RESULTS_ACTION:
        failures.append("CI platform test results upload step must use the pinned artifact action.")
    if upload.get("if") != "always()":
        failures.append("CI platform test results upload step must run with if: always().")
    if upload.get("continue-on-error") is True:
        failures.append("CI platform test results upload failures must fail the job.")

    inputs = upload.get("with")
    if not isinstance(inputs, dict):
        failures.append("CI platform test results upload step must define its artifact inputs.")
        return failures
    expected_inputs = {
        "name": "pytest-results-${{ matrix.os }}-py${{ matrix.python-version }}",
        "path": "pytest-results.xml",
        "if-no-files-found": "error",
        "retention-days": 14,
    }
    for field, expected in expected_inputs.items():
        if inputs.get(field) != expected:
            failures.append(
                f"CI platform test results upload input {field!r} must be {expected!r}."
            )
    return failures


def main() -> int:
    workflow_dir = ROOT / ".github" / "workflows"
    failures: list[str] = []
    workflows = sorted(workflow_dir.glob("*.yml"))
    if not workflows:
        failures.append("No GitHub Actions workflows were found.")
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "uses:" not in line:
                continue
            local_workflow = LOCAL_WORKFLOW.fullmatch(line)
            if local_workflow is not None:
                if not (ROOT / local_workflow.group(1)).is_file():
                    failures.append(
                        f"{path.relative_to(ROOT)} references a missing local workflow: "
                        f"{local_workflow.group(1)}"
                    )
            elif not ACTION.fullmatch(line):
                failures.append(f"{path.relative_to(ROOT)} has an unpinned action: {line.strip()}")

    ci_path = workflow_dir / "ci.yml"
    if ci_path.is_file():
        ci = ci_path.read_text(encoding="utf-8")
        try:
            ci_config = yaml.safe_load(ci)
        except yaml.YAMLError as error:
            failures.append(f"CI workflow must be valid YAML: {error}.")
            ci_config = {}
        ci_platform = ci.partition("  platform:\n")[2].partition("  quality:\n")[0]
        platform_job = (
            ci_config.get("jobs", {}).get("platform")
            if isinstance(ci_config, dict) and isinstance(ci_config.get("jobs"), dict)
            else None
        )
        failures.extend(platform_test_reporting_errors(platform_job))
        for version in ("3.11", "3.12", "3.13", "3.14"):
            if f'"{version}"' not in ci:
                failures.append(f"CI does not test supported Python {version}.")
            if f'"{version}"' not in ci_platform:
                failures.append(f"CI platform job does not test Python {version}.")
        if "permissions:\n  contents: read" not in ci:
            failures.append("CI must declare read-only default repository permissions.")
        for runner in ("ubuntu-latest", "macos-latest", "windows-latest"):
            if runner not in ci:
                failures.append(f"CI does not include the {runner} platform runner.")
            if runner not in ci_platform:
                failures.append(f"CI platform job does not include the {runner} runner.")
        if "python-version: ${{ matrix.python-version }}" not in ci_platform:
            failures.append("CI platform job must run its supported Python version matrix.")
        ci_quality = ci.partition("  quality:\n")[2]
        for required in (
            "Verify checked-in SDKs match their templates",
            "uv run --no-sync python scripts/generate_client_sdks.py",
            "git diff --exit-code -- sdks/typescript sdks/go sdks/rust",
        ):
            if required not in ci_quality:
                failures.append(f"CI quality job must include {required!r}.")
        ci_sandbox = ci.partition("  sandbox-live:\n")[2].partition("  quality:\n")[0]
        for required in (
            "runs-on: ubuntu-24.04",
            "sudo systemctl start docker",
            'GABBY_RUN_DOCKER_INTEGRATION: "1"',
            'GABBY_RUN_PODMAN_INTEGRATION: "1"',
            "tests/integration/test_docker_sandbox_live.py",
            "tests/integration/test_podman_sandbox_live.py",
        ):
            if required not in ci_sandbox:
                failures.append(f"CI sandbox-live job must include {required!r}.")
        ci_deployment = ci.partition("  deployment-container:\n")[2].partition("  quality:\n")[0]
        reusable_workflow = workflow_dir / "container-validation.yml"
        if "uses: ./.github/workflows/container-validation.yml" not in ci_deployment:
            failures.append("CI must call the reusable hosted-container validation workflow.")
        sdk_validation_path = workflow_dir / "client-sdk-validation.yml"
        if not sdk_validation_path.is_file():
            failures.append("A reusable client SDK validation workflow is required.")
        else:
            sdk_validation = sdk_validation_path.read_text(encoding="utf-8")
            for required in (
                "workflow_call:",
                "npm ci --prefix sdks/typescript --ignore-scripts",
                "npm audit --prefix sdks/typescript --audit-level=high",
                "npm test --prefix sdks/typescript",
                "go test ./...",
                "go build -tags fuzz ./...",
                "go vet ./...",
                "gofmt -l client.go client_test.go fuzz_decode_error.go",
                "cargo install cargo-audit --locked --version 0.22.2",
                "cargo audit",
                "cargo test --locked --all-targets",
                "cargo clippy --locked --all-targets -- -D warnings",
            ):
                if required not in sdk_validation:
                    failures.append(f"Client SDK validation workflow must include {required!r}.")
            if "uses: ./.github/workflows/client-sdk-validation.yml" not in ci:
                failures.append("CI must call the reusable client SDK validation workflow.")
        container_checks = reusable_workflow.read_text(encoding="utf-8")
        compose_config = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
        nginx_config = (ROOT / "deploy" / "nginx.conf").read_text(encoding="utf-8")
        for required in (
            "UV_IMAGE: ${GABBY_UV_IMAGE:-",
            "RUNTIME_IMAGE: ${GABBY_RUNTIME_IMAGE:-",
        ):
            if required not in compose_config:
                failures.append(
                    f"Compose deployment must allow reviewed base image overrides: {required!r}."
                )
        for required in (
            "workflow_call:",
            "runs-on: ubuntu-24.04",
            "docker compose -f deploy/compose.yaml config --quiet",
            "up --build --detach --wait",
            "{{.Config.User}}",
            "{{.HostConfig.ReadonlyRootfs}}",
            "{{.HostConfig.PidsLimit}}",
            "{{.HostConfig.Memory}}",
            "{{.HostConfig.NanoCpus}}",
            "{{json .HostConfig.CapDrop}}",
            "{{json .HostConfig.SecurityOpt}}",
            "http://127.0.0.1:8787/health",
            "http://127.0.0.1:8787/v1/agents/research-synthesizer/run",
            'test "$status" = "401"',
            "python scripts/check_nginx_ingress.py",
            "if: always()",
            "down --volumes --remove-orphans",
        ):
            if required not in container_checks:
                failures.append(
                    f"Reusable container validation workflow must include {required!r}."
                )
        for required in (
            "limit_req_zone $binary_remote_addr zone=gabby_api:10m rate=10r/s;",
            "client_max_body_size 1000000;",
            "limit_req_status 429;",
            "proxy_buffering off;",
            "server 127.0.0.1:8787;",
        ):
            if required not in nginx_config:
                failures.append(f"Nginx deployment reference must include {required!r}.")
        if nginx_config.count('proxy_set_header Connection "";') != 3:
            failures.append("Every Nginx upstream route must preserve HTTP/1.1 keepalive.")
        if "--extra server --extra auth" not in ci_platform:
            failures.append(
                "CI platform job must install optional server and JWT auth dependencies."
            )
        if (
            "if: runner.os == 'Windows'" not in ci_platform
            or "--extra windows-sandbox" not in ci_platform
        ):
            failures.append(
                "CI Windows platform job must install the optional Windows sandbox dependency."
            )
        ci_quality = ci.partition("  quality:\n")[2]
        if "--extra server --extra auth" not in ci_quality:
            failures.append(
                "CI quality job must install optional server and JWT auth dependencies."
            )
        if "--extra windows-sandbox" not in ci_quality:
            failures.append("CI quality job must audit optional Windows sandbox dependencies.")
        for command in (
            "ruff check src tests scripts examples",
            "ruff format --check src tests scripts examples",
            "mypy --python-version '${{ matrix.python-version }}' src/gabby tests scripts examples",
        ):
            if command not in ci_quality:
                failures.append(f"CI quality job must include examples in {command.split()[0]}.")
        package_check = "uv run --no-sync python scripts/check_package.py dist"
        if "uv build --out-dir dist" not in ci_quality or package_check not in ci_quality:
            failures.append("CI quality job must build and inspect wheel and sdist contents.")
        elif ci_quality.index("uv build --out-dir dist") > ci_quality.index(package_check):
            failures.append("CI must inspect the package archives after building them.")

    release_path = workflow_dir / "release.yml"
    if release_path.is_file():
        release = release_path.read_text(encoding="utf-8")
        try:
            release_config = yaml.safe_load(release)
        except yaml.YAMLError as error:
            failures.append(f"Release workflow must be valid YAML: {error}.")
            release_config = {}
        release_jobs = (
            release_config.get("jobs", {})
            if isinstance(release_config, dict) and isinstance(release_config.get("jobs"), dict)
            else {}
        )
        assets_job = release_jobs.get("release-assets", {})
        if not isinstance(assets_job, dict) or set(assets_job.get("needs", [])) != {
            "publish",
            "client-sdks",
            "starter-bundles",
        }:
            failures.append("GitHub release assets must wait for publishing and all asset jobs.")
        if "gh release upload" in release or release.count("gh release create") != 1:
            failures.append("Immutable GitHub releases must be created once with all assets.")
        if "  workflow_dispatch:\n" not in release:
            failures.append("Release workflow must support a manual, non-publishing rehearsal.")
        if not isinstance(assets_job, dict) or "github.event_name == 'push'" not in str(
            assets_job.get("if", "")
        ):
            failures.append("Manual release rehearsals must not create a GitHub release.")
        if "name: gabby-client-sdks" not in release or "name: gabby-distributions" not in release:
            failures.append("GitHub release assets must include SDK and distribution artifacts.")
        if 'tags: ["v*"]' not in release:
            failures.append("Release workflow must run only for v-prefixed version tags.")
        if (
            "  build:\n    needs: [platform, quality, sandbox-live, deployment-container, "
            "client-sdk-validation]" not in release
        ):
            failures.append(
                "Release distribution build must wait for platform, quality, sandbox, "
                "container, and SDK gates."
            )
        if (
            "  client-sdk-validation:\n    uses: ./.github/workflows/client-sdk-validation.yml"
            not in release
        ):
            failures.append(
                "Tagged releases must call the reusable client SDK validation workflow."
            )
        release_deployment = release.partition("  deployment-container:\n")[2].partition(
            "  quality:\n"
        )[0]
        if "uses: ./.github/workflows/container-validation.yml" not in release_deployment:
            failures.append(
                "Tagged releases must call the reusable hosted-container validation workflow."
            )
        publish_gate = release_jobs.get("publish", {})
        if not isinstance(publish_gate, dict) or set(publish_gate.get("needs", [])) != {
            "build",
            "client-sdks",
            "starter-bundles",
        }:
            failures.append("PyPI publishing must wait for the build and release asset jobs.")
        elif not all(
            condition in str(publish_gate.get("if", ""))
            for condition in (
                "always()",
                "github.event_name == 'push'",
                "needs.build.result == 'success'",
                "needs.client-sdks.result == 'success'",
                "needs.starter-bundles.result == 'success'",
                "needs.starter-bundles.result == 'skipped'",
            )
        ):
            failures.append("PyPI publishing must require successful release assets.")
        quality_gate = release_jobs.get("quality", {})
        quality_steps = quality_gate.get("steps", []) if isinstance(quality_gate, dict) else []
        quality_tag_check = next(
            (
                step
                for step in quality_steps
                if isinstance(step, dict)
                and step.get("run")
                == 'uv run --no-sync python scripts/check_release.py "$GITHUB_REF_NAME"'
            ),
            {},
        )
        if quality_tag_check.get("if") != "github.event_name == 'push'":
            failures.append("Release quality must check tag alignment only for tag pushes.")
        build_gate = release_jobs.get("build", {})
        build_steps = build_gate.get("steps", []) if isinstance(build_gate, dict) else []
        for name in ("Confirm tag matches the package version", "Confirm tag commit is on main"):
            step = next(
                (
                    item
                    for item in build_steps
                    if isinstance(item, dict) and item.get("name") == name
                ),
                {},
            )
            if step.get("if") != "github.event_name == 'push'":
                failures.append(f"{name} must run only for tag pushes.")
        rehearsal = next(
            (
                item
                for item in build_steps
                if isinstance(item, dict)
                and item.get("name") == "Confirm manual release rehearsal uses main"
            ),
            {},
        )
        if (
            rehearsal.get("if") != "github.event_name == 'workflow_dispatch'"
            or rehearsal.get("run") != 'test "$GITHUB_REF" = refs/heads/main'
        ):
            failures.append("Manual release rehearsal must verify it runs on main.")
        build_job = release.partition("  build:\n")[2].partition("  publish:\n")[0]
        for permission in (
            "      contents: read",
            "      id-token: write",
            "      attestations: write",
            "      artifact-metadata: write",
        ):
            if permission not in build_job:
                failures.append(
                    f"Release build job must grant {permission.strip()} for provenance."
                )
        if (
            "Attest release distributions" not in build_job
            or "subject-path: dist/*" not in build_job
        ):
            failures.append(
                "Release build job must attest the built wheel and source distribution."
            )
        for required in (
            "uv export --frozen --no-dev --extra server --extra auth "
            "--preview-features sbom-export",
            "--format cyclonedx1.5 --output-file sbom/gabby-runtime-sbom.cdx.json",
            "Attest wheel with runtime SBOM",
            "Attest source distribution with runtime SBOM",
            "sbom-path: sbom/gabby-runtime-sbom.cdx.json",
            "name: gabby-runtime-sbom",
            "retention-days: 90",
            "path: sbom/gabby-runtime-sbom.cdx.json",
        ):
            if required not in build_job:
                failures.append(
                    f"Release build job must generate, attest, and retain its SBOM ({required})."
                )
        if build_job.count("sbom-path: sbom/gabby-runtime-sbom.cdx.json") != 2:
            failures.append(
                "Release build job must attest both distributions with the runtime SBOM."
            )
        wheel_attestation = build_job.partition("- name: Attest wheel with runtime SBOM")[
            2
        ].partition("- name: Attest source distribution with runtime SBOM")[0]
        sdist_attestation = build_job.partition(
            "- name: Attest source distribution with runtime SBOM"
        )[2]
        if "subject-path: dist/*.whl" not in wheel_attestation:
            failures.append("Runtime SBOM attestation must name the wheel as its subject.")
        if "subject-path: dist/*.tar.gz" not in sdist_attestation:
            failures.append(
                "Runtime SBOM attestation must name the source distribution as its subject."
            )
        publish_job = release.partition("  publish:\n")[2]
        if "name: gabby-runtime-sbom" in publish_job:
            failures.append("The PyPI publisher must not receive the SBOM as a distribution file.")
        if "      name: pypi" not in publish_job:
            failures.append("PyPI publishing must use the protected 'pypi' environment.")
        if "      id-token: write" not in publish_job or release.count("id-token: write") != 2:
            failures.append("Only the release build and PyPI publish jobs may receive OIDC grants.")
        if 'scripts/check_release.py "$GITHUB_REF_NAME"' not in release:
            failures.append("Release workflow must verify tag and package version alignment.")
        if "Confirm tag commit is on main" not in release:
            failures.append("Release workflow must confirm the tag commit is reachable from main.")
        release_platform = release.partition("  platform:\n")[2].partition("  quality:\n")[0]
        for version in ("3.11", "3.12", "3.13", "3.14"):
            if f'"{version}"' not in release_platform:
                failures.append(f"Release platform job does not test Python {version}.")
        for runner in ("ubuntu-latest", "macos-latest", "windows-latest"):
            if runner not in release_platform:
                failures.append(f"Release platform job does not include the {runner} runner.")
        if "python-version: ${{ matrix.python-version }}" not in release_platform:
            failures.append("Release platform job must run its supported Python version matrix.")
        if "--extra server --extra auth" not in release_platform:
            failures.append(
                "Release platform job must install optional server and JWT auth dependencies."
            )
        if (
            "if: runner.os == 'Windows'" not in release_platform
            or "--extra windows-sandbox" not in release_platform
        ):
            failures.append(
                "Release Windows platform job must install the optional Windows sandbox dependency."
            )
        release_quality = release.partition("  quality:\n")[2].partition("  build:\n")[0]
        if "--extra server --extra auth" not in release_quality:
            failures.append(
                "Release quality job must install optional server and JWT auth dependencies."
            )
        if "--extra windows-sandbox" not in release_quality:
            failures.append("Release quality job must audit optional Windows sandbox dependencies.")
        release_sandbox = release.partition("  sandbox-live:\n")[2].partition("  quality:\n")[0]
        for required in (
            "runs-on: ubuntu-24.04",
            "sudo systemctl start docker",
            'GABBY_RUN_DOCKER_INTEGRATION: "1"',
            'GABBY_RUN_PODMAN_INTEGRATION: "1"',
            "tests/integration/test_docker_sandbox_live.py",
            "tests/integration/test_podman_sandbox_live.py",
        ):
            if required not in release_sandbox:
                failures.append(f"Release sandbox-live job must include {required!r}.")
        for command in (
            "ruff check src tests scripts examples",
            "ruff format --check src tests scripts examples",
            "mypy --python-version '${{ matrix.python-version }}' src/gabby tests scripts examples",
        ):
            if command not in release_quality:
                failures.append(
                    f"Release quality job must include examples in {command.split()[0]}."
                )
        package_check = "uv run --no-sync python scripts/check_package.py dist"
        if "uv build --out-dir dist" not in release_quality or package_check not in release_quality:
            failures.append("Release quality job must build and inspect wheel and sdist contents.")
        elif release_quality.index("uv build --out-dir dist") > release_quality.index(
            package_check
        ):
            failures.append(
                "Release quality must inspect the package archives after building them."
            )
        release_archive_check = "python scripts/check_package.py dist"
        if release_archive_check not in build_job:
            failures.append("Release build job must inspect package archives before attestation.")
        elif build_job.index(release_archive_check) > build_job.index(
            "Attest release distributions"
        ):
            failures.append("Release archives must pass package inspection before attestation.")
        release_wheel_install = (
            'python -m pip install --target "$RUNNER_TEMP/gabby-wheel" dist/*.whl'
        )
        release_wheel_import = (
            'PYTHONPATH="$RUNNER_TEMP/gabby-wheel" python -c '
            "'import gabby; assert all(hasattr(gabby, name) for name in "
            '("AgentDefinition", "SkillDefinition", "ModelResponse"))\''
        )
        for command in (release_wheel_install, release_wheel_import):
            if command not in build_job:
                failures.append(
                    "Release build job must install and import the built wheel before attestation."
                )
        if (
            release_archive_check in build_job
            and release_wheel_install in build_job
            and build_job.index(release_archive_check) > build_job.index(release_wheel_install)
        ):
            failures.append("Release wheel installation must follow package archive inspection.")
        if (
            release_wheel_install in build_job
            and release_wheel_import in build_job
            and build_job.index(release_wheel_install) > build_job.index(release_wheel_import)
        ):
            failures.append("Release wheel import must follow installation of the wheel.")
        if release_wheel_import in build_job and build_job.index(
            release_wheel_import
        ) > build_job.index("Attest release distributions"):
            failures.append("Release wheel import must pass before distribution attestation.")

    security_path = workflow_dir / "security.yml"
    if not security_path.is_file():
        failures.append("An OpenSSF Scorecard security workflow is required.")
    else:
        security = security_path.read_text(encoding="utf-8")
        for required in (
            "permissions: read-all",
            "ossf/scorecard-action@23f22cd43608bae7a1f1fa2603d7314dee9538a5",
            "github/codeql-action/upload-sarif@",
            "publish_results: true",
        ):
            if required not in security:
                failures.append(f"OpenSSF Scorecard workflow must include {required!r}.")

    codeql_path = workflow_dir / "codeql.yml"
    if not codeql_path.is_file():
        failures.append("A CodeQL workflow is required.")
    else:
        codeql = codeql_path.read_text(encoding="utf-8")
        for language in ("python", "javascript-typescript", "go", "rust", "actions"):
            if language not in codeql:
                failures.append(f"CodeQL must analyze {language} sources.")

    if failures:
        for failure in failures:
            print(failure)
        return 1
    print(
        "Workflow actions are pinned; CI and release platform gates cover Python 3.11–3.14 "
        "on Linux/macOS/Windows with Linux Docker/Podman sandbox acceptance, plus reusable "
        "Compose and Nginx ingress gates in CI and tagged releases, plus locked SDK builds/tests "
        "and CodeQL scans across maintained languages; "
        "tagged PyPI publication is gated by verification and a protected environment."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
