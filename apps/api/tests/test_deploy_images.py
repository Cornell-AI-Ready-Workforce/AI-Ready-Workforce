from pathlib import Path
import re

import pytest
import yaml

from deploy_scan_helpers import SCAN_CASES, run_scan_gate
from test_deploy_staging_workflow import _workflow

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(("scenario", "error", "polls"), SCAN_CASES)
def test_workflow_waits_for_published_scan_findings(tmp_path, scenario, error, polls):
    run_scan_gate(tmp_path, "workflow", scenario, error, polls)


def test_docker_build_context_excludes_local_env_files():
    dockerignore = (ROOT / ".dockerignore").read_text().splitlines()

    assert ".env*" in dockerignore
    assert "**/.env*" in dockerignore


def test_docker_build_context_excludes_terraform_inputs():
    dockerignore = (ROOT / ".dockerignore").read_text().splitlines()

    assert "**/terraform.tfvars" in dockerignore
    assert "**/terraform.tfvars.json" in dockerignore
    assert "**/*.auto.tfvars" in dockerignore
    assert "**/*.auto.tfvars.json" in dockerignore


def test_docker_build_context_excludes_local_caches_and_experiments():
    dockerignore = set((ROOT / ".dockerignore").read_text().splitlines())
    assert {
        "**/.mypy_cache", "**/.uv-cache", "**/*.egg-info", "apps/api/var",
        "apps/api/tests/research", "apps/api/scripts/rubric_lab", "apps/api/scripts/ws27",
    } <= dockerignore


def test_dedicated_compose_has_buildable_api_and_app_images():
    compose = yaml.safe_load((ROOT / "deploy/dedicated/docker-compose.yml").read_text())
    services = compose["services"]

    for service_name in ("migrations", "bootstrap", "api", "worker"):
        service = services[service_name]
        assert service["image"].startswith("${AIW_API_IMAGE")
        assert service["build"]["context"] == "../.."
        assert service["build"]["dockerfile"] == "apps/api/Dockerfile"

    app = services["app"]
    assert app["image"].startswith("${AIW_APP_IMAGE")
    assert app["build"]["context"] == "../.."
    assert app["build"]["dockerfile"] == "apps/app/Dockerfile"


def test_dedicated_compose_uses_runtime_binaries_not_uv_run():
    compose = yaml.safe_load((ROOT / "deploy/dedicated/docker-compose.yml").read_text())
    services = compose["services"]
    compose_text = (ROOT / "deploy/dedicated/docker-compose.yml").read_text()

    assert "uv run" not in compose_text
    assert "alembic" in " ".join(services["migrations"]["command"])
    assert "python -m uvicorn app.main:app --app-dir apps/api" in " ".join(services["api"]["command"])
    assert services["app"]["command"] == ["server.js"]
    assert services["worker"]["stop_grace_period"] == "2m"


def test_dedicated_email_runtime_is_split_by_process():
    compose = yaml.safe_load(
        (ROOT / "deploy/dedicated/docker-compose.yml").read_text()
    )
    api_env = compose["services"]["api"]["environment"]
    worker_env = compose["services"]["worker"]["environment"]

    assert api_env["AIW_RESEND_WEBHOOK_SECRET"] == (
        "${AIW_RESEND_WEBHOOK_SECRET}"
    )
    for runtime_env in (api_env, worker_env):
        assert runtime_env["AIW_EMAIL_PROVIDER"] == "${AIW_EMAIL_PROVIDER}"
        assert runtime_env["AIW_SES_REGION"] == "${AIW_SES_REGION}"
    assert worker_env["AIW_RESEND_API_KEY"] == "${AIW_RESEND_API_KEY}"
    assert worker_env["AIW_EMAIL_FROM"] == "${AIW_EMAIL_FROM}"
    assert worker_env["AIW_APP_BASE_URL"] == "${AIW_APP_BASE_URL}"
    assert "AIW_RESEND_WEBHOOK_SECRET" not in worker_env


