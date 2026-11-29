#!/usr/bin/env python
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from scripts.render_aws_deploy_templates import AWS_DEPLOY_DIR, load_env_file

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT_DIR = Path("/tmp/aiw-aws-rendered")
VARIABLE_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


@dataclass(frozen=True)
class CommandStep:
    label: str
    command: tuple[str, ...]
    required_env: tuple[str, ...] = ()
    capture_stdout_as: str | None = None
    expected_stdout: str | None = None


class AwsFirstBootError(RuntimeError):
    pass


def _ecs_network_configuration() -> str:
    return (
        "awsvpcConfiguration={"
        "subnets=[${AIW_PRIVATE_SUBNET_ID_1},${AIW_PRIVATE_SUBNET_ID_2}],"
        "securityGroups=[${AIW_API_SECURITY_GROUP_ID}],"
        "assignPublicIp=DISABLED"
        "}"
    )


def _aws_ecs_command(operation: str, *args: str) -> tuple[str, ...]:
    return (
        "aws",
        "ecs",
        operation,
        "--region",
        "${AIW_AWS_REGION}",
        *args,
    )


def _one_shot_task_steps(
    *,
    label: str,
    task_definition_env: str,
    task_arn_env: str,
    run_label: str | None = None,
) -> list[CommandStep]:
    network_configuration = _ecs_network_configuration()
    return [
        CommandStep(
            f"run {run_label or label} task",
            _aws_ecs_command(
                "run-task",
                "--cluster",
                "${AIW_ECS_CLUSTER_ARN}",
                "--launch-type",
                "FARGATE",
                "--task-definition",
                f"${{{task_definition_env}}}",
                "--network-configuration",
                network_configuration,
                "--query",
                "tasks[0].taskArn",
                "--output",
                "text",
            ),
            required_env=(
                "AIW_AWS_REGION",
                "AIW_ECS_CLUSTER_ARN",
                "AIW_PRIVATE_SUBNET_ID_1",
                "AIW_PRIVATE_SUBNET_ID_2",
                "AIW_API_SECURITY_GROUP_ID",
                task_definition_env,
            ),
            capture_stdout_as=task_arn_env,
        ),
        CommandStep(
            f"wait for {label} task",
            _aws_ecs_command(
                "wait",
                "tasks-stopped",
                "--cluster",
                "${AIW_ECS_CLUSTER_ARN}",
                "--tasks",
                f"${{{task_arn_env}}}",
            ),
            required_env=(
                "AIW_AWS_REGION",
                "AIW_ECS_CLUSTER_ARN",
                task_arn_env,
            ),
        ),
        CommandStep(
            f"assert {label} task succeeded",
            _aws_ecs_command(
                "describe-tasks",
                "--cluster",
                "${AIW_ECS_CLUSTER_ARN}",
                "--tasks",
                f"${{{task_arn_env}}}",
                "--query",
                "tasks[0].containers[0].exitCode",
                "--output",
                "text",
            ),
            required_env=(
                "AIW_AWS_REGION",
                "AIW_ECS_CLUSTER_ARN",
                task_arn_env,
            ),
            expected_stdout="0",
        ),
    ]


