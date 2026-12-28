# AWS infrastructure and templates

## Infrastructure roots

### `terraform/bootstrap`

The bootstrap root creates:

- a private, versioned S3 state bucket encrypted with its own KMS key;
- native S3 state locking (`use_lockfile = true`), without DynamoDB; and
- an account-bound deployment role with a caller-account allowlist; and
- a separately human-assumable workload-operator role restricted to the two
  image repositories, named staging ECS resources, secret containers, logs,
  alarms, schedule DLQs, and schedules required by the live gates; and
- a GitHub OIDC release role bound to this repository's `main` workflow and
  restricted to publishing the two images and rolling the three long-running
  services.

It does not reuse or reference the organization AWS Config bucket. Real backend
and account values belong only in ignored local files copied from
`backend.hcl.example` and `terraform.tfvars.example`.

### `terraform/staging`

The staging root is one opinionated foundation. It creates:

- a two-AZ VPC with two public ALB subnets, two private ECS subnets, and two
  isolated data subnets;
- one internet gateway, one explicitly tagged EIP, and one zonal NAT gateway;
- an S3 gateway endpoint and ECR, CloudWatch Logs, Secrets Manager, and STS
  interface endpoints on the private subnet in the NAT gateway's zone;
- chained security groups with no public ECS, PostgreSQL, or Valkey ingress
  and HTTPS-only task egress;
- an ECS cluster and 1,096-day CloudWatch log groups that use a dedicated KMS
  key;
- immutable, encrypted `aiw-api` and `aiw-app` ECR repositories;
- an encrypted S3 operational bucket that expires noncurrent versions after
  90 days;
- PostgreSQL 18.4 on `db.t4g.medium`, 20 GB gp3 autoscaling to 100 GB,
  Single-AZ, automatic minor upgrades, seven-day backups, deletion protection
  and a required final snapshot (`aiw-staging-postgres-final`);
- one `cache.t4g.small` Valkey 9.1 node with TLS, at-rest encryption, and
  authentication;
- the ALB with access logs in a dedicated SSE-S3 bucket (30-day expiry), app
  and API target groups, HTTPS listener, HTTP redirect, exact app/API aliases,
  and wildcard tenant aliases under the app hostname and its parent when the
  app hostname starts with `app.`;
- Secrets Manager containers, ECS execution/task roles, and the restricted
  first-boot role; and
- SNS, a 225 USD monthly AWS Budget with 70/90/100 percent actual and 100
  percent forecasted alerts, Cost Anomaly Detection, RDS, ALB, ECS, and Valkey
  CloudWatch alarms, and monitoring outputs.

Each ECS service alerts the staging SNS topic when its hourly minimum
`DesiredTaskCount` exceeds the resting count in [capacity.json](capacity.json)
for 12 consecutive hours. Rest is one API task, two workers and one app task.
The alarm fills missing hours with zero to break the streak. A long batch can trigger the alert.
Check for active work before scaling down. The alarm sends a recovery notice
and never changes capacity.

### Service autoscaling

`service_autoscaling_enabled` (default `false`) gives the desired count of the
three ECS services to Application Auto Scaling. Enable it after first boot has
created the services. The minimum is the resting count and the maximum is `max`
in [capacity.json](capacity.json).

| Service | Minimum | Maximum | Adds a copy | Removes a copy |
|---|---|---|---|---|
| API | 1 | 6 | average CPU above 50% | CPU below the target, at most once in 10 minutes |
| app | 1 | 4 | average CPU above 60% | CPU below the target, at most once in 10 minutes |
| worker | 2 | 4 | oldest waiting job at 60 seconds: one; at 180 seconds: two | no job waited 10 seconds for 15 minutes |

The worker signal is the existing `OldestPendingAge` metric. Missing data does
not change the count; the `job-queue-pending-age` alarm pages for it.

Each owner changes one thing:

- Autoscaling sets the desired count within the limits.
- The release scale stages move the limits and never write the count of an
  autoscaled service. Terraform sets the limits only when it creates the target
  and ignores them after that.
- A deploy changes only the task definition. ECS pauses scale-in during a
  deploy and lets scale-out continue.

Run `scale-api-2` and `scale-app-2` before a study or a demo, and
`scale-api-1` and `scale-app-1` after it. The numbers set the minimum. A new
copy takes minutes to start, so one resting copy cannot absorb a sudden start.
Copies added under load stay until autoscaling removes them. A number below the
resting count, such as `scale-worker-1` for a one-shot, holds the service at
exactly that number until you run the stage with the resting count.
A minimum that stays raised for 12 hours triggers the alert above.

