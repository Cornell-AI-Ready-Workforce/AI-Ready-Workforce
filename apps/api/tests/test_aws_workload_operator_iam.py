import re
from pathlib import Path


TERRAFORM_ROOT = Path(__file__).resolve().parents[3] / "deploy/aws/terraform"


def test_bootstrap_owns_scoped_workload_operator_principal():
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    operator = (bootstrap / "workload-operator.tf").read_text()
    outputs = (bootstrap / "outputs.tf").read_text()
    registry = operator.split('data "aws_iam_policy_document" "workload_operator_registry"', 1)[1].split(
        '\nresource "aws_iam_policy" "workload_operator_registry"', 1,
    )[0]
    findings = registry.split('sid = "ReadStagingImageFindings"', 1)[1].split("\n  }", 1)[0]
    assert set(re.findall(r'"(inspector2:[A-Za-z]+)"', findings)) == {
        "inspector2:ListCoverage", "inspector2:ListFindings",
    }
    assert 'resources = ["*"]' in findings
    assert 'test     = "StringEquals"' in findings
    assert 'variable = "aws:RequestedRegion"' in findings
    assert 'values   = [var.aws_region]' in findings

    assert 'resource "aws_iam_role" "workload_operator"' in operator
    assert 'identifiers = [var.trusted_deployer_principal_arn]' in operator
    assert 'variable = "aws:PrincipalAccount"' in operator
    assert 'values   = [var.aws_account_id]' in operator
    assert 'output "workload_operator_role_arn"' in outputs
    assert "aws_iam_role.workload_operator.arn" in outputs

    for repository in ("repository/aiw-api", "repository/aiw-app"):
        assert repository in operator
    for action in (
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:CompleteLayerUpload",
        "ecr:InitiateLayerUpload",
        "ecr:PutImage",
        "ecr:UploadLayerPart",
        "ecs:RegisterTaskDefinition",
        "ecs:RunTask",
        "ecs:CreateService",
        "ecs:UpdateService",
        "secretsmanager:PutSecretValue",
        "logs:FilterLogEvents",
        "cloudwatch:PutMetricAlarm",
        "sqs:ReceiveMessage",
        "scheduler:UpdateSchedule",
    ):
        assert f'"{action}"' in operator

    assert 'variable = "aws:RequestTag/project"' in operator
    assert 'variable = "aws:RequestTag/environment"' in operator
    assert 'variable = "ecs:cluster"' in operator
    assert 'variable = "iam:PassedToService"' in operator
    assert 'variable = "aws:ResourceTag/project"' in operator
    assert 'variable = "aws:ResourceTag/environment"' in operator
    register_tasks = operator.split(
        'sid       = "RegisterTaggedTaskDefinitions"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'resources = ["*"]' in register_tasks
    assert "resources = local.workload_task_definition_arns" not in register_tasks
    assert 'variable = "aws:RequestTag/project"' in register_tasks
    assert 'values   = ["aiw"]' in register_tasks
    assert 'variable = "aws:RequestTag/environment"' in register_tasks
    assert 'values   = ["staging"]' in register_tasks
    assert 'test     = "ForAllValues:StringEquals"' in register_tasks
    assert 'variable = "aws:TagKeys"' in register_tasks
    assert 'values   = ["environment", "project"]' in register_tasks

    rds_secret = operator.split(
        'sid       = "ReadRdsManagedMasterSecret"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert "secret:rds!db-*" in rds_secret
    assert (
        'variable = "secretsmanager:ResourceTag/aws:rds:primaryDBInstanceArn"'
        in rds_secret
    )
    assert (
        'values   = ["arn:aws:rds:${var.aws_region}:'
        '${var.aws_account_id}:db:aiw-staging-postgres"]'
        in rds_secret
    )
    assert (
        'variable = "secretsmanager:ResourceTag/'
        'aws:secretsmanager:owningService"' in rds_secret
    )
    assert 'values   = ["rds"]' in rds_secret
    assert '"ecs:DeregisterTaskDefinition"' not in operator

    for scoped_resource in (
        "cluster/aiw-staging",
        "service/aiw-staging/aiw-dedicated-api",
        "service/aiw-staging/aiw-dedicated-worker",
        "service/aiw-staging/aiw-dedicated-app",
        "secret:aiw/staging/*",
        "log-group:/aiw/staging/operations:*",
        "aiw-audit-schedule-dlq",
        "aiw-analytics-schedule-dlq",
        "schedule/default/aiw-dedicated-audit-chain-nightly",
        "schedule/default/aiw-dedicated-analytics-delivery-hourly",
        "aiw-job-queue-failed-permanent",
        "aiw-audit-schedule-dlq-visible",
    ):
        assert scoped_resource in operator
    assert "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${name}" in operator

    for broad_action in (
        "ecr:*",
        "ecs:*",
        "secretsmanager:*",
        "logs:*",
        "cloudwatch:*",
        "sqs:*",
        "scheduler:*",
        "iam:*",
    ):
        assert f'"{broad_action}"' not in operator

    unavoidable_wildcard_sids = {
        "ReadStagingImageFindings",
        "AuthorizeEcrClient",
        "DescribeTaskDefinitions",
        "ListStagingTasks",
        "RegisterTaggedTaskDefinitions",
    }
    for statement in operator.split("  statement {")[1:]:
        statement = statement.split("\n  }", maxsplit=1)[0]
        if 'resources = ["*"]' not in statement:
            continue
        sid_match = re.search(r'sid\s*=\s*"([^"]+)"', statement)
        assert sid_match is not None
        assert sid_match.group(1) in unavoidable_wildcard_sids
        assert "condition {" in statement
