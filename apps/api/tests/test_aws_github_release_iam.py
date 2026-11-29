import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
GITHUB_ACTIONS_TERRAFORM = ROOT / "deploy" / "aws" / "terraform" / "bootstrap" / "github-actions.tf"
BOOTSTRAP_OUTPUTS = ROOT / "deploy" / "aws" / "terraform" / "bootstrap" / "outputs.tf"
RUNNER_TERRAFORM = GITHUB_ACTIONS_TERRAFORM.parent / "ci-runners.tf"


def _section(source: str, start: str, end: str) -> str:
    return source.split(start, maxsplit=1)[1].split(end, maxsplit=1)[0]


def _assert_single_literal_statement(trust: str) -> None:
    statements = re.findall(r"^[ \t]*statement\s*\{", trust, flags=re.MULTILINE)
    assert len(statements) == 1, "release trust must have exactly one statement"
    for directive in ("dynamic", "source_policy_documents", "override_policy_documents"):
        assert not re.search(rf"\b{directive}\b", trust), f"release trust must not use {directive}"


def test_ci_runner_uses_the_configured_repository_for_its_description_and_source():
    project = _section(
        RUNNER_TERRAFORM.read_text(), 'resource "aws_codebuild_project" "ci_runner"',
        'resource "aws_codebuild_webhook" "ci_runner"',
    )
    repository = "${var.github_repository_owner}/${var.github_repository_name}"
    assert _has_assignment(project, "description", f'"GitHub Actions CI runners for {repository}"')
    assert _has_assignment(project, "location", f'"https://github.com/{repository}"')


def _has_assignment(source: str, name: str, value: str) -> bool:
    return (
        re.search(
            rf"\b{re.escape(name)}\s*=\s*{re.escape(value)}",
            source,
        )
        is not None
    )


def _action_list(source: str) -> list[str]:
    return [
        action
        for block in re.findall(r"\bactions\s*=\s*\[(.*?)]", source, re.DOTALL)
        for action in re.findall(r'"([a-z0-9]+:[A-Za-z0-9*?]+)"', block)
    ]


def _actions(source: str) -> set[str]:
    return set(_action_list(source))


def _list_assignment(source: str, name: str) -> tuple[str, ...]:
    block = re.search(
        rf"\b{re.escape(name)}\s*=\s*\[(.*?)]",
        source,
        re.DOTALL,
    )
    assert block is not None
    return tuple(re.findall(r'"([^"]+)"', block.group(1)))


def _statement(source: str, sid: str) -> str:
    return re.split(
        rf'\bsid\s*=\s*"{re.escape(sid)}"',
        source,
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]


def _condition(source: str, variable: str) -> str:
    return next(
        block
        for block in re.findall(r"\bcondition\s*\{(.*?)\n\s*}", source, re.DOTALL)
        if f'variable = "{variable}"' in block
    )


def test_ci_runner_permissions_are_limited_to_its_logs_and_connection():
    terraform = (GITHUB_ACTIONS_TERRAFORM.parent / "ci-runners.tf").read_text()
    trust = _section(
        terraform, 'data "aws_iam_policy_document" "ci_runner_assume_role"',
        'resource "aws_iam_role" "ci_runner"',
    )
    assert 'identifiers = ["codebuild.amazonaws.com"]' in trust
    assert _has_assignment(
        _condition(trust, "aws:SourceAccount"), "values", "[var.aws_account_id]",
    )
    assert _list_assignment(_condition(trust, "aws:SourceArn"), "values") == (
        "arn:aws:codebuild:${var.aws_region}:${var.aws_account_id}:project/aiw-staging-ci",
    )
    permissions = _section(
        terraform, 'data "aws_iam_policy_document" "ci_runner"',
        'resource "aws_iam_role_policy" "ci_runner"',
    )
    assert _actions(permissions) == {
        "logs:CreateLogStream", "logs:PutLogEvents",
        "codeconnections:GetConnection", "codeconnections:GetConnectionToken",
    }
    assert _has_assignment(
        _statement(permissions, "WriteRunnerLogs"), "resources",
        '["${aws_cloudwatch_log_group.ci_runner[count.index].arn}:*"]',
    )
    assert _has_assignment(
        _statement(permissions, "UseGitHubConnection"), "resources",
        "[aws_codeconnections_connection.ci_github[count.index].arn]",
    )
    role = _section(
        terraform, 'resource "aws_iam_role" "ci_runner"',
        'data "aws_iam_policy_document" "ci_runner"',
    )
    assert "managed_policy_arns" not in role
    bootstrap = "\n".join(path.read_text() for path in GITHUB_ACTIONS_TERRAFORM.parent.glob("*.tf"))
    attachments = re.findall(
        r'resource "aws_iam_(?:role_policy_attachment|policy_attachment|role_policy_attachments_exclusive)" '
        r'"[^"]+" \{(.*?)\n}', bootstrap, re.DOTALL,
    )
    assert all(
        re.search(r"aws_iam_role\.ci_runner(?:\.|\[)", block) is None and '"aiw-staging-ci-runner"' not in block
        for block in attachments
    )


