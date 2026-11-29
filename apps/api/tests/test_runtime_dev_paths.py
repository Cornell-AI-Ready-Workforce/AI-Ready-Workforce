import json
import os
import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load_runtime_script(name: str):
    path = ROOT / "apps" / "api" / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"runtime_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_makefile_contains_hybrid_local_targets():
    path = ROOT / "Makefile"
    content = path.read_text(encoding="utf-8")

    for target in (
        "db-up:",
        "db-down:",
        "db-reset:",
        "migrate:",
        "provision-runtime-role:",
        "runtime-role-check:",
        "migrate-check-postgres:",
        "audit-prev-hash-uniqueness-check:",
        "migration-head-check:",
        "audit-chain-check:",
        "fairness-smoke-artifact-check:",
        "evaluator-conformance-check:",
        "assessment-calibration-sample-check:",
        "rebrand-contract-check:",
        "aws-template-check:",
        "aws-deploy-preflight:",
        "aws-first-boot:",
        "aws-first-boot-dry-run:",
        "api-run:",
        "worker-run:",
        "dev-stack:",
        "demo-stack:",
        "demo-stack-check:",
        "demo-org-cleanup:",
        "demo-org-cleanup-check:",
        "frontend-smoke:",
        "generator-e2e-smoke:",
        "production-pilot-remote-gate:",
    ):
        assert target in content

    assert "docker compose up -d postgres" in content
    assert "docker compose down" in content
    assert "start_api.sh" in content
    assert "start_worker.sh" in content
    assert "demo_stack.sh" in content
    assert "check_demo_stack.py" in content
    assert "cleanup_dev_organizations.py --apply" in content
    assert "cleanup_dev_organizations.py --assert-clean" in content
    assert "provision_runtime_role.py" in content
    assert "check_runtime_role.py" in content
    assert "check_migration_head.py" in content
    assert "check_audit_prev_hash_uniqueness.py" in content
    assert "verify_tenant_audit_chain.py" in content
    assert "check_fairness_smoke_artifact.py" in content
    assert "check_evaluator_conformance_artifacts.py" in content
    assert "check_calibration_sample.py" in content
    assert "check_rebrand_contract.py" in content
    assert "render_aws_deploy_templates.py" in content
    assert "aws_first_boot.py" in content
    aws_deploy_preflight = content[
        content.index("aws-deploy-preflight:") : content.index("\n\naws-first-boot:")
    ]
    assert "AWS_ENV_FILE" in aws_deploy_preflight
    assert "AWS_RENDERED_OUT" in aws_deploy_preflight
    assert "--allow-placeholder-values" not in aws_deploy_preflight
    assert "assessment_run_smoke.py" in content
    qa_stack_start = content.index("qa-stack:")
    qa_stack_end = content.index("\n\n", qa_stack_start)
    qa_stack_target = content[qa_stack_start:qa_stack_end]
    calibration_start = content.index("assessment-calibration-sample-check:")
    calibration_end = content.index("\n\nassistant-mode-gate:", calibration_start)
    calibration_target = content[calibration_start:calibration_end]
    assert "bash apps/api/scripts/qa_stack.sh" in qa_stack_target
    assert "AIW_ASSESSMENT_CALIBRATION_TASK_FAMILY_ID" in calibration_target
    assert "CALIBRATION_TASK_FAMILY_ID_OVERRIDE" in calibration_target
    assert '--task-family-id "$$CALIBRATION_TASK_FAMILY_ID_OVERRIDE"' in calibration_target
    assert ".env.local" in content
    assert "staging_smoke.py" in content
    assert "provision-runtime-role:" in content
    assert "source \"$$API_DIR/.env.local\"" in content
    assert ":-org_aiw-demo" in content
    assert "AIW_DEDICATED_TENANT_ID" in content
    assert ":-org_local" not in content


def _qa_stack_environment_probe(tmp_path, env):
    scripts = tmp_path / "apps/api/scripts"
    scripts.mkdir(parents=True)
    script = scripts / "qa_stack.sh"
    script.write_text((ROOT / "apps/api/scripts/qa_stack.sh").read_text())
    (scripts / "demo_stack.sh").write_text(
        'printf "%s\\n" "$AIW_SESSION_BINDING_SECRET" "$AIW_PLATFORM_OPERATOR_EMAILS" "$AIW_PLATFORM_OPERATOR_PASSWORD"\n'
    )
    manifest = tmp_path / "manifest.yaml"
    manifest.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("make", "docker"):
        stub = bin_dir / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path,
        env={**env, "PATH": f"{bin_dir}:{env['PATH']}", "AIW_QA_FAMILY_MANIFEST": str(manifest)},
        capture_output=True, text=True, check=True, timeout=5,
    )
    return result.stdout.splitlines()


