# AIW synthetic staging Terraform

This is the single opinionated root for the non-HA, synthetic-only AWS staging
environment. It creates the VPC, managed data plane, ECS cluster, image
repositories, ALB, DNS records, IAM roles, secret containers, and cost
monitoring, including exact app/API aliases and the wildcard tenant alias under
the app hostname. When `app_domain_name` starts with `app.`, a second wildcard
alias covers the parent domain (for example, `*.ai-ready-workforce.ai.cornell.edu`).
Exact named DNS records retain precedence. The ACM certificate must cover both
wildcard hostname forms used by the deployment. The frontend derives the same
parent from `AIW_APP_BASE_DOMAIN`; no second domain setting is needed.
It also owns the durable async plumbing: two encrypted schedule
DLQs, their customer-managed KMS key, the Scheduler execution role, job/DLQ
alarms, and conditional schedule definitions. Backend and variable files containing real
account values stay untracked; copy the checked-in examples locally.

Both the S3 backend and the AWS provider assume the bootstrap-created
deployment role. The backend assumption controls state access; the provider
assumption separately ensures every resource API call uses the restricted,
account-bound role rather than the operator's base credentials.

No command in this directory creates resources unless an operator explicitly
runs `terraform apply`. Gate A validation uses only `terraform init
-backend=false`, `terraform fmt -check`, and `terraform validate`.

## Scheduled operations

The foundation apply creates the KMS key, DLQs, execution role, and alarms but
does not create either schedule. Keep `scheduled_operations_enabled = false`
and both task-definition variables null for this staging profile: Gate F runs
the audit verifier manually, while external analytics delivery is disabled.
Null, family-only, cross-account, cross-region, or wrong-family task-definition
values fail closed if the coupled schedule feature is used in a future profile. The JSON files under
`eventbridge-scheduler/`, `sqs/`, `cloudwatch/`, and `iam/` remain the rendered
runtime contracts; Terraform is the owner of the durable resources.

## ALB ingress modes

`alb_ingress_cidrs` accepts only IPv4 `/24` or narrower networks. When it is
omitted, the HTTP provider reads `https://checkip.amazonaws.com/` at plan time
and admits only that operator IPv4 address as a `/32`. Set an explicit CIDR for
deterministic plans or VPN use; a corporate or VPN range broader than `/24`
requires a separately reviewed security-policy change.

Set `public_alb_ingress_enabled = true` and leave `alb_ingress_cidrs` null to
admit public IPv4 traffic to the HTTP redirect and HTTPS listener. Protected
application routes remain credential-gated and operator token minting remains
Redis rate-limited. This public mode does not make ECS, PostgreSQL, or Valkey
public and does not establish a provider-webhook contract. Gate H inherits the
selected mode and makes no ingress change.

## Protection and audit logs

- WAF protects the public ALB with three AWS managed rule groups. Five common
  body rules count matches while workspace payloads are reviewed.
- WAF BLOCK and COUNT logs use the shared CloudWatch Logs KMS key and expire
  after 30 days. No alarm reports blocked requests: internet scanners alone
  exceed any useful count threshold.
- ECR enhanced scanning scans `aiw-*` repositories on push. Both release gates
  require zero HIGH and CRITICAL findings.
- GuardDuty enables foundational sources and RDS login monitoring. Findings
  with severity 4 or higher go through EventBridge to the encrypted alerts topic.
- Root-account MFA was confirmed enabled on 2026-09-21. Human roles
  authenticate through the Cornell SSO identity provider, so no separate MFA
  condition is placed on the deployment or operator role trust.

## Not adopted

- Performance Insights CMK: forces RDS replacement.
- IAM database authentication.
- X-Ray tracing.
- Enhanced RDS Insights and enhanced Container Insights.
- Private app-to-API path: later.
- Organization CloudTrail and Security Hub: later.
- VPC flow logs: the staging VPC already has an account-level flow log to the
  CloudWatch Logs group `cu-cis-aireadywf-flowlogs` (created 2026-07-29, not
  managed by this root).

## Batch capacity

Both stages require one deployment per service, no pending tasks and equal
running and desired counts before they check the database or open work.
`scale-batch` checks the live RDS class against an 80% connection budget.
The limits of 450 and 901 connections are nominal. RDS reserves some memory.
A rolling deploy at batch size can double the possible connections from 396
to 792 while old and new tasks overlap. That exceeds the large class budget.