def test_api_and_app_dockerfiles_are_production_shaped():
    api_dockerfile = (ROOT / "apps/api/Dockerfile").read_text()
    app_dockerfile = (ROOT / "apps/app/Dockerfile").read_text()
    next_config = (ROOT / "apps/app/next.config.ts").read_text()

    assert re.search(
        r"^ARG AL2023_IMAGE=public\.ecr\.aws/amazonlinux/amazonlinux@sha256:[0-9a-f]{64}$",
        api_dockerfile, re.MULTILINE,
    )
    assert api_dockerfile.count("FROM ${AL2023_IMAGE}") == 2
    assert "uv sync --python /usr/bin/python3.14 --frozen --no-dev" in api_dockerfile
    assert (
        "uv sync --python /usr/bin/python3.14 --frozen --no-dev "
        "--no-install-workspace"
    ) in api_dockerfile
    builder, runtime = api_dockerfile.split("AS runtime", 1)
    manifest_copy = builder.index("COPY pyproject.toml uv.lock ./")
    dependency_sync = builder.index("--no-install-workspace")
    scoring_copy = builder.index("COPY packages/aiw-scoring ./packages/aiw-scoring")
    project_sync = builder.rindex(
        "uv sync --python /usr/bin/python3.14 --frozen --no-dev"
    )
    assert manifest_copy < dependency_sync < scoring_copy < project_sync
    assert "COPY apps/api/app/__init__.py ./apps/api/app/" in builder
    assert "COPY apps/api ./apps/api" not in builder
    # Source copies follow the venv copy so a source change reuses the venv layer.
    venv_copy = runtime.index("COPY --from=builder --chown=aiw:aiw /app/.venv ./.venv")
    one_shot_copy = runtime.index(
        "COPY --chown=aiw:aiw deploy/aws/one-shots ./deploy/aws/one-shots"
    )
    source_copy = runtime.index("COPY --chown=aiw:aiw apps/api ./apps/api")
    assert venv_copy < one_shot_copy < source_copy
    # Provenance changes on every build, so it follows every cached instruction.
    assert runtime.index("ARG GIT_SHA") > source_copy
    assert "USER aiw" in api_dockerfile
    runtime_dockerfile = api_dockerfile.split("AS runtime", 1)[1]
    assert "mkdir -p /tmp" in runtime_dockerfile
    assert "chown aiw:aiw /tmp" in runtime_dockerfile
    assert "chmod 1777 /tmp" in runtime_dockerfile
    assert 'VOLUME ["/tmp"]' in runtime_dockerfile
    assert runtime_dockerfile.index("chmod 1777 /tmp") < runtime_dockerfile.index(
        'VOLUME ["/tmp"]'
    ) < runtime_dockerfile.index("USER aiw")
    assert "apps/api/scripts/validate_runtime_env.py" in api_dockerfile
    assert api_dockerfile.index("validate_runtime_env.py") < api_dockerfile.index(
        "uvicorn"
    )
    assert re.search(
        r"^ARG NODE_IMAGE=public\.ecr\.aws/docker/library/node:26\.15\.1-alpine@sha256:[0-9a-f]{64}$",
        app_dockerfile, re.MULTILINE,
    )
    assert app_dockerfile.count("FROM ${NODE_IMAGE} AS base") == 1
    assert "FROM ${NODE_IMAGE} AS runtime-files" in app_dockerfile
    assert "FROM scratch AS runner" in app_dockerfile
    runner = app_dockerfile.split("AS runner", 1)[1]
    assert "COPY --from=runtime-files /runtime/ /" in runner
    assert "COPY --from=runtime-files /usr/local/bin/node /nodejs/bin/node" in runner
    assert "USER 65532:65532" in runner
    assert 'ENTRYPOINT ["/nodejs/bin/node"]' in runner
    assert "npm ci" in app_dockerfile
    # Keep-alive must exceed the ALB idle timeout (300s): a target that closes
    # idle connections first produces intermittent ELB-generated 502s.
    assert "--timeout-keep-alive 310" in api_dockerfile
    assert "ENV KEEP_ALIVE_TIMEOUT=310000" in app_dockerfile
    assert 'CMD ["server.js"]' in app_dockerfile
    assert "output: \"standalone\"" in next_config


def test_immutable_images_require_matching_provenance_and_clean_oci_child_scans() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]
    named = {
        step.get("name", step.get("uses")): (index, step)
        for index, step in enumerate(steps)
    }

    auth_index = named["Configure staging AWS credentials"][0]
    login_index, login = named["Verify AWS account and log in to ECR"]
    publish_index, publish = named["Publish or verify immutable images"]
    scan_index, scan = named["Require clean ECR scans for OCI arm64 images"]
    assert auth_index < login_index < publish_index < scan_index

    assert login["run"].strip() == "bash deploy/aws/verify_account_and_login.sh"
    login_script = (ROOT / "deploy/aws/verify_account_and_login.sh").read_text()
    assert "aws sts get-caller-identity" in login_script
    assert '"$caller_account" != "$AWS_ACCOUNT_ID"' in login_script
    assert "aws ecr get-login-password" in login_script

    publish_script = publish["run"]
    assert '${repository}:${RELEASE_SHA}' in publish_script
    assert "aws ecr describe-images" in publish_script
    assert "docker pull --platform linux/arm64" in publish_script
    assert 'org.opencontainers.image.revision' in publish_script
    assert '"$remote_revision" != "$RELEASE_SHA"' in publish_script
    assert "docker buildx build" not in publish_script
    assert 'docker tag "$local_image" "$remote_image"' in publish_script
    assert 'docker push "$remote_image"' in publish_script
    assert ":latest" not in publish_script

    scan_script = scan["run"]
    assert "aws ecr batch-get-image" in scan_script
    assert "application/vnd.oci.image.index.v1+json" in scan_script
    assert "application/vnd.oci.image.manifest.v1+json" in scan_script
    assert "application/vnd.docker.distribution.manifest.v2+json" in scan_script
    assert "imageManifestMediaType" in scan_script
    assert '.platform.os == "linux"' in scan_script
    assert '.platform.architecture == "arm64"' in scan_script
    assert "if length == 1" in scan_script
    assert "source deploy/aws/require_settled_scan.sh" in scan_script
    assert 'require_settled_scan "$AWS_REGION" "$AWS_ACCOUNT_ID"' in scan_script