@pytest.mark.parametrize("target", ["qa-stack", "demo-stack"])
@pytest.mark.parametrize("override", [None, "b" * 64], ids=["local-default", "caller-secret"])
def test_local_stack_targets_supply_session_binding_secret(target, override, tmp_path):
    env = os.environ.copy()
    env.pop("AIW_SESSION_BINDING_SECRET", None)
    if override:
        env["AIW_SESSION_BINDING_SECRET"] = override
    recipe = subprocess.run(
        ["make", "--no-print-directory", "-n", target], cwd=ROOT, env=env,
        capture_output=True, text=True, check=True, timeout=5,
    ).stdout.splitlines()[-1]
    if target == "qa-stack":
        assert recipe == "bash apps/api/scripts/qa_stack.sh"
        secret = _qa_stack_environment_probe(tmp_path, env)[0]
    else:
        # Execute the target's environment assignments without starting the stack.
        result = subprocess.run(
            ["/bin/sh", "-c", 'bash() { printf "%s" "$AIW_SESSION_BINDING_SECRET"; }; ' + recipe],
            cwd=ROOT, env=env, capture_output=True, text=True, check=True, timeout=5,
        )
        secret = result.stdout
    assert len(secret) == 64 and all(c in "0123456789abcdefABCDEF" for c in secret)
    if override:
        assert secret == override


def test_demo_stack_preserves_caller_session_secret_over_local_env(tmp_path):
    script = tmp_path / "apps/api/scripts/demo_stack.sh"
    script.parent.mkdir(parents=True)
    script.write_text((ROOT / "apps/api/scripts/demo_stack.sh").read_text())
    app_dir = tmp_path / "apps/app"
    app_dir.mkdir()
    (app_dir / ".env.local").write_text("AIW_SESSION_BINDING_SECRET=replace-with-random-64-hex\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s" "$AIW_SESSION_BINDING_SECRET"\nexit 23\n')
    uv.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=5,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "AIW_SESSION_BINDING_SECRET": "c" * 64},
    )
    assert result.returncode == 23  # Stop at the first preflight; no servers or migrations.
    assert result.stdout == "c" * 64




def test_demo_stack_preserves_caller_operator_credentials_over_local_env(tmp_path):
    script = tmp_path / "apps/api/scripts/demo_stack.sh"
    script.parent.mkdir(parents=True)
    script.write_text((ROOT / "apps/api/scripts/demo_stack.sh").read_text())
    api_dir = tmp_path / "apps/api"
    (api_dir / ".env.local").write_text(
        "AIW_PLATFORM_OPERATOR_EMAILS=[]\nAIW_PLATFORM_OPERATOR_PASSWORD=\n"
    )
    (tmp_path / "apps/app").mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/bin/sh\nprintf "%s|%s" "$AIW_PLATFORM_OPERATOR_EMAILS" "$AIW_PLATFORM_OPERATOR_PASSWORD"\nexit 23\n'
    )
    uv.chmod(0o755)
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=5,
        env={
            **{k: v for k, v in os.environ.items() if k != "AIW_PLATFORM_OPERATOR_PASSWORD"},
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "AIW_PLATFORM_OPERATOR_EMAILS": '["ops@caller.test"]',
        },
    )
    assert result.returncode == 23
    assert result.stdout == '["ops@caller.test"]|local-ops-qa-password'


def test_demo_stack_codesign_completion_preflight_preserves_provider_error(
    monkeypatch,
):
    module = _load_runtime_script("check_demo_stack")
    provider_error = "AzureException - configured codesign deployment unavailable"

    def fail_completion(**kwargs):
        raise RuntimeError(provider_error)

    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example.test")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "test-key")

    with pytest.raises(RuntimeError) as exc_info:
        module._assert_codesign_completion_preflight(
            {
                "defaults_by_agent": {"codesign": "gpt-5.3-codex"},
                "options": [
                    {
                        "model": "gpt-5.3-codex",
                        "available": True,
                        "resolved_model": "openai.gpt-5.3-codex",
                    }
                ],
            },
            completion_fn=fail_completion,
        )

    assert str(exc_info.value) == provider_error


