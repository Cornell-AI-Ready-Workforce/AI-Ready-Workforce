import json
from pathlib import Path

from scripts import aws_first_boot


ROOT = Path(__file__).resolve().parents[3]
TASK_DEFINITIONS = ROOT / "deploy/aws/ecs/task-definitions"
SERVICE_DEFINITIONS = ROOT / "deploy/aws/ecs/service-definitions"


def _task(name: str) -> dict:
    return json.loads((TASK_DEFINITIONS / f"{name}.json").read_text())


def _service(name: str) -> dict:
    return json.loads((SERVICE_DEFINITIONS / f"{name}-service.json").read_text())


def test_first_boot_dry_run_orders_migrations_role_provisioning_and_ready_probe():
    plan = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
    )

    labels = [step.label for step in plan]
    assert labels == [
        "render deploy templates",
        "run owner-role migrations task",
        "wait for migrations task",
        "assert migrations task succeeded",
        "run runtime-role provisioning task",
        "wait for runtime-role provisioning task",
        "assert runtime-role provisioning task succeeded",
        "run runtime-role check task",
        "wait for runtime-role check task",
        "assert runtime-role check task succeeded",
        "run migration-head check task",
        "wait for migration-head check task",
        "assert migration-head check task succeeded",
        "create api service",
        "create worker service",
        "create app service",
        "wait for services to stabilize",
        "probe api readiness",
        "probe app health",
    ]

    dry_run = aws_first_boot.render_dry_run(plan)
    assert dry_run.index("run owner-role migrations task") < dry_run.index(
        "run runtime-role provisioning task"
    )
    assert dry_run.index("run runtime-role provisioning task") < dry_run.index(
        "run runtime-role check task"
    )
    assert dry_run.index("run runtime-role check task") < dry_run.index(
        "run migration-head check task"
    )
    assert dry_run.index("run migration-head check task") < dry_run.index(
        "create api service"
    )
    assert "bootstrap_dedicated_tenant.py" not in dry_run
    assert "deploy/aws/ecs/task-definitions/bootstrap.json" not in dry_run
    assert "/v1/meta/ready" in dry_run
    assert "/health" in dry_run


def test_first_boot_database_work_runs_only_as_private_ecs_one_shots():
    plan = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=False,
    )

    dry_run = aws_first_boot.render_dry_run(plan)
    assert "${AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN}" in dry_run
    assert "${AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN}" in dry_run
    assert "${AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN}" in dry_run
    assert "apps/api/scripts/provision_runtime_role.py" not in dry_run
    assert "apps/api/scripts/check_runtime_role.py" not in dry_run
    assert "apps/api/scripts/check_migration_head.py" not in dry_run
    required_env = {
        name for step in plan for name in step.required_env
    }
    assert "AIW_DATABASE_OWNER_URL" not in required_env
    assert "AIW_DATABASE_URL" not in required_env
    assert "AIW_RUNTIME_PASSWORD" not in required_env


def test_first_boot_and_remote_gate_use_exact_task_definition_revision_inputs():
    first_boot = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
        include_synthetic_tenant_bootstrap=True,
        include_synthetic_staff_bootstrap=True,
    )
    remote_gate = aws_first_boot.build_remote_gate_plan()

    expected = {
        "AIW_MIGRATIONS_TASK_DEFINITION_ARN",
        "AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN",
        "AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN",
        "AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN",
        "AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_DEFINITION_ARN",
        "AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_DEFINITION_ARN",
        "AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN",
    }
    observed: set[str] = set()
    for plan in (first_boot, remote_gate):
        for step in plan:
            if step.label.startswith("run ") and step.label.endswith(" task"):
                task_definition_index = step.command.index("--task-definition")
                task_definition = step.command[task_definition_index + 1]
                assert task_definition.startswith("${AIW_")
                assert task_definition.endswith("_TASK_DEFINITION_ARN}")
                observed.add(task_definition[2:-1])
                assert task_definition[2:-1] in step.required_env
                assert "aiw-dedicated-" not in task_definition

    assert observed == expected


def test_first_boot_can_insert_optional_synthetic_tenant_bootstrap_before_services():
    plan = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
        include_synthetic_tenant_bootstrap=True,
    )

    labels = [step.label for step in plan]
    assert labels.index("assert migration-head check task succeeded") < labels.index(
        "run synthetic-tenant bootstrap task"
    )
    assert labels.index("assert synthetic-tenant bootstrap task succeeded") < labels.index(
        "create api service"
    )


def test_first_boot_dry_run_loudly_shows_unselected_synthetic_staff_step():
    plan = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
    )

    dry_run = aws_first_boot.render_dry_run(plan)

    assert (
        "OPTIONAL NOT SELECTED: synthetic-staff bootstrap "
        "(--include-synthetic-staff-bootstrap)"
    ) in dry_run
    assert "run synthetic-staff bootstrap task" not in dry_run


def test_first_boot_can_insert_explicit_synthetic_staff_step_before_services():
    plan = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
        include_synthetic_tenant_bootstrap=True,
        include_synthetic_staff_bootstrap=True,
    )

    labels = [step.label for step in plan]
    assert labels.index("assert synthetic-tenant bootstrap task succeeded") < labels.index(
        "run synthetic-staff bootstrap task"
    )
    assert labels.index("assert synthetic-staff bootstrap task succeeded") < labels.index(
        "create api service"
    )