At the maximum counts the services can hold 154 database connections, and 308
while a deploy runs old and new tasks together. The alarm is at 360 of 450.
`terraform test` in the staging root checks this budget and the limits without
AWS access.

The target groups drain a stopping copy for 65 seconds, because a chat request
waits up to 60 seconds for its reply.

The Valkey authentication token is accepted in KMS-encrypted Terraform state as
an explicit synthetic-staging exception. Rotate it before promotion.

Private ALB mode resolves the operator's current public IP as a `/32` by
default. To make synthetic staging reachable from any network, leave
`alb_ingress_cidrs` null and set `public_alb_ingress_enabled = true`. This
deliberately exposes only the ALB over IPv4; protected routes still require
application credentials, while ECS, PostgreSQL, and Valkey remain private.

The checked-in backend and variable files are examples. Keep real backend
configuration, plans, state, credentials, tokens, and secrets untracked.

Gate A validation for each root is deliberately backend-free:

```bash
terraform -chdir=deploy/aws/terraform/bootstrap init -backend=false
terraform -chdir=deploy/aws/terraform/bootstrap validate
terraform -chdir=deploy/aws/terraform/staging init -backend=false
terraform -chdir=deploy/aws/terraform/staging validate
terraform fmt -check -recursive deploy/aws/terraform
```

Use the repository-pinned Terraform through Mise when it is not already on
`PATH`.

## AWS access for coding agents

Agents and the release scripts call AWS through authmux context `aiw`. The context
uses the administrator's AWS browser login and the account set by
`AIW_AWS_ACCOUNT_ID` in `deploy/aws/.env`. Renew an expired session with
`authmux aws` in a separate terminal. Context `aiw-admin` names the same login.
Use `authmux exec --context aiw-admin -- terraform ...` for Terraform and IAM work.
The fast lane routes every `schema-one-shot-*` AWS call through `--context aiw-admin`.

## Workload template inventory

- `ecs/task-definitions/migrations.json` runs Alembic with the owner database
  credential as a private one-shot Fargate task.
- `ecs/task-definitions/runtime-role-provision.json` uses the restricted
  first-boot role to provision the application runtime role.
- `ecs/task-definitions/runtime-role-check.json` verifies the runtime role with
  runtime credentials only.
- `ecs/task-definitions/migration-head-check.json` verifies the deployed schema
  head with runtime credentials only.
- `ecs/task-definitions/bootstrap.json` optionally seeds the synthetic tenant
  after all mandatory one-shot checks pass.
- `ecs/task-definitions/synthetic-staff-bootstrap.json` is a separately
  selected, single-issuance synthetic-staging admin bootstrap. It stores only
  a token hash in the identity database and hands the bearer to the operator
  through one dedicated Secrets Manager container.
- `ecs/task-definitions/api.json` starts FastAPI with production validation,
  managed secrets, bootstrap-token auth disabled, and `/v1/meta/ready`
  readiness.
- `ecs/task-definitions/worker.json` starts the async worker from the API image
  with the same production runtime guardrails.
- `ecs/task-definitions/app.json` starts the Next.js standalone server with the
  dedicated `/health` route and a session-binding secret from Secrets Manager.
- `ecs/task-definitions/audit-verify.json` runs the audit-chain verifier as a
  one-shot task.
- `ecs/task-definitions/analytics-delivery.json` retains the real shipper
  command but is configured as an inert tripwire for this staging profile.
- `ecs/service-definitions/*.json` creates private-subnet Fargate services with
  ECS-managed tags, ECS Exec disabled, deployment circuit-breaker rollback,
  and explicit `project=aiw` / `environment=staging` authorization tags.
- `eventbridge-scheduler/*.json`, `sqs/*.json`, `cloudwatch/*.json`, and the
  Scheduler IAM JSON retain the runtime-rendered contracts. Staging Terraform
  owns the corresponding durable role, KMS key, queues, and alarms. Both
  coupled schedules remain absent for this profile; Gate F runs the audit
  verifier manually and never invokes the inert analytics task.
- When scheduled operations are enabled, the nightly audit task logs a
  heartbeat only after the verifier exits zero on the scheduled UTC date.
  The staging alerts topic receives an alarm after 26 hours without a
  heartbeat. Manual checks do not clear that alarm. The separate
  schedule-DLQ alarm still reports launch requests that exhaust retries.
