import json
import os
import re
import subprocess
from pathlib import Path

import pytest

AWS_DEPLOY = Path(__file__).resolve().parents[3] / "deploy/aws"
STAGING_TERRAFORM = AWS_DEPLOY / "terraform/staging"
AUDIT_SCHEDULE = AWS_DEPLOY / "eventbridge-scheduler/audit-chain-nightly.json"
AUDIT_TASK = AWS_DEPLOY / "ecs/task-definitions/audit-verify.json"


def _terraform_value(source, name):
    assignment = re.search(rf"(?m)^[ \t]*{re.escape(name)}[ \t]*=[ \t]*(.+)$", source)
    assert assignment is not None, name
    return json.loads(assignment[1])


def test_terraform_schedule_input_matches_json_schedule_input():
    terraform = (STAGING_TERRAFORM / "scheduled-operations.tf").read_text()
    heredoc = re.search(
        r"(?ms)^[ \t]*audit_schedule_input[ \t]*=[ \t]*<<-?(\w+)[ \t]*\n(.*?)^[ \t]*\1[ \t]*$",
        terraform,
    )
    assert heredoc is not None
    schedule_input = json.loads(AUDIT_SCHEDULE.read_text())["Target"]["Input"]

    assert json.loads(heredoc[2]) == json.loads(schedule_input)


def test_terraform_log_filter_matches_the_task_heartbeat():
    terraform = (STAGING_TERRAFORM / "audit-verification.tf").read_text()
    (container,) = json.loads(AUDIT_TASK.read_text())["containerDefinitions"]
    marker = re.search(r"\becho[ \t]+([A-Z][A-Z0-9_]+)[ \t]*(?:;|$)", container["command"][-1])
    assert marker is not None

    assert _terraform_value(terraform, "pattern") == json.dumps(marker[1])


def test_terraform_alarm_matches_the_cloudwatch_json():
    terraform = (STAGING_TERRAFORM / "audit-verification.tf").read_text()
    locals_source = (STAGING_TERRAFORM / "locals.tf").read_text()
    (alarm,) = json.loads((AWS_DEPLOY / "cloudwatch/audit-chain-alarms.json").read_text())["alarms"]
    alarm_name = _terraform_value(terraform, "alarm_name").replace(
        "${local.name_prefix}", _terraform_value(locals_source, "name_prefix")
    )
    assert alarm["AlarmName"] == alarm_name

    for json_field, terraform_field in (
        ("ComparisonOperator", "comparison_operator"),
        ("Threshold", "threshold"),
        ("EvaluationPeriods", "evaluation_periods"),
        ("DatapointsToAlarm", "datapoints_to_alarm"),
        ("TreatMissingData", "treat_missing_data"),
    ):
        assert alarm[json_field] == _terraform_value(terraform, terraform_field), json_field

    (expression,) = [query["Expression"] for query in alarm["Metrics"] if query["ReturnData"]]
    (metric,) = [query["MetricStat"] for query in alarm["Metrics"] if not query["ReturnData"]]
    assert expression == _terraform_value(terraform, "expression")
    assert metric["Period"] == _terraform_value(terraform, "period")


@pytest.mark.parametrize(
    ("scheduled_time", "exit_status", "emits_success"),
    [
        ("2026-12-09T07:00:00Z", 0, True),
        ("2026-12-09T07:00:00Z", 1, False),
        ("2026-12-09T07:00:00Z", 137, False),
        ("2026-12-08T07:00:00Z", 0, False),
        ("", 0, False),
    ],
)
def test_only_a_timely_successful_scheduled_task_emits_the_heartbeat(
    tmp_path, scheduled_time, exit_status, emits_success
):
    schedule = json.loads(AUDIT_SCHEDULE.read_text())
    task = json.loads(AUDIT_TASK.read_text())
    override, = json.loads(schedule["Target"]["Input"])["containerOverrides"]
    container, = task["containerDefinitions"]
    assert override["name"] == container["name"]
    scheduled_time_env, = override["environment"]
    assert scheduled_time_env["value"] == "<aws.scheduler.scheduled-time>"

    *shell, script = container["command"]
    result = subprocess.run(
        [*shell, f"python() {{ return {exit_status}; }}\ndate() {{ echo 2026-12-09; }}\n{script}"],
        env={"HOME": str(tmp_path), "PATH": os.defpath, scheduled_time_env["name"]: scheduled_time},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == exit_status
    assert result.stdout.splitlines() == (["AIW_AUDIT_CHAIN_NIGHTLY_OK"] if emits_success else [])
