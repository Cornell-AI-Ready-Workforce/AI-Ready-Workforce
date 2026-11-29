"""Owner one-shot tasks read the RDS-managed master password at task start.

The weekly master rotation made the synced aiw/staging/database-owner-url
secret stale. The owner tasks now take a password-free owner URL and one JSON
key of the managed master secret.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.render_aws_deploy_templates import (
    AwsTemplateRenderError,
    load_env_file,
    render_templates,
)

ROOT = Path(__file__).resolve().parents[3]
AWS_DEPLOY = ROOT / "deploy/aws"
ENV_EXAMPLE = AWS_DEPLOY / ".env.example"
OWNER_TASKS = ("migrations", "runtime-role-provision")


def _container(document: dict) -> tuple[dict[str, str], dict[str, str]]:
    container = document["containerDefinitions"][0]
    env = {item["name"]: item["value"] for item in container.get("environment", [])}
    secrets = {item["name"]: item["valueFrom"] for item in container["secrets"]}
    return env, secrets


@pytest.mark.parametrize("task", OWNER_TASKS)
def test_owner_task_takes_a_password_free_url_and_the_master_password_key(task):
    path = AWS_DEPLOY / "ecs/task-definitions" / f"{task}.json"
    env, secrets = _container(json.loads(path.read_text()))

    assert env["AIW_DATABASE_OWNER_URL"] == "${AIW_DATABASE_OWNER_URL}"
    assert secrets["AIW_DATABASE_OWNER_PASSWORD"] == (
        "${AIW_DATABASE_MASTER_SECRET_ARN}:password::"
    )


def test_render_points_owner_tasks_at_the_password_key_of_the_master_secret():
    example = load_env_file(ENV_EXAMPLE)
    rendered = {
        item.relative_path.stem: json.loads(item.rendered_text)
        for item in render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=ENV_EXAMPLE,
            allow_placeholder_values=True,
            task_definitions_only=True,
        )
    }

    assert "aiw_owner@" in example["AIW_DATABASE_OWNER_URL"]
    for task in OWNER_TASKS:
        env, secrets = _container(rendered[task])
        assert env["AIW_DATABASE_OWNER_URL"] == example["AIW_DATABASE_OWNER_URL"]
        assert secrets["AIW_DATABASE_OWNER_PASSWORD"] == (
            f"{example['AIW_DATABASE_MASTER_SECRET_ARN']}:password::"
        )


def test_render_requires_a_secrets_manager_master_secret_arn(tmp_path):
    env_file = tmp_path / "aws.env"
    env_file.write_text(
        ENV_EXAMPLE.read_text().replace(
            load_env_file(ENV_EXAMPLE)["AIW_DATABASE_MASTER_SECRET_ARN"],
            "arn:aws:rds:us-east-1:123456789012:db:aiw-staging-postgres",
        )
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_DATABASE_MASTER_SECRET_ARN must be a secretsmanager ARN",
    ):
        render_templates(deploy_dir=AWS_DEPLOY, env_file=env_file, task_definitions_only=True)


@pytest.mark.parametrize(
    ("in_env_file", "url"),
    [
        (True, "postgresql+psycopg://aiw_owner:canary@db.internal:5432/aiw"),
        (True, "postgresql+psycopg://aiw_owner:can/ary@db.internal:5432/aiw"),
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?password=canary"),
        (False, "postgresql+psycopg://aiw_owner:canary@db.internal:5432/aiw"),
        # urllib ends the URL at "#"; SQLAlchemy and libpq read a password after it.
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name=aiw#o&password=canary"),
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name=aiw#o&pass%77ord=canary"),
        (False, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name=aiw#o&password=canary"),
        (False, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name=aiw#o&pass%77ord=canary"),
        # SQLAlchemy reads user "a@b" and password "canary/x"; urllib reads user "a".
        (True, "postgresql+psycopg://a@b:canary/x@db.internal:5432/aiw"),
        # psycopg passes the key " password" to libpq, which skips the space.
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?%20password=canary"),
        # psycopg escapes values, not keys: a key with "=" or "'" adds password= to the conninfo.
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name%3Dx=%20password%3Dcanary%20application_name%3Dy"),
        (True, "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?application_name%3D%27=x&b=%20password%3Dcanary%20application_name%3Dy"),
    ],
)
def test_strict_render_rejects_an_owner_url_password_before_writing(
    tmp_path, monkeypatch, in_env_file, url
):
    example_line = f"AIW_DATABASE_OWNER_URL={load_env_file(ENV_EXAMPLE)['AIW_DATABASE_OWNER_URL']}\n"
    env_file = tmp_path / "aws.env"
    env_file.write_text(
        ENV_EXAMPLE.read_text().replace(
            example_line, f"AIW_DATABASE_OWNER_URL={url}\n" if in_env_file else ""
        )
    )
    # Without a file value, the renderer falls back to the process environment.
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", url)
    output_dir = tmp_path / "rendered"

    with pytest.raises(AwsTemplateRenderError, match="AIW_DATABASE_OWNER_URL must be") as excinfo:
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            output_dir=output_dir,
            task_definitions_only=True,
        )

    assert "canary" not in str(excinfo.value)
    assert "can/ary" not in str(excinfo.value)
    assert not output_dir.exists()


def test_render_keeps_an_owner_url_with_libpq_query_keywords(tmp_path):
    url = (
        "postgresql+psycopg://aiw_owner@db.internal:5432/aiw?sslmode=require&application_name=aiw"
        "&options=-c%20statement_timeout%3D0&target_session_attrs=read-write&connect_timeout=5"
    )
    example_line = f"AIW_DATABASE_OWNER_URL={load_env_file(ENV_EXAMPLE)['AIW_DATABASE_OWNER_URL']}\n"
    env_file = tmp_path / "aws.env"
    env_file.write_text(ENV_EXAMPLE.read_text().replace(example_line, f"AIW_DATABASE_OWNER_URL={url}\n"))

    rendered = {
        item.relative_path.stem: json.loads(item.rendered_text)
        for item in render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=True,
            task_definitions_only=True,
        )
    }

    for task in OWNER_TASKS:
        assert _container(rendered[task])[0]["AIW_DATABASE_OWNER_URL"] == url


def test_renderer_runs_with_the_standard_library_only():
    # The deploy-staging workflow calls the renderer with a bare python.
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            str(ROOT / "apps/api/scripts/render_aws_deploy_templates.py"),
            "--env-file",
            str(ENV_EXAMPLE),
            "--allow-placeholder-values",
            "--task-definitions-only",
        ],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr


def test_nothing_reads_the_synced_owner_url_secret():
    iam = (AWS_DEPLOY / "terraform/staging/iam.tf").read_text()
    first_boot = iam.split(
        'data "aws_iam_policy_document" "first_boot_execution_secrets"', maxsplit=1
    )[1].split("\ndata ", maxsplit=1)[0]
    readers = [
        *sorted((AWS_DEPLOY / "ecs").rglob("*.json")),
        ENV_EXAMPLE,
        AWS_DEPLOY / "README.md",
        ROOT / "apps/api/scripts/render_aws_deploy_templates.py",
    ]

    assert "aws_db_instance.main.master_user_secret[0].secret_arn" in first_boot
    assert "aws_kms_key.data.arn" in first_boot
    assert "database-owner-url" not in first_boot
    for path in readers:
        text = path.read_text()
        assert "AIW_DATABASE_OWNER_URL_SECRET_ARN" not in text, path
        assert "database-owner-url" not in text, path