- `production-readiness.json` records the rendered foundation outputs and
  external endpoint checks required by the workload templates.

**Enable the nightly audit alarm**

1. Register a new `aiw-dedicated-audit-verify` revision from
   `deploy/aws/ecs/task-definitions/audit-verify.json`. A revision registered
   before this change never prints the success marker, so the alarm never clears.
2. Set `audit_task_definition_arn` to the exact ARN of that revision.
3. Set `analytics_delivery_task_definition_arn` to its exact revision ARN.
   Set `scheduled_operations_enabled = true` and apply staging Terraform.
   The new alarm sends one ALARM notification on its first evaluation.
   It stays in ALARM until the first scheduled run at 07:00 UTC succeeds.
   Expect to wait up to about one day for that run.
4. After the first scheduled run, confirm the operations log group contains
   `AIW_AUDIT_CHAIN_NIGHTLY_OK` and the alarm moves to OK. This run is the
   proof. AWS does not confirm whether the Scheduler ECS RunTask target
   applies `Input` as container overrides or replaces
   `<aws.scheduler.scheduled-time>` for that target.
   [Scheduler target API](https://docs.aws.amazon.com/scheduler/latest/APIReference/API_Target.html)
   [Scheduler context attributes](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-schedule-context-attributes.html)

The API task uses 1024 CPU units and 2048 MiB of memory: it runs a single
uvicorn process, so one full vCPU per task is the ceiling that process can use
(the 2026-09-07 pilot pegged 512-unit tasks at 100% with ten concurrent users).
The app task uses 512 CPU units and 1024 MiB; the worker uses 512 CPU units
and 2048 MiB. API and app rest at one task each; [service
autoscaling](#service-autoscaling) and the release scale stages change the task
count. The api, worker, and app containers set
`stopTimeout` (120, 120, and 60 seconds) so in-flight requests and jobs drain
before ECS sends SIGKILL. All task definitions retain
read-only root filesystems, dropped Linux capabilities, task-scoped writable
`/tmp`, non-root users, disabled ECS Exec, and the explicit authorization tags
required by the workload operator's task-registration policy.

Migrations and runtime-role provisioning take a password-free
`AIW_DATABASE_OWNER_URL`; ECS injects `AIW_DATABASE_OWNER_PASSWORD` at task
start from the `password` key of the RDS-managed master secret, so rotation
needs no sync. API and worker tasks carry neither name.

## Image publish contract

Image publication is outside Gate A. For a later authorized deployment, never
deploy `latest`: use a git SHA or release tag and keep ECR tag immutability
enabled.

```bash
export AIW_AWS_REGION=us-east-1
export AIW_AWS_ACCOUNT_ID=123456789012
export AIW_GIT_SHA="$(git rev-parse --short=12 HEAD)"
export AIW_BUILD_ID="$AIW_GIT_SHA"
export AIW_API_IMAGE="$AIW_AWS_ACCOUNT_ID.dkr.ecr.$AIW_AWS_REGION.amazonaws.com/aiw-api:$AIW_GIT_SHA"
export AIW_APP_IMAGE="$AIW_AWS_ACCOUNT_ID.dkr.ecr.$AIW_AWS_REGION.amazonaws.com/aiw-app:$AIW_GIT_SHA"
```

The staging Terraform root creates both repositories. Verify its outputs and
repository immutability before pushing images.

## Single sign-on

Single sign-on is off by default. A normal release does not need the API task role.
To turn it on:

1. Set `sso_enabled = true` in both Terraform roots. Apply `terraform/bootstrap`, then `terraform/staging`.
   The bootstrap root permits the new role and the release roles that pass it.
2. Store each tenant's client secret as `aiw/sso/<tenant_id>/<name>`.
3. Set `AIW_SSO_ENABLED=true` in the staging environment variables and in `deploy/aws/.env`.
4. Release the API. The release moves the API to the role `aiw-staging-api-task`.

To turn it off, release the API with `AIW_SSO_ENABLED=false` first. Then set `sso_enabled = false` and apply staging, then bootstrap.
The release plan rolls the API and worker when this setting differs from the live API.
The API keeps its own role. Do not remove that role while the live API uses it.
After you change the setting, run `render` and `plan` again before a manual stage.
A restore brings back the setting and the role of the earlier API revision.
If you released the same commit again only to change the setting, do not use `restore`. Change the setting back and release again.