def test_demo_stack_script_starts_frontend_api_and_worker():
    path = ROOT / "apps" / "api" / "scripts" / "demo_stack.sh"
    app_gitignore = ROOT / "apps" / "app" / ".gitignore"
    assert path.exists()
    content = path.read_text(encoding="utf-8")

    assert "AIW_FIXTURE_SCORING_ENABLED=1" not in content

    assert 'API_BIND_HOST="${HOST:-127.0.0.1}"' in content
    assert 'FRONTEND_BIND_HOST="${FRONTEND_HOST:-127.0.0.1}"' in content
    assert "openssl rand -hex 32" in content
    ignored_paths = app_gitignore.read_text(encoding="utf-8")

    assert 'CALLER_AIW_API_BASE_URL="${AIW_API_BASE_URL:-}"' in content
    assert 'CALLER_AIW_APP_BASE_URL="${AIW_APP_BASE_URL:-}"' in content
    assert 'CALLER_NEXT_PUBLIC_AIW_APP_BASE_URL="${NEXT_PUBLIC_AIW_APP_BASE_URL:-}"' in content
    assert 'CALLER_AIW_MODEL_PROVIDER="${AIW_MODEL_PROVIDER:-}"' in content
    assert 'CALLER_AIW_GIT_SHA="${AIW_GIT_SHA:-}"' in content
    assert 'CALLER_AIW_BUILD_ID="${AIW_BUILD_ID:-}"' in content
    assert 'source "$API_DIR/.env.local"' in content
    assert 'source "$APP_DIR/.env.local"' in content
    assert "provision_runtime_role.py" in content
    assert "check_runtime_role.py" in content
    assert "cleanup_dev_organizations.py --apply" in content
    assert "AIW_API_BASE_URL" in content
    assert "AIW_APP_BASE_URL" in content
    assert 'AIW_BOOTSTRAP_TOKEN="${AIW_AUTH_BOOTSTRAP_TOKEN}"' in content
    assert 'CALLER_AIW_DEV_ORGANIZATION_ID="${AIW_DEV_ORGANIZATION_ID:-}"' in content
    assert 'AIW_DEV_ORGANIZATION_ID="${CALLER_AIW_DEV_ORGANIZATION_ID:-${AIW_DEV_ORGANIZATION_ID:-${AIW_DEDICATED_TENANT_ID:-org_aiw-demo}}}"' in content
    assert 'AIW_DEV_ADMIN_USER_ID="${AIW_DEV_ADMIN_USER_ID:-aiw_demo_admin}"' in content
    assert 'AIW_DEV_CANDIDATE_USER_ID="${AIW_DEV_CANDIDATE_USER_ID:-candidate_1}"' in content
    assert "DEMO_RUNTIME_GIT_PATHS=(" in content
    assert "apps" in content
    assert "Makefile" in content
    assert "pyproject.toml" in content
    assert "uv.lock" in content
    assert 'git log -1 --format=%h -- "${DEMO_RUNTIME_GIT_PATHS[@]}"' in content
    assert "git rev-parse --short HEAD" in content
    assert 'AIW_API_BASE_URL="${CALLER_AIW_API_BASE_URL:-http://${API_PUBLIC_HOST}:${API_PORT}}"' in content
    assert 'AIW_APP_BASE_URL="${CALLER_AIW_APP_BASE_URL:-http://${FRONTEND_PUBLIC_HOST}:${FRONTEND_PORT}}"' in content
    assert 'NEXT_PUBLIC_AIW_APP_BASE_URL="${CALLER_NEXT_PUBLIC_AIW_APP_BASE_URL:-${AIW_APP_BASE_URL}}"' in content
    assert 'export AIW_MODEL_PROVIDER="$CALLER_AIW_MODEL_PROVIDER"' in content
    assert 'CERTIFI_CA_BUNDLE="$("$ROOT_DIR/.venv/bin/python" -m certifi 2>/dev/null || true)"' in content
    assert 'export SSL_CERT_FILE="$CERTIFI_CA_BUNDLE"' in content
    assert 'export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"' in content
    assert 'export AIW_GIT_SHA="$CALLER_AIW_GIT_SHA"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_BUILD_ID"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_GIT_SHA"' in content
    assert 'API_PORT="${PORT:-8881}"' in content
    assert 'FRONTEND_PORT="${FRONTEND_PORT:-3024}"' in content
    assert 'FRONTEND_MODE="${FRONTEND_MODE:-production}"' in content
    assert 'FRONTEND_DIST_DIR="${AIW_NEXT_DIST_DIR:-next-prod-demo}"' in content
    assert 'FRONTEND_TSCONFIG_PATH="${AIW_NEXT_TSCONFIG_PATH:-}"' in content
    assert 'FRONTEND_TSCONFIG_PATH="tsconfig.next-prod-demo.json"' in content
    assert 'case "$FRONTEND_MODE" in' in content
    assert 'AIW_SESSION_BINDING_SECRET is required for production frontend session bootstrap' in content
    assert (
        ': "${AIW_ASSESSMENT_TOKEN_SECRET:?AIW_ASSESSMENT_TOKEN_SECRET (64 hex) '
        'is required for invite-token derivation}"'
    ) in content
    assert content.index(
        ': "${AIW_ASSESSMENT_TOKEN_SECRET:?AIW_ASSESSMENT_TOKEN_SECRET (64 hex) '
        'is required for invite-token derivation}"'
    ) < content.index('case "$FRONTEND_MODE" in')
    assert "uv run python -m uvicorn app.main:app" in content
    assert "uv run uvicorn app.main:app" not in content
    assert "uv run python -m app.workers.main" in content
    assert "npm run dev" in content
    assert "npm run build" in content
    assert 'export AIW_NEXT_DIST_DIR="${FRONTEND_DIST_DIR}"' in content
    assert 'export AIW_NEXT_TSCONFIG_PATH="${FRONTEND_TSCONFIG_PATH}"' in content
    assert 'FRONTEND_STANDALONE_DIR="$APP_DIR/${FRONTEND_DIST_DIR}/standalone"' in content
    assert 'FRONTEND_STANDALONE_DIST_DIR="$FRONTEND_STANDALONE_DIR/${FRONTEND_DIST_DIR}"' in content
    assert 'cp -R "$APP_DIR/${FRONTEND_DIST_DIR}/static/."' in content
    assert '"$FRONTEND_STANDALONE_DIST_DIR/static"' in content
    assert 'rm -rf "$FRONTEND_STANDALONE_DIST_DIR/static" "$FRONTEND_STANDALONE_DIST_DIR/server"' in content
    assert 'cp -R "$APP_DIR/${FRONTEND_DIST_DIR}/server/."' in content
    assert '"$FRONTEND_STANDALONE_DIST_DIR/server"' in content
    assert 'cp -R "$APP_DIR/public/."' in content
    assert '"$FRONTEND_STANDALONE_DIR/public"' in content
    assert 'test -d "$FRONTEND_STANDALONE_DIST_DIR/static/chunks"' in content
    assert 'test -d "$FRONTEND_STANDALONE_DIST_DIR/server/chunks"' in content
    assert 'test -f "$FRONTEND_STANDALONE_DIST_DIR/server/middleware-manifest.json"' in content
    assert '"$FRONTEND_STANDALONE_DIR/node_modules/next/dist/cli"' in content
    assert 'cp -R "$APP_DIR/node_modules/next/dist/cli"' in content
    assert 'node "${FRONTEND_DIST_DIR}/standalone/server.js"' in content
    assert "NODE_ENV=production" in content
    assert "HOSTNAME=\"${FRONTEND_BIND_HOST}\"" in content
    assert "NODE_ENV=production" in content
    assert "PORT=\"${FRONTEND_PORT}\"" in content
    assert "AIW_NEXT_DIST_DIR=\"${AIW_NEXT_DIST_DIR}\"" in content
    assert "AIW_NEXT_TSCONFIG_PATH=\"${AIW_NEXT_TSCONFIG_PATH}\"" in content
    assert "AIW_API_BASE_URL=\"${AIW_API_BASE_URL}\"" in content
    assert "AIW_APP_BASE_URL=\"${AIW_APP_BASE_URL}\"" in content
    assert "AIW_GIT_SHA=\"${AIW_GIT_SHA:-}\"" in content
    assert "AIW_BUILD_ID=\"${AIW_BUILD_ID:-}\"" in content
    assert "AIW_SESSION_BINDING_SECRET=\"${AIW_SESSION_BINDING_SECRET}\"" in content
    assert "NEXT_PUBLIC_AIW_APP_BASE_URL=\"${NEXT_PUBLIC_AIW_APP_BASE_URL}\"" in content
    assert "AIW_BOOTSTRAP_TOKEN=\"${AIW_BOOTSTRAP_TOKEN}\"" in content
    assert "AIW_DEV_ORGANIZATION_ID=\"${AIW_DEV_ORGANIZATION_ID}\"" in content
    assert "AIW_DEV_ADMIN_USER_ID=\"${AIW_DEV_ADMIN_USER_ID}\"" in content
    assert "/next-prod-demo/" in ignored_paths
    assert "check_audit_prev_hash_uniqueness.py" in content
    assert "AIW_DEV_CANDIDATE_USER_ID=\"${AIW_DEV_CANDIDATE_USER_ID}\"" in content
    assert "npm run start" not in content