def test_ci_logs_have_a_dedicated_key_and_exact_encryption_context():
    terraform = (GITHUB_ACTIONS_TERRAFORM.parent / "ci-runners.tf").read_text()
    policy = _section(
        terraform, 'data "aws_iam_policy_document" "ci_logs_kms"',
        'resource "aws_kms_key" "ci_logs"',
    )
    assert 'identifiers = ["arn:aws:iam::${var.aws_account_id}:root"]' in policy
    assert 'identifiers = ["logs.${var.aws_region}.amazonaws.com"]' in policy
    context = _condition(policy, "kms:EncryptionContext:aws:logs:arn")
    assert _has_assignment(context, "test", '"ArnEquals"')
    assert _list_assignment(context, "values") == (
        "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/ci/runner",
    )
    key = _section(terraform, 'resource "aws_kms_key" "ci_logs"', 'resource "aws_kms_alias" "ci_logs"')
    assert _has_assignment(key, "enable_key_rotation", "true")
    assert _has_assignment(key, "policy", "data.aws_iam_policy_document.ci_logs_kms[count.index].json")
    logs = _section(
        terraform, 'resource "aws_cloudwatch_log_group" "ci_runner"',
        'data "aws_iam_policy_document" "ci_runner_assume_role"',
    )
    assert _has_assignment(logs, "name", '"/aiw/ci/runner"')
    assert _has_assignment(logs, "kms_key_id", "aws_kms_key.ci_logs[count.index].arn")
    assert 'data "aws_kms_key"' not in terraform


def test_ci_webhook_runs_repo_workflow_jobs_without_comment_approval():
    terraform = (GITHUB_ACTIONS_TERRAFORM.parent / "ci-runners.tf").read_text()
    webhook = terraform[terraform.index('resource "aws_codebuild_webhook" "ci_runner"'):]
    # The provider marks this block Computed: deleting it reverts to AWS's
    # ALL_PULL_REQUESTS approval default with no plan diff.
    assert _has_assignment(webhook, "requires_comment_approval", '"DISABLED"')
    assert _has_assignment(webhook, "pattern", '"WORKFLOW_JOB_QUEUED"')
    assert "scope_configuration" not in webhook


def test_codebuild_resources_and_policy_documents_require_explicit_opt_in():
    terraform = (GITHUB_ACTIONS_TERRAFORM.parent / "ci-runners.tf").read_text()
    setting = _section(terraform, 'variable "enable_codebuild_ci_runner" {', "\n}")
    assert _has_assignment(setting, "default", "false")
    runner_blocks = (
        'resource "aws_codeconnections_connection" "ci_github"',
        'resource "aws_kms_key" "ci_logs"',
        'resource "aws_kms_alias" "ci_logs"',
        'resource "aws_cloudwatch_log_group" "ci_runner"',
        'resource "aws_iam_role" "ci_runner"',
        'resource "aws_iam_role_policy" "ci_runner"',
        'resource "aws_codebuild_project" "ci_runner"',
        'resource "aws_codebuild_webhook" "ci_runner"',
        'data "aws_iam_policy_document" "ci_logs_kms"',
        'data "aws_iam_policy_document" "ci_runner_assume_role"',
        'data "aws_iam_policy_document" "ci_runner"',
    )
    for header in runner_blocks:
        block = _section(terraform, f"{header} {{", "\n}")
        assert _has_assignment(block, "count", "var.enable_codebuild_ci_runner ? 1 : 0"), header


