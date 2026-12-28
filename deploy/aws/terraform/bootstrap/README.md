# Terraform bootstrap

This root creates the private, versioned, KMS-encrypted S3 backend, the
account-bound deployment role used by the staging root, the separately
human-assumable workload-operator role used by the live gates, and the GitHub
OIDC role used by manual day-two service releases. The two human roles trust
only `trusted_deployer_principal_arn` in the exact account. The GitHub role
trusts this repository's numeric IDs, `main` ref, workflow name, audience, and
exact `staging` environment subject. The operator lives
here because bootstrap owns that trust boundary; placing it in staging would
require the Terraform deployer to provision a human principal and duplicate
the trust input. This root does not reference the organization AWS Config
bucket. The deployment role is split into
concern-scoped policies: mutable actions use exact staging ARNs or staging tag
conditions, unavoidable catalog/create calls are enumerated explicitly, and
regional discovery is pinned to `aws_region`. Its IAM role-management policy
can target only the named ECS task roles and cannot modify the deployment role
itself. A separate policy permits the staging root to manage only the exact
EventBridge Scheduler execution role, schedule names, DLQ names, and alarm
names declared for synthetic staging.

The `aiw-staging-terraform-protection` policy grants the staging deployment role
WAF, ECR enhanced scanning, Inspector, GuardDuty, and
finding-rule permissions. Regional resource ARNs and discovery conditions limit
its scope. Its minified policy must stay within 6144 characters. Apply bootstrap
before staging so these permissions and the required service-linked role grants
exist before staging creates the resources.

The root intentionally has no active backend block on first checkout. An S3
backend assumes its bucket already exists, so configuring this root to use the
bucket it creates would be circular. Gate A may run `terraform init
-backend=false` and `terraform validate`, but `-backend=false` does not
initialize a local backend for apply.

For the first authorized creation:

1. Copy `terraform.tfvars.example` to the ignored `terraform.tfvars`, replace
   every placeholder, and run `terraform init`. With no backend block,
   Terraform initializes its default local backend.
2. Review and run `terraform apply`. This is the only step that creates the
   state bucket, KMS key, deployment role, and workload-operator role.
3. Copy `backend.s3.tf.example` to the ignored `backend.s3.tf`. Copy
   `backend.hcl.example` to the ignored `backend.hcl`, replacing its bucket and
   KMS placeholders with the apply outputs.
4. Run `terraform init -migrate-state -backend-config=backend.hcl`, review the
   migration prompt, and verify the local state was copied before removing any
   backup.

After migration, this root and the staging root use native S3 lock files;
DynamoDB locking is not used. No command in this directory creates resources
unless an operator explicitly runs `terraform apply`.

Before the first apply that adds GitHub release access, list the account's IAM
OIDC providers. If
`arn:aws:iam::<account>:oidc-provider/token.actions.githubusercontent.com`
already exists, import that exact ARN as
`aws_iam_openid_connect_provider.github_actions` before planning; never try to
create a duplicate or delete a provider shared by another workload. The
reviewed plan may add only the provider when absent, the
`aiw-staging-github-release` role and policy attachment, and its output. The
workflow has no Terraform, secret-value, first-boot, migration, or service
create/delete permissions.

- `github_repository_owner` — GitHub owner login with the spelling and case used in the OIDC subject.
- `github_repository_name` — GitHub repository name with the spelling and case used in the OIDC subject.
- `github_repository_id` — Numeric GitHub repository ID as a quoted string.
- `github_repository_owner_id` — Numeric GitHub owner ID as a quoted string.

## Legacy CI runner resources

The workflows use GitHub-hosted runners. Keep `enable_codebuild_ci_runner = false`
for this repository. The steps below apply to legacy installations that still
provision the CodeBuild resources.
The connection ARN and console URL outputs are available only when the runner
is enabled.

Run these commands from the repository root with the existing bootstrap backend
and inputs. The runner's logs key and log group are owned here, without staging
state dependencies. Review each saved plan before applying it.

1. Create the pending connection:

   ```bash
   terraform -chdir=deploy/aws/terraform/bootstrap plan \
     -target='aws_codeconnections_connection.ci_github[0]' \
     -out=/private/tmp/aiw-ci-connection.tfplan
   terraform -chdir=deploy/aws/terraform/bootstrap apply /private/tmp/aiw-ci-connection.tfplan
   ```

2. The organization owner opens `ci_github_connection_console_url`, completes
   `aiw-staging-ci-github` using the GitHub App installation, and selects
   **Only select repositories**. Select `github_repository_name` under `github_repository_owner`. Confirm the connection is
   `AVAILABLE`. `GetConnectionToken` cannot be restricted by repository in IAM;
   the installation restriction is required.
3. Check regional [CodeBuild Service Quotas](https://docs.aws.amazon.com/codebuild/latest/userguide/limits.html)
   for Linux/Medium and ARM/Medium concurrent builds. Defaults can be 1. Request
   increases where needed to at least 6 Linux/Medium and 1 ARM/Medium builds.
4. Create the remaining runner resources:

   ```bash
   terraform -chdir=deploy/aws/terraform/bootstrap plan \
     -target='aws_kms_key.ci_logs[0]' \
     -target='aws_kms_alias.ci_logs[0]' \
     -target='aws_cloudwatch_log_group.ci_runner[0]' \
     -target='aws_iam_role.ci_runner[0]' \
     -target='aws_iam_role_policy.ci_runner[0]' \
     -target='aws_codebuild_project.ci_runner[0]' \
     -target='aws_codebuild_webhook.ci_runner[0]' \
     -out=/private/tmp/aiw-ci-runners.tfplan
   terraform -chdir=deploy/aws/terraform/bootstrap apply /private/tmp/aiw-ci-runners.tfplan
   ```

The webhook explicitly sets
[`requires_comment_approval = "DISABLED"`](https://docs.aws.amazon.com/codebuild/latest/APIReference/API_PullRequestBuildPolicy.html).
Owner decision 2026-09-23: the repository is private and PRs come only from
organization members and Dependabot.