def test_dev_stack_script_provisions_runtime_role():
    path = ROOT / "apps" / "api" / "scripts" / "dev_stack.sh"
    assert path.exists()
    content = path.read_text(encoding="utf-8")

    assert 'source "$API_DIR/.env.local"' in content
    assert "git rev-parse --short HEAD" in content
    assert 'CALLER_AIW_GIT_SHA="${AIW_GIT_SHA:-}"' in content
    assert 'CALLER_AIW_BUILD_ID="${AIW_BUILD_ID:-}"' in content
    assert 'export AIW_GIT_SHA="$CALLER_AIW_GIT_SHA"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_BUILD_ID"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_GIT_SHA"' in content
    assert "provision_runtime_role.py" in content
    assert "check_runtime_role.py" in content
    assert "check_audit_prev_hash_uniqueness.py" in content
    assert "uv run python -m uvicorn app.main:app" in content
    assert "uv run uvicorn app.main:app" not in content
    assert '--host "${HOST:-127.0.0.1}"' in content


def test_start_worker_script_checks_runtime_role_before_worker_start():
    path = ROOT / "apps" / "api" / "scripts" / "start_worker.sh"
    assert path.exists()
    content = path.read_text(encoding="utf-8")

    assert 'source "$API_DIR/.env.local"' in content
    assert "git rev-parse --short HEAD" in content
    assert 'CALLER_AIW_GIT_SHA="${AIW_GIT_SHA:-}"' in content
    assert 'CALLER_AIW_BUILD_ID="${AIW_BUILD_ID:-}"' in content
    assert 'export AIW_GIT_SHA="$CALLER_AIW_GIT_SHA"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_BUILD_ID"' in content
    assert 'export AIW_BUILD_ID="$CALLER_AIW_GIT_SHA"' in content
    assert "validate_runtime_env.py" in content
    assert "check_runtime_role.py" in content
    assert "uv run python -m app.workers.main" in content