def test_codebuild_connection_outputs_are_null_when_the_runner_is_disabled():
    terraform = BOOTSTRAP_OUTPUTS.read_text()
    outputs = {
        "ci_github_connection_arn": "aws_codeconnections_connection.ci_github[0].arn",
        "ci_github_connection_console_url": (
            '"https://${var.aws_region}.console.aws.amazon.com/codesuite/settings/connections?region=${var.aws_region}"'
        ),
    }
    for name, enabled_value in outputs.items():
        block = _section(terraform, f'output "{name}" {{', "\n}")
        assert _has_assignment(block, "value", f"var.enable_codebuild_ci_runner ? {enabled_value} : null"), name


def test_github_release_role_trusts_only_the_staging_environment_workflow_claims():
    terraform = GITHUB_ACTIONS_TERRAFORM.read_text()
    outputs = BOOTSTRAP_OUTPUTS.read_text()

    provider = _section(
        terraform,
        'resource "aws_iam_openid_connect_provider" "github_actions" {',
        '\ndata "aws_iam_policy_document" "github_release_assume_role"',
    )
    assert _has_assignment(
        provider,
        "url",
        '"https://token.actions.githubusercontent.com"',
    )
    assert _has_assignment(
        provider,
        "client_id_list",
        '["sts.amazonaws.com"]',
    )
    assert "thumbprint_list" not in provider
    assert "ignore_changes = [tags, tags_all]" in provider

    trust = _section(
        terraform,
        'data "aws_iam_policy_document" "github_release_assume_role" {',
        '\nresource "aws_iam_role" "github_release"',
    )
    _assert_single_literal_statement(trust)
    assert 'effect  = "Allow"' in trust
    assert _actions(trust) == {"sts:AssumeRoleWithWebIdentity"}
    assert "identifiers = [aws_iam_openid_connect_provider.github_actions.arn]" in trust
    identity = {
        "github_repository_owner": "example-org",
        "github_repository_name": "example-repo",
        "github_repository_id": "234567891",
        "github_repository_owner_id": "98765432",
    }

    def substitute_identity(match: re.Match[str]) -> str:
        if match[1]:
            return identity[match[1]]
        return f'"{identity[match[2]]}"'

    trust = re.sub(r"\$\{var\.(\w+)\}|\bvar\.(\w+)", substitute_identity, trust)
    expected_claims = {
        "aud": "sts.amazonaws.com",
        "sub": "repo:example-org/example-repo:environment:staging",
        "repository_id": "234567891",
        "repository_owner_id": "98765432",
        "ref": "refs/heads/main",
        "workflow": "deploy-staging",
    }
    assert len(re.findall(r"\bcondition\s*\{", trust)) == len(expected_claims)
    allowed_claims = {}
    for claim, value in expected_claims.items():
        condition = _condition(
            trust,
            f"token.actions.githubusercontent.com:{claim}",
        )
        assert 'test     = "StringEquals"' in condition
        allowed_claims[claim] = _list_assignment(condition, "values")
        assert allowed_claims[claim] == (value,)

    def accepted(claims: dict[str, str]) -> bool:
        return all(claims[claim] in allowed for claim, allowed in allowed_claims.items())

    assert accepted(expected_claims)
    for changed_claim in (
        {"sub": "repo:example-org/example-repo:ref:refs/heads/main"},
        {"sub": "repo:example-org/example-repo:environment:production"},
        {"sub": "repo:example-org/example-repo:pull_request"},
        {"repository_id": "345678912"},
    ):
        assert not accepted(expected_claims | changed_claim)

    assert 'resource "aws_iam_role" "github_release"' in terraform
    assert _has_assignment(
        terraform,
        "name",
        '"aiw-staging-github-release"',
    )
    assert _has_assignment(
        terraform,
        "assume_role_policy",
        "data.aws_iam_policy_document.github_release_assume_role.json",
    )
    assert "length(data.aws_iam_policy_document.github_release_assume_role.minified_json) <= 2048" in terraform
    assert 'output "github_release_role_arn"' in outputs
    assert "aws_iam_role.github_release.arn" in outputs