def build_plan(
    *,
    env_file: Path,
    output_dir: Path,
    allow_placeholder_values: bool,
    include_synthetic_tenant_bootstrap: bool = False,
    include_synthetic_staff_bootstrap: bool = False,
) -> list[CommandStep]:
    render_command = [
        "uv",
        "run",
        "python",
        "apps/api/scripts/render_aws_deploy_templates.py",
        "--env-file",
        str(env_file),
        "--output-dir",
        str(output_dir),
    ]
    if allow_placeholder_values:
        render_command.append("--allow-placeholder-values")

    plan = [CommandStep("render deploy templates", tuple(render_command))]
    plan.extend(
        _one_shot_task_steps(
            label="migrations",
            run_label="owner-role migrations",
            task_definition_env="AIW_MIGRATIONS_TASK_DEFINITION_ARN",
            task_arn_env="AIW_MIGRATIONS_TASK_ARN",
        )
    )
    plan.extend(
        _one_shot_task_steps(
            label="runtime-role provisioning",
            task_definition_env="AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN",
            task_arn_env="AIW_RUNTIME_ROLE_PROVISION_TASK_ARN",
        )
    )
    plan.extend(
        _one_shot_task_steps(
            label="runtime-role check",
            task_definition_env="AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN",
            task_arn_env="AIW_RUNTIME_ROLE_CHECK_TASK_ARN",
        )
    )
    plan.extend(
        _one_shot_task_steps(
            label="migration-head check",
            task_definition_env="AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN",
            task_arn_env="AIW_MIGRATION_HEAD_CHECK_TASK_ARN",
        )
    )
    if include_synthetic_tenant_bootstrap:
        plan.extend(
            _one_shot_task_steps(
                label="synthetic-tenant bootstrap",
                task_definition_env="AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_DEFINITION_ARN",
                task_arn_env="AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_ARN",
            )
        )
    if include_synthetic_staff_bootstrap:
        plan.extend(
            _one_shot_task_steps(
                label="synthetic-staff bootstrap",
                task_definition_env="AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_DEFINITION_ARN",
                task_arn_env="AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_ARN",
            )
        )
    plan.extend(
        [
            CommandStep(
                "create api service",
                _aws_ecs_command(
                    "create-service",
                    "--cli-input-json",
                    f"file://{output_dir / 'ecs/service-definitions/api-service.json'}",
                ),
                required_env=("AIW_AWS_REGION",),
            ),
            CommandStep(
                "create worker service",
                _aws_ecs_command(
                    "create-service",
                    "--cli-input-json",
                    f"file://{output_dir / 'ecs/service-definitions/worker-service.json'}",
                ),
                required_env=("AIW_AWS_REGION",),
            ),
            CommandStep(
                "create app service",
                _aws_ecs_command(
                    "create-service",
                    "--cli-input-json",
                    f"file://{output_dir / 'ecs/service-definitions/app-service.json'}",
                ),
                required_env=("AIW_AWS_REGION",),
            ),
            CommandStep(
                "wait for services to stabilize",
                _aws_ecs_command(
                    "wait",
                    "services-stable",
                    "--cluster",
                    "${AIW_ECS_CLUSTER_ARN}",
                    "--services",
                    "aiw-dedicated-api",
                    "aiw-dedicated-worker",
                    "aiw-dedicated-app",
                ),
                required_env=("AIW_AWS_REGION", "AIW_ECS_CLUSTER_ARN"),
            ),
            CommandStep(
                "probe api readiness",
                ("curl", "-fsS", "${AIW_API_BASE_URL}/v1/meta/ready"),
                required_env=("AIW_API_BASE_URL",),
            ),
            CommandStep(
                "probe app health",
                ("curl", "-fsS", "${AIW_APP_BASE_URL}/health"),
                required_env=("AIW_APP_BASE_URL",),
            ),
        ]
    )
    return plan


def build_remote_gate_plan() -> list[CommandStep]:
    plan: list[CommandStep] = []
    plan.extend(
        _one_shot_task_steps(
            label="runtime-role check",
            task_definition_env="AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN",
            task_arn_env="AIW_RUNTIME_ROLE_CHECK_TASK_ARN",
        )
    )
    plan.extend(
        _one_shot_task_steps(
            label="migration-head check",
            task_definition_env="AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN",
            task_arn_env="AIW_MIGRATION_HEAD_CHECK_TASK_ARN",
        )
    )
    plan.extend(
        _one_shot_task_steps(
            label="audit-chain check",
            task_definition_env="AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN",
            task_arn_env="AIW_AUDIT_CHAIN_CHECK_TASK_ARN",
        )
    )
    plan.extend(
        [
            CommandStep(
                "probe api readiness",
                ("curl", "-fsS", "${AIW_API_BASE_URL}/v1/meta/ready"),
                required_env=("AIW_API_BASE_URL",),
            ),
            CommandStep(
                "probe app health",
                ("curl", "-fsS", "${AIW_APP_BASE_URL}/health"),
                required_env=("AIW_APP_BASE_URL",),
            ),
        ]
    )
    return plan


