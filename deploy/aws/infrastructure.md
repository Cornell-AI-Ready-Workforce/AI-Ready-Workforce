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
  Single-AZ, automatic minor upgrades, with seven-day backups;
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

## Certificate access for coding agents

`aiw-agent-operator` uses IAM Roles Anywhere in the account set by `AIW_AWS_ACCOUNT_ID` in `deploy/aws/.env`.
Its trust policy requires the installation's CA and an exact subject CN from
`agent_device_names`. For example, the device name `enrollment-mac` uses CN `aiw-agent-enrollment-mac`.
Sessions last one hour. The role can publish and inspect the two ECR repositories,
register the API, app, worker, and synthetic staff bootstrap families, run staff
reissue tasks, and update the three staging services. It can read staging logs,
alarms, metrics, Inspector findings, and the synthetic staff token handoff.
It cannot manage IAM, write Terraform state or Secrets Manager values, delete
RDS, or administer KMS. `iam:PassRole` covers five runtime, app, and synthetic staff
roles; it excludes both first-boot roles. The agent cannot register or run migrations.
ECS task roles retain their own permissions; the staff reissue task writes its
token through its existing task role.
Accepted A2 exception: `ecs:RegisterTaskDefinition` uses `Resource = "*"`; required tags and family-scoped tag-on-create authorization restrict registration.

Keep the repository binding on authmux context `aiw`. Set its AWS `profile` to
`aiw-agent` and `expected_account` to the value of `AIW_AWS_ACCOUNT_ID` in the owner's authmux config.
Add context `aiw-admin` with AWS profile `cu-aiw` and the same expected account.
Use `authmux exec --context aiw-admin -- terraform ...` for Terraform and IAM
work. Renew that browser session with `authmux aws --context aiw-admin` in a
separate terminal. Certificate access needs no browser login.
The fast lane routes every `schema-one-shot-*` AWS call through `--context aiw-admin`.

Enroll on the macOS enrollment machine:

1. Install `brew install rolesanywhere-credential-helper`.
2. Run `deploy/aws/roles-anywhere/setup_device.sh ca` once. Back up
   `~/.config/aiw-rolesanywhere/ca.key` securely; AES-256 encryption protects it and
   its mode is `0600`. OpenSSL prompts for the encryption passphrase, then prompts
   again to sign the CA certificate. Keep the key on the enrollment machine.
   For an existing CA, place or link its encrypted key and certificate at
   `~/.config/aiw-rolesanywhere/ca.key` and `~/.config/aiw-rolesanywhere/ca.pem`.
   Set `agent_ca_certificate_path` in private bootstrap settings to the public
   certificate path on the administrator's machine. Keep the certificate outside the checkout.
3. Have the administrator apply bootstrap through `aiw-admin` after reviewing
   the public CA. This creates the trust anchor, profile, role, and ARN outputs.
4. Run `deploy/aws/roles-anywhere/setup_device.sh device <name>` for each name in `agent_device_names`.
   Names contain 1–32 lowercase letters, digits, or hyphens. OpenSSL prompts for
   the CA passphrase when signing. Let `security` prompt for the dedicated Keychain password.
   The script imports a non-exportable identity into `aiw-rolesanywhere.keychain-db`,
   grants access to the helper's resolved binary, and removes the plaintext device key and PKCS#12 file.
   The dedicated Keychain has no auto-lock timeout so unattended credential requests do not trigger password prompts.
   Keep this Keychain unlocked for agent access; unlock it after login or reboot
   with `security unlock-keychain ~/Library/Keychains/aiw-rolesanywhere.keychain-db`.
5. Run `deploy/aws/roles-anywhere/setup_device.sh profile` where the applied
   bootstrap state is available. Add its printed block to `~/.aws/config` yourself.
   The script never edits AWS or authmux configuration.

The CA lasts five years; device certificates last one year. Renew before expiry
with a new device name, then print and replace the profile's serial selector.
Enrolling or revoking a device requires changing `agent_device_names` and applying
bootstrap through `aiw-admin`. Remove a revoked name to stop new sessions for its CN.
After a Homebrew helper upgrade, enroll a new device name to re-grant access with
the new resolved binary. Replace the Terraform name and printed profile, then
remove the old Keychain identity.
Enrollment refuses a CA with less than one year remaining. Enroll and import on
each agent Mac; CA-key distribution requires a separate secure enrollment process.
`AIW_RA_SKIP_KEYCHAIN=1` is for temporary tests only and leaves no usable identity.
`AIW_RA_TEST_CA_PASSPHRASE_FILE` is test-only; it supplies a temporary file to OpenSSL
instead of prompting. Production enrollment uses interactive passphrase prompts.
The AWS CLI invokes `credential_process` for each command; `aws_signing_helper
serve` is an alternative for a persistent local credential endpoint.

For revocation, an administrator disables the trust anchor or deletes the role.
This stops new sessions; existing sessions can last up to one hour. Reissue the
CA, replace the public certificate through Terraform, and enroll every device
again before enabling access. Preserve the old CA backup until rotation is
complete. Do not reuse a compromised CA or device key.

The [AWS trust model](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/trust-model.html)
defines certificate conditions. The
[credential helper guide](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html)
defines Keychain import and certificate selectors.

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
- `production-readiness.json` records the rendered foundation outputs and
  external endpoint checks required by the workload templates.

The API task uses 1024 CPU units and 2048 MiB of memory: it runs a single
uvicorn process, so one full vCPU per task is the ceiling that process can use
(the 2026-09-07 pilot pegged 512-unit tasks at 100% with ten concurrent users).
The app task uses 512 CPU units and 1024 MiB; the worker uses 512 CPU units
and 2048 MiB. API and app run one task each in synthetic staging; scale the
API by task count for a batch. The api, worker, and app containers set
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