def test_github_release_policy_can_only_publish_and_roll_out_three_services():
    terraform = GITHUB_ACTIONS_TERRAFORM.read_text()
    policy = _section(
        terraform,
        'data "aws_iam_policy_document" "github_release_permissions" {',
        '\nresource "aws_iam_policy" "github_release"',
    )

    expected_actions = {
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:CompleteLayerUpload",
        "ecr:DescribeImageScanFindings",
        "ecr:DescribeImages",
        "ecr:GetAuthorizationToken",
        "ecr:GetDownloadUrlForLayer",
        "ecr:InitiateLayerUpload",
        "ecr:PutImage",
        "ecr:UploadLayerPart",
        "ecs:DescribeServices",
        "ecs:DescribeTaskDefinition",
        "ecs:DescribeTasks",
        "ecs:ListTasks",
        "ecs:RegisterTaskDefinition",
        "ecs:TagResource",
        "ecs:UpdateService",
        "iam:PassRole",
        "inspector2:ListCoverage",
        "inspector2:ListFindings",
    }
    action_list = _action_list(policy)
    assert "not_actions" not in policy
    assert set(action_list) == expected_actions
    assert len(action_list) == len(expected_actions) + 2
    for action in expected_actions:
        expected_count = 3 if action == "ecs:UpdateService" else 1
        assert action_list.count(action) == expected_count

    authorize_ecr = _statement(policy, "AuthorizeEcrClient")
    assert _list_assignment(authorize_ecr, "actions") == ("ecr:GetAuthorizationToken",)
    assert _list_assignment(authorize_ecr, "resources") == ("*",)
    requested_region = _condition(authorize_ecr, "aws:RequestedRegion")
    assert 'test     = "StringEquals"' in requested_region
    assert "values   = [var.aws_region]" in requested_region

    registry = _statement(policy, "PublishAndScanStagingImages")
    assert set(_list_assignment(registry, "actions")) == {
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:CompleteLayerUpload",
        "ecr:DescribeImageScanFindings",
        "ecr:DescribeImages",
        "ecr:GetDownloadUrlForLayer",
        "ecr:InitiateLayerUpload",
        "ecr:PutImage",
        "ecr:UploadLayerPart",
    }
    assert set(_list_assignment(registry, "resources")) == {
        "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-api",
        "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-app",
    }

    findings = _statement(policy, "ReadStagingImageFindings")
    assert set(_list_assignment(findings, "actions")) == {"inspector2:ListCoverage", "inspector2:ListFindings"}
    assert _list_assignment(findings, "resources") == ("*",)
    requested_region = _condition(findings, "aws:RequestedRegion")
    assert 'test     = "StringEquals"' in requested_region
    assert "values   = [var.aws_region]" in requested_region

    services = _statement(policy, "ReadStagingServices")
    assert _list_assignment(services, "actions") == ("ecs:DescribeServices",)
    assert set(_list_assignment(services, "resources")) == {
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-api",
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-worker",
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-app",
    }
    assert "cluster/aiw-staging" in services

    for service, family in (
        ("api", "aiw-dedicated-api"),
        ("worker", "aiw-dedicated-worker"),
        ("app", "aiw-dedicated-app"),
    ):
        deploy = _statement(policy, f"Deploy{service.title()}Service")
        assert _list_assignment(deploy, "actions") == ("ecs:UpdateService",)
        assert _list_assignment(deploy, "resources") == (
            f"arn:aws:ecs:${{var.aws_region}}:${{var.aws_account_id}}:service/aiw-staging/aiw-dedicated-{service}",
        )
        task_definition = _condition(deploy, "ecs:task-definition")
        assert (
            f'values   = ["arn:aws:ecs:${{var.aws_region}}:${{var.aws_account_id}}:task-definition/{family}:*"]'
            in task_definition
        )
        assert 'variable = "ecs:task-definition"' in deploy
        assert 'variable = "aws:ResourceTag/project"' in deploy
        assert 'variable = "aws:ResourceTag/environment"' in deploy

    list_tasks = _statement(policy, "ListStagingTasks")
    assert _list_assignment(list_tasks, "actions") == ("ecs:ListTasks",)
    assert _list_assignment(list_tasks, "resources") == ("*",)
    assert 'variable = "ecs:cluster"' in list_tasks
    assert "cluster/aiw-staging" in list_tasks

    describe_tasks = _statement(policy, "DescribeStagingTasks")
    assert _list_assignment(describe_tasks, "actions") == ("ecs:DescribeTasks",)
    assert _list_assignment(describe_tasks, "resources") == (
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task/aiw-staging/*",
    )
    assert 'variable = "ecs:cluster"' in describe_tasks
    assert "cluster/aiw-staging" in describe_tasks

    pass_roles = _statement(policy, "PassStagingServiceRoles")
    assert _list_assignment(pass_roles, "actions") == ("iam:PassRole",)
    assert set(_list_assignment(pass_roles, "resources")) == {
        "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-execution",
        "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-task",
        "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-app-task",
    }
    assert 'variable = "iam:PassedToService"' in pass_roles
    assert 'values   = ["ecs-tasks.amazonaws.com"]' in pass_roles

    registration = _statement(policy, "RegisterTaggedTaskDefinitions")
    assert _list_assignment(registration, "actions") == ("ecs:RegisterTaskDefinition",)
    expected_task_definitions = {
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-api:*",
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-worker:*",
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-app:*",
    }
    assert set(_list_assignment(registration, "resources")) == (expected_task_definitions)
    assert 'variable = "aws:RequestTag/project"' in registration
    assert 'values   = ["aiw"]' in registration
    assert 'variable = "aws:RequestTag/environment"' in registration
    assert 'values   = ["staging"]' in registration
    assert 'variable = "aws:TagKeys"' in registration

    tag_registration = _statement(policy, "TagRegisteredTaskDefinitions")
    assert _list_assignment(tag_registration, "actions") == ("ecs:TagResource",)
    assert set(_list_assignment(tag_registration, "resources")) == (expected_task_definitions)
    assert 'variable = "ecs:CreateAction"' in tag_registration
    assert 'values   = ["RegisterTaskDefinition"]' in tag_registration
    assert 'variable = "aws:RequestTag/project"' in tag_registration
    assert 'variable = "aws:RequestTag/environment"' in tag_registration

    describe_task_definitions = _statement(policy, "DescribeTaskDefinitions")
    assert _list_assignment(describe_task_definitions, "actions") == ("ecs:DescribeTaskDefinition",)
    assert _list_assignment(describe_task_definitions, "resources") == ("*",)
    requested_region = _condition(
        describe_task_definitions,
        "aws:RequestedRegion",
    )
    assert "values   = [var.aws_region]" in requested_region

    for forbidden in (
        "ecs:CreateService",
        "ecs:DeleteService",
        "ecs:RunTask",
        "kms:Decrypt",
        "logs:GetLogEvents",
        "secretsmanager:GetSecretValue",
    ):
        assert forbidden not in policy

    assert 'resource "aws_iam_policy" "github_release"' in terraform
    assert "length(data.aws_iam_policy_document.github_release_permissions.minified_json) <= 6144" in terraform
    assert 'resource "aws_iam_role_policy_attachment" "github_release"' in terraform
    assert "role       = aws_iam_role.github_release.name" in terraform
    assert "policy_arn = aws_iam_policy.github_release.arn" in terraform