def render_dry_run(plan: list[CommandStep]) -> str:
    lines = ["aws-first-boot: dry-run"]
    for index, step in enumerate(plan, start=1):
        lines.append(f"{index}. {step.label}")
        lines.append(f"   {_shell_join(step.command)}")
    if not any(
        step.label == "run synthetic-staff bootstrap task"
        for step in plan
    ):
        lines.append(
            "OPTIONAL NOT SELECTED: synthetic-staff bootstrap "
            "(--include-synthetic-staff-bootstrap)"
        )
    return "\n".join(lines)


def run_plan(plan: list[CommandStep], *, env_values: Mapping[str, str]) -> None:
    runtime_env = {**os.environ, **env_values}
    for step in plan:
        _require_env(step, runtime_env)
        command = tuple(_substitute(arg, runtime_env) for arg in step.command)
        print(f"aws-first-boot: {step.label}", flush=True)
        result = subprocess.run(
            command,
            cwd=ROOT_DIR,
            env=runtime_env,
            text=True,
            capture_output=step.capture_stdout_as is not None or step.expected_stdout is not None,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise AwsFirstBootError(f"{step.label} failed with exit {result.returncode}: {detail}")
        stdout = result.stdout.strip() if result.stdout is not None else ""
        if step.expected_stdout is not None and stdout != step.expected_stdout:
            raise AwsFirstBootError(
                f"{step.label} expected stdout {step.expected_stdout!r}, got {stdout!r}"
            )
        if step.capture_stdout_as is not None:
            if not stdout or stdout == "None":
                raise AwsFirstBootError(f"{step.label} did not return a task ARN")
            runtime_env[step.capture_stdout_as] = stdout
            print(f"aws-first-boot: captured {step.capture_stdout_as}", flush=True)


def _require_env(step: CommandStep, env_values: Mapping[str, str]) -> None:
    missing = [name for name in step.required_env if not str(env_values.get(name, "")).strip()]
    if missing:
        joined = ", ".join(missing)
        raise AwsFirstBootError(f"{step.label} requires {joined}")


def _substitute(value: str, env_values: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        resolved = str(env_values.get(name, "")).strip()
        if not resolved:
            raise AwsFirstBootError(f"missing {name} for command substitution")
        return resolved

    return VARIABLE_PATTERN.sub(replace, value)


def _shell_join(command: tuple[str, ...]) -> str:
    return " ".join(_quote_shell_part(part) for part in command)


def _quote_shell_part(part: str) -> str:
    if not part:
        return "''"
    safe = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./:=,-{}[]$?+@")
    if all(char in safe for char in part):
        return part
    return "'" + part.replace("'", "'\"'\"'") + "'"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the WS1 AWS first-boot sequence or the production-safe remote "
            "gate using ECS one-shot checks and public health probes."
        )
    )
    parser.add_argument("--env-file", type=Path, default=AWS_DEPLOY_DIR / ".env")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--allow-placeholder-values",
        action="store_true",
        help="Use only with --dry-run or example-file validation.",
    )
    parser.add_argument(
        "--include-synthetic-tenant-bootstrap",
        action="store_true",
        help="Run the optional synthetic-only tenant bootstrap after database checks.",
    )
    parser.add_argument(
        "--include-synthetic-staff-bootstrap",
        action="store_true",
        help=(
            "Run the single-issuance synthetic staff bootstrap after database "
            "checks and any selected tenant bootstrap."
        ),
    )
    parser.add_argument(
        "--remote-gate",
        action="store_true",
        help="Run only private ECS one-shot checks and public health probes.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.remote_gate:
        plan = build_remote_gate_plan()
    else:
        plan = build_plan(
            env_file=args.env_file,
            output_dir=args.output_dir,
            allow_placeholder_values=bool(args.allow_placeholder_values),
            include_synthetic_tenant_bootstrap=bool(
                args.include_synthetic_tenant_bootstrap
            ),
            include_synthetic_staff_bootstrap=bool(
                args.include_synthetic_staff_bootstrap
            ),
        )
    if args.dry_run:
        print(render_dry_run(plan))
        return 0
    try:
        env_values = load_env_file(args.env_file)
        run_plan(plan, env_values=env_values)
    except Exception as exc:
        print(f"aws-first-boot: FAIL ({exc})", file=sys.stderr)
        return 1
    print("aws-first-boot: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