def test_cleanup_dev_organizations_env_loader_preserves_caller_overrides(tmp_path, monkeypatch):
    path = ROOT / "apps" / "api" / "scripts" / "cleanup_dev_organizations.py"
    spec = importlib.util.spec_from_file_location("cleanup_dev_organizations_script", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    api_dir = tmp_path / "apps" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / ".env.local").write_text(
        "\n".join(
            [
                "AIW_DATABASE_URL=postgresql+psycopg://file-db",
                "AIW_MODEL_PROVIDER=smoke",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "API_DIR", api_dir)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://caller-db")
    monkeypatch.delenv("AIW_MODEL_PROVIDER", raising=False)

    assert module.load_local_runtime_env() == api_dir / ".env.local"
    assert os.environ["AIW_DATABASE_URL"] == "postgresql+psycopg://caller-db"
    assert os.environ["AIW_MODEL_PROVIDER"] == "smoke"


def test_cleanup_dev_organizations_apply_uses_owner_database_url(
    tmp_path,
    monkeypatch,
):
    module = _load_runtime_script("cleanup_dev_organizations")
    api_dir = tmp_path / "apps" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / ".env.local").write_text(
        "AIW_DATABASE_URL=postgresql+psycopg://runtime-db\n"
        "AIW_DATABASE_OWNER_URL=postgresql+psycopg://owner-db\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "API_DIR", api_dir)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://runtime-db")
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", "postgresql+psycopg://owner-db")
    monkeypatch.setattr(sys, "argv", ["cleanup_dev_organizations.py", "--apply"])

    observed_urls: list[str] = []
    service_module = types.ModuleType("app.services.dev_org_cleanup")

    def _cleanup_dev_organizations(*, dry_run: bool):
        assert dry_run is False
        observed_urls.append(os.environ["AIW_DATABASE_URL"])
        return types.SimpleNamespace(
            dry_run=False,
            seeded_demo_org=False,
            removed_slugs=[],
            removed_tenant_ids=[],
            kept_slugs=["aiw-demo"],
            removed_user_ids=[],
        )

    service_module.cleanup_dev_organizations = _cleanup_dev_organizations
    monkeypatch.setitem(sys.modules, "app.services.dev_org_cleanup", service_module)

    assert module.main() == 0
    assert observed_urls == ["postgresql+psycopg://owner-db"]


def test_dedicated_deploy_env_enforces_production_runtime_gate():
    compose = (ROOT / "deploy" / "dedicated" / "docker-compose.yml").read_text(encoding="utf-8")
    env_example = (ROOT / "deploy" / "dedicated" / ".env.example").read_text(encoding="utf-8")

    for key in (
        "AIW_RUNTIME_ENV",
        "AIW_DEPLOY_TIER",
        "AIW_DEDICATED_TENANT_ID",
        "AIW_DEDICATED_TENANT_SLUG",
        "AIW_DEDICATED_TENANT_DISPLAY_NAME",
        "AIW_BOOTSTRAP_AUTH_ENABLED",
        "AIW_MANAGED_SECRETS_ENABLED",
        "AIW_MANAGED_SECRETS_REQUIRED",
        "AIW_MANAGED_SECRETS_REGION",
        "AIW_JWT_SIGNING_KEYS_SECRET_ID",
        "AIW_OBJECT_STORAGE_BACKEND",
        "AIW_OBJECT_STORAGE_BUCKET",
        "AIW_OBJECT_STORAGE_REGION",
        "AIW_ASSESSMENT_TOKEN_SECRET",
        "AIW_SESSION_BINDING_SECRET",
        "AIW_SESSION_EXECUTOR_BACKEND",
    ):
        assert key in compose
        assert key in env_example

    assert "validate_runtime_env.py" in compose
    assert "AIW_BOOTSTRAP_AUTH_ENABLED: \"false\"" in compose
    assert "AIW_OBJECT_STORAGE_BACKEND=s3" in env_example
    assert compose.count('AIW_SESSION_EXECUTOR_BACKEND: "disabled"') == 2
    # api + worker boot under AIW_RUNTIME_ENV=production, so validate_runtime_env.py
    # requires AIW_ASSESSMENT_TOKEN_SECRET; the Next app throws without
    # AIW_SESSION_BINDING_SECRET (apps/app/lib/aiw/session-binding.ts). Both must
    # be wired through or the stack cannot boot.
    assert "AIW_ASSESSMENT_TOKEN_SECRET: ${AIW_ASSESSMENT_TOKEN_SECRET}" in compose
    assert "AIW_SESSION_BINDING_SECRET: ${AIW_SESSION_BINDING_SECRET}" in compose


def test_api_ci_runs_rls_isolation_suite(tmp_path):
    """Tenancy must select its ephemeral database instead of inheriting release URLs."""
    import shlex
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    step = next(step for step in workflow["jobs"]["release-checks"]["steps"]
                if step.get("name") == "RLS / tenant-isolation suite (Postgres)")
    probe = tmp_path / "capture_environment.py"
    probe.write_text(
        "import os, json\n"
        "keys = ('AIW_DATABASE_URL', 'AIW_DATABASE_OWNER_URL', "
        "'AIW_TENANCY_TEST_ADMIN_URL', 'AIW_TENANCY_TEST_REQUIRE_DB')\n"
        "print(json.dumps({key: os.environ[key] for key in keys if key in os.environ}))\n"
    )
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(probe))}\n"
    )
    uv.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"].replace("${{ matrix.shard }}", "1")],
        env={**os.environ, **step["env"], "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "AIW_DATABASE_URL": "wrong-runtime-db", "AIW_DATABASE_OWNER_URL": "wrong-owner-db"},
        capture_output=True, text=True, check=True,
    )
    environment = json.loads(result.stdout)
    assert "AIW_DATABASE_URL" not in environment
    assert "AIW_DATABASE_OWNER_URL" not in environment
    assert environment["AIW_TENANCY_TEST_ADMIN_URL"] == step["env"]["AIW_TENANCY_TEST_ADMIN_URL"]
    assert environment["AIW_TENANCY_TEST_REQUIRE_DB"] == "1"


def test_api_ci_runs_governance_gates():
    """The contract-governance gates that ran only locally must run in CI. In
    particular the analytics schema gate (audit: zero coverage) and the
    cross-tenant FK gate must be enforced on every push."""
    content = (ROOT / ".github" / "workflows" / "api-ci.yml").read_text(encoding="utf-8")
    for script in (
        "check_analytics_schema.py",
        "check_no_cross_tenant_fks.py",
        "check_data_plane_routing.py",
        "check_rebrand_contract.py",
        "check_tenant_coverage.py",
    ):
        assert script in content, f"{script} must run in CI"