Close entry before `scale-rest`. Its `open-work-read` migrations task needs
green CI and `aiw-admin`. It blocks on outstanding work or session activity
in the last 30 minutes. The migrations role must own `sessions`. The task
validates registry coverage under an exclusive table lock and rolls back.
A failed check or lock timeout blocks scaling. The stage checks ECS stability
again after the task, before changing limits or counts. Every scale stage
confirms that the login belongs to `AIW_AWS_ACCOUNT_ID`. Roll, restore
and scale stages share a lock on one machine. The lock does not cover the deploy
workflow or another machine, so keep deployments paused until scaling finishes.
A scale stage fails at its end if a service revision changed meanwhile. Both stages set [capacity](../../capacity.json) in worker,
API, app order and verify stable counts. With service autoscaling on, they move
only its limits: `scale-batch` raises them to the batch counts and `scale-rest`
restores the resting limits. A count above the new maximum falls to it at once,
then falls slowly. A scaling activity in progress stops the stage; run it again
when the counts are stable.
Push the API image for the chosen SHA with `deploy/aws/one-shots/open-work-read.sql`
before the check. Inspect the task log for the number of registered tenants
checked and the counted rows against PostgreSQL estimates for each table.
Estimates can be stale or unknown. Check any gap before relying on the result.

## Staging cost cap

The `$225` monthly AWS Budget and Cost Anomaly Detection alerts are warnings,
not an automatic shutdown. After the first authorized apply, confirm the email
subscription before treating Budget, Cost Anomaly Detection, or CloudWatch
alarm delivery as live. The destroy target removes selected resources after
approval. It cannot cap spending. Retained snapshots can still incur charges.

For an approved teardown, first confirm that the bootstrap deployment role
has permission to create and tag the final snapshot. Use the staging account and region.

1. Check `aws_db_instance.main` in the applied staging Terraform state.
   From the staging root initialized with the same backend as the destroy
   target, run `terraform state show aws_db_instance.main`. Confirm
   `skip_final_snapshot = false` and
   `final_snapshot_identifier = "aiw-staging-postgres-final"`.
   The settings in `rds.tf` reach state only after an apply. If the read
   fails or either value differs, stop. Resolve the read failure or complete
   an approved apply and check state again before continuing.
2. Turn off deletion protection for `aiw-staging-postgres` in RDS and wait
   for the change to take effect. Keep protection enabled in Terraform.
3. Confirm in RDS that the snapshot name `aiw-staging-postgres-final` is free.
   If the name is in use, stop and preserve the existing snapshot. Restore
   deletion protection if you defer the teardown.
4. Run the command below. Before changing schedules or services, the target
   confirms that deletion protection is off and checks the two snapshot
   settings in state. After the last empty task scan, it saves one targeted
   destroy plan and checks both settings and deletion protection in the
   plan’s refreshed prior state. Review the plan and type `yes` to apply it.
   Terraform rejects a stale plan. A failed check, cancelled approval or stale
   plan leaves services stopped. Resolve the cause and repeat the checks
   before retrying. Keep other infrastructure changes paused during teardown.

```bash
CONFIRM_STAGING_DESTROY=aiw-staging \
AWS_STAGING_ACCOUNT_ID=123456789012 \
AWS_STAGING_DEPLOYMENT_ROLE_ARN=arn:aws:iam::123456789012:role/aiw-staging-terraform-deployer \
make staging-destroy
```

Base credentials need only permission to assume the deployment role. The
guarded target verifies the assumed-role account, deletes the two synthetic
EventBridge schedules so they cannot relaunch work, scales app/API/worker
services to zero, waits for draining services to become inactive, and stops
remaining standalone tasks. It requires three empty ECS task inventories over
a 45-second increasing-delay window before proceeding, which bounds scheduler
and ECS eventual-consistency risk and fails closed if work does not stay
quiescent. It then proposes a targeted Terraform destroy of the ALB, database,
cache, NAT route, NAT gateway, and EIP. The target removes the private plan
file on exit.

## Secrets boundary

Terraform creates value-less Secrets Manager containers for runtime and
first-boot inputs. Populate them through an approved secret-writing workflow,
not in `.tfvars`. The single documented staging exception is the Valkey AUTH
token: Terraform needs it to configure ElastiCache and assemble the `rediss://`
URL, so the token is present in KMS-encrypted Terraform state.

SES uses the ECS task role rather than a provider secret. Both Terraform roots
receive the exact verified SES identity ARN; the task boundary and runtime role
grant only `ses:SendEmail` on that identity.

## Promotion checklist

This root is not approved for real participants. Before promotion:

- rotate the Valkey AUTH token outside this staging-state exception;
- enable RDS Multi-AZ;
- add a Valkey replica, automatic failover, and Multi-AZ redundancy;
- add NAT/AZ redundancy and remove the synthetic-only Single-AZ assumptions;
- replace staging teardown defaults with production retention and deletion
  protection;
- complete the separate security, load, recovery, email, privacy, and
  participant-readiness gates.