def test_first_boot_role_and_head_checks_have_dedicated_hardened_task_definitions():
    provision = _task("runtime-role-provision")
    runtime_check = _task("runtime-role-check")
    migration_head = _task("migration-head-check")

    for task in (provision, runtime_check, migration_head):
        assert task["cpu"] == "512"
        assert task["memory"] == "1024"
        container = task["containerDefinitions"][0]
        assert container["readonlyRootFilesystem"] is True
        assert container["linuxParameters"]["capabilities"]["drop"] == ["ALL"]
        assert container["user"] == "1001"

    provision_container = provision["containerDefinitions"][0]
    assert {
        item["name"] for item in provision_container["secrets"]
    } == {"AIW_DATABASE_OWNER_PASSWORD", "AIW_RUNTIME_PASSWORD"}
    assert "provision_runtime_role.py" in " ".join(provision_container["command"])

    migrations = _task("migrations")["containerDefinitions"][0]
    migration_command = " ".join(migrations["command"])
    assert migration_command.index("assert_fresh_database.py") < migration_command.index(
        "alembic -c alembic.ini upgrade head"
    )

    runtime_container = runtime_check["containerDefinitions"][0]
    assert {
        item["name"] for item in runtime_container["secrets"]
    } == {"AIW_DATABASE_URL"}
    assert "--runtime-only" in runtime_container["command"]
    assert "AIW_DATABASE_OWNER_URL" not in json.dumps(runtime_check)

    migration_container = migration_head["containerDefinitions"][0]
    assert {
        item["name"] for item in migration_container["secrets"]
    } == {"AIW_DATABASE_URL"}
    assert "check_migration_head.py" in " ".join(migration_container["command"])
    assert "AIW_DATABASE_OWNER_URL" not in json.dumps(migration_head)


def test_staging_services_use_requested_fargate_size_and_no_owner_credential():
    # The api runs one uvicorn process, so it gets a full vCPU; the worker runs
    # AIW_WORKER_CONCURRENCY jobs at once and needs the memory headroom.
    for task_name, cpu, memory in (
        ("api", "1024", "2048"),
        ("app", "512", "1024"),
        ("worker", "512", "2048"),
    ):
        task = _task(task_name)
        assert task["cpu"] == cpu
        assert task["memory"] == memory

    for task_name in ("api", "worker"):
        secret_names = {
            item["name"]
            for item in _task(task_name)["containerDefinitions"][0]["secrets"]
        }
        assert "AIW_DATABASE_OWNER_URL" not in secret_names

    assert _service("api")["desiredCount"] == 1
    assert _service("app")["desiredCount"] == 1
    assert _service("worker")["desiredCount"] == 1


def test_remote_gate_uses_ecs_one_shots_and_public_probes_without_dev_bootstrap():
    plan = aws_first_boot.build_remote_gate_plan()
    labels = [step.label for step in plan]
    assert labels == [
        "run runtime-role check task",
        "wait for runtime-role check task",
        "assert runtime-role check task succeeded",
        "run migration-head check task",
        "wait for migration-head check task",
        "assert migration-head check task succeeded",
        "run audit-chain check task",
        "wait for audit-chain check task",
        "assert audit-chain check task succeeded",
        "probe api readiness",
        "probe app health",
    ]
    dry_run = aws_first_boot.render_dry_run(plan)
    assert "${AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN}" in dry_run
    assert "${AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN}" in dry_run
    assert "${AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN}" in dry_run
    assert "/v1/meta/ready" in dry_run
    assert "/health" in dry_run
    assert "AIW_BOOTSTRAP_TOKEN" not in dry_run
    assert "AIW_DATABASE_OWNER_URL" not in dry_run
    assert "AIW_DATABASE_URL" not in dry_run
    assert "uv run python apps/api/scripts/check_" not in dry_run

    makefile = (ROOT / "Makefile").read_text()
    target = makefile.split("production-pilot-remote-gate:", 1)[1].split(
        "\n\n",
        1,
    )[0]
    assert "aws_first_boot.py --remote-gate" in target
    assert "generator-e2e-smoke" not in target
    assert "console-retirement-check" not in target
    assert "candidate-workspace-live-qa" not in target
    assert "runtime-role-check" not in target
    assert "migration-head-check" not in target


def test_first_boot_and_remote_gate_pin_every_aws_call_to_the_deploy_region():
    first_boot = aws_first_boot.build_plan(
        env_file=Path("deploy/aws/.env.example"),
        output_dir=Path("/tmp/aiw-aws-rendered"),
        allow_placeholder_values=True,
    )
    for plan in (first_boot, aws_first_boot.build_remote_gate_plan()):
        aws_steps = [step for step in plan if step.command[0] == "aws"]
        assert aws_steps
        for step in aws_steps:
            assert "--region" in step.command
            region_index = step.command.index("--region")
            assert step.command[region_index + 1] == "${AIW_AWS_REGION}"
            assert "AIW_AWS_REGION" in step.required_env
