from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _make_target_body(makefile: str, target: str) -> str:
    marker = f"{target}:"
    start = makefile.index(marker)
    next_target = makefile.find("\n\n", start)
    return makefile[start : next_target if next_target != -1 else len(makefile)]


def test_makefile_has_demo_gate_target():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target_body = _make_target_body(makefile, "demo-gate")

    assert "demo-gate" in makefile
    assert "demo-gate: demo-org-cleanup-check tenancy-gate tenancy-postgres-test" in target_body
    assert "staging_smoke.py" in makefile
    assert "load_pilot.py" in makefile
    assert "check_openapi_sync.py" in makefile
    assert "check_contract_governance.py" in makefile
    assert "check_frontend_contract_sync.py" in makefile
    assert "check_api_examples.py" in makefile
    assert "check_report_summary_consistency.py" in makefile
    assert "check_export_schema.py" in makefile
    assert "check_score_drift.py" in makefile
    assert "check_memory_eval.py" in makefile


def test_makefile_has_production_pilot_gate_target():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target_body = _make_target_body(makefile, "production-pilot-gate")
    managed_provider_target_body = _make_target_body(makefile, "managed-provider-smoke")
    analytics_target_body = _make_target_body(makefile, "analytics-delivery-check")

    assert (
        "production-pilot-gate: runtime-role-check migration-head-check managed-provider-smoke generator-e2e-smoke "
        "console-retirement-check demo-gate audit-chain-check fairness-smoke-artifact-check "
        "evaluator-conformance-check assessment-calibration-sample-check rebrand-contract-check aws-template-check "
        "aws-deploy-preflight analytics-delivery-check"
    ) in target_body
    assert makefile.index("runtime-role-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("migration-head-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("managed-provider-smoke:") < makefile.index("production-pilot-gate:")
    assert makefile.index("generator-e2e-smoke:") < makefile.index("production-pilot-gate:")
    assert makefile.index("console-retirement-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("audit-chain-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("fairness-smoke-artifact-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("evaluator-conformance-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("assessment-calibration-sample-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("rebrand-contract-check:") < makefile.index("production-pilot-gate:")
    assert makefile.index("aws-template-check:") < makefile.index("production-pilot-gate:")
    assert "uv run --extra dev python -m pytest" in target_body
    assert "managed-provider-smoke" in target_body
    assert "check_managed_provider.py" in managed_provider_target_body
    assert "apps/api/tests/test_litellm_provider.py" in target_body
    assert "apps/api/tests/test_provider_registry.py" in target_body
    assert "apps/api/tests/test_managed_provider_check.py" in target_body
    assert "apps/api/tests/test_assessment_runs.py" in target_body
    assert "apps/api/tests/test_admin_policies.py" in target_body
    assert "apps/api/tests/test_audit_integrity.py" in target_body
    assert "apps/api/tests/test_evidence_loops.py" in target_body
    assert "apps/api/tests/test_fairness_read_endpoints.py" in target_body
    assert "apps/api/tests/test_release_gates.py" in target_body
    assert "apps/api/tests/test_slo_probes.py" in target_body
    assert "check_evaluator_conformance_artifacts.py" in makefile
    assert "migration-head-check" in target_body
    assert "audit-chain-check" in target_body
    assert "fairness-smoke-artifact-check" in target_body
    assert "check_fairness_smoke_artifact.py --create-run" in makefile
    assert "evaluator-conformance-check" in target_body
    assert "check_evaluator_conformance_artifacts.py --require-artifacts" in makefile
    assert "assessment-calibration-sample-check" in target_body
    assert "check_calibration_sample.py" in makefile
    assert "rebrand-contract-check" in target_body
    assert "check_rebrand_contract.py" in makefile
    assert "aws-template-check" in target_body
    assert "render_aws_deploy_templates.py" in makefile
    assert "aws-deploy-preflight:" in makefile
    assert "AWS_ENV_FILE" in makefile
    assert "aws-deploy-preflight" in target_body
    assert "analytics-delivery-check" in target_body
    assert "ship_analytics_delivery.py --check-config --require-enabled" in analytics_target_body
    assert "managed-provider-smoke, generator-e2e-smoke" in target_body
    assert "assessment-calibration-sample-check, rebrand-contract-check" in target_body
    assert "analytics-delivery-check completed" in target_body
    assert "console-retirement-check" in target_body
    assert "npm run audit:prod" in target_body
    assert "npm run test -- --run __tests__/lib/middleware.test.ts" in target_body
    assert "__tests__/lib/org-host.test.ts" in target_body
    assert "__tests__/app/org-host-routing.test.ts" in target_body
    assert "npm run test" in target_body
    assert "npm run build" in target_body
    assert "check_score_drift.py" in target_body
    assert "load_pilot.py" in target_body


def test_database_backed_release_targets_preserve_caller_database_urls():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")

    for target in (
        "runtime-role-check",
        "migration-head-check",
        "audit-chain-check",
        "fairness-smoke-artifact-check",
        "evaluator-conformance-check",
        "assessment-calibration-sample-check",
    ):
        target_body = _make_target_body(makefile, target)
        assert 'CALLER_AIW_DATABASE_URL="$${AIW_DATABASE_URL:-}"' in target_body
        assert (
            'CALLER_AIW_DATABASE_OWNER_URL="$${AIW_DATABASE_OWNER_URL:-}"'
            in target_body
        )
        assert 'export AIW_DATABASE_URL="$$CALLER_AIW_DATABASE_URL"' in target_body
        assert (
            'export AIW_DATABASE_OWNER_URL="$$CALLER_AIW_DATABASE_OWNER_URL"'
            in target_body
        )


def test_makefile_has_aws_first_boot_dry_run_target():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    first_boot_body = _make_target_body(makefile, "aws-first-boot")
    dry_run_body = _make_target_body(makefile, "aws-first-boot-dry-run")

    assert "aws_first_boot.py" in first_boot_body
    assert "--env-file $${AWS_ENV_FILE:-deploy/aws/.env}" in first_boot_body
    assert "--dry-run" not in first_boot_body
    assert "aws_first_boot.py" in dry_run_body
    assert "--env-file deploy/aws/.env.example" in dry_run_body
    assert "--allow-placeholder-values" in dry_run_body
    assert "--dry-run" in dry_run_body


def test_makefile_has_production_safe_ecs_remote_gate():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target_body = _make_target_body(makefile, "production-pilot-remote-gate")

    assert "production-pilot-remote-gate:" in target_body
    assert "aws_first_boot.py --remote-gate" in target_body
    assert "--env-file $${AWS_ENV_FILE:-deploy/aws/.env}" in target_body
    assert "generator-e2e-smoke" not in target_body
    assert "console-retirement-check" not in target_body
    assert "candidate-workspace-live-qa" not in target_body
    assert "runtime-role-check" not in target_body
    assert "migration-head-check" not in target_body
    assert "audit-chain-check" not in target_body
    assert "demo-gate" not in target_body
    assert "aws-template-check" not in target_body
    assert "aws-deploy-preflight" not in target_body
    assert "tenancy-postgres-test" not in target_body
    assert "npm run build" not in target_body
    assert "uv run --extra dev python -m pytest" not in target_body




def test_generator_smoke_target_defaults_to_demo_stack_api():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    target_body = _make_target_body(makefile, "generator-e2e-smoke")

    assert "source \"$$API_DIR/.env.local\"" in target_body
    assert "API_BASE_OVERRIDE=\"$${AIW_API_BASE_URL:-}\"" in target_body
    assert "http://127.0.0.1:8881" in target_body
    assert "assessment_run_smoke.py" in target_body
    assert "--bootstrap-token" in target_body
    assert 'export AIW_PLATFORM_OPERATOR_EMAILS="$$E"' in target_body
    assert "http://localhost:8000" not in target_body
