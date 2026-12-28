# Dedicated deployment recipe (Phase 3)

A dedicated deploy serves exactly one AI-Ready Workforce tenant. The codebase is
the same as the shared platform — only the infra differs:

- Separate `apps/api` + `apps/app` + Postgres in the customer's region/VPC.
- `AIW_DEPLOY_TIER=dedicated`.
- `AIW_RUNTIME_ENV=production`.
- `AIW_DEV_PORTAL_ENABLED=false` and `AIW_BOOTSTRAP_AUTH_ENABLED=false`.
- One `OrganizationModel` row + one `TenantConfigModel` row, seeded by
  `bootstrap_dedicated_tenant.py` on first boot.
- All the same tenancy primitives still apply: every TENANT_OWNED row
  carries `tenant_id`, RLS is forced on Postgres, the audit chain is
  per-tenant, the analytics outbox is de-identified.

## Why dedicated?

Pick this tier only when a customer's contract requires it:

- **Data residency.** Postgres + object storage must live in a specific
  region (EU, sovereign cloud, on-prem).
- **Network isolation.** Customer requires no shared infra paths between
  tenants — everything in their VPC.
- **Regulatory.** HIPAA, FedRAMP, BAA-style controls that are easier to
  meet with a single-tenant boundary than with shared-tier RLS.

For everything else, the shared tier (with `isolation_tier='isolated_data'`
for tenants that want their own DB) is the right answer. Dedicated is
the most expensive tier to operate.

## First-boot procedure

```bash
cd deploy/dedicated
cp .env.example .env
# Fill in customer values: image tags, Postgres credentials, tenant id,
# JWT signing keys, LiteLLM endpoint, customer domain, and Resend secrets.
# For AWS, set AIW_OBJECT_STORAGE_BACKEND=s3, choose the S3 bucket, and grant
# the task role s3:PutObject plus kms:Encrypt for tenant KMS keys.
$EDITOR .env

# Build local image tags from the repo root context. For AWS, use ECR tags
# for AIW_API_IMAGE and AIW_APP_IMAGE, then push those same tags before
# running the stack or creating ECS task definitions.
docker compose build api app

# Bring up Postgres only first (so the migration step has a target).
docker compose up -d postgres

# Apply schema (Alembic head).
docker compose run --rm migrations

# Seed the single organization + tenant config.
docker compose run --rm bootstrap

# Bring up the rest of the stack.
docker compose up -d api app worker
```

## Verification

```bash
# 1. Tier status reports the right values.
curl -s http://localhost:${API_PORT:-8000}/v1/meta/tier-status | jq
# Expect:
#   {
#     "deploy_tier": "dedicated",
#     "dedicated_tenant_id": "acme_corp",
#     "dedicated_tenant_slug": "acme",
#     "dedicated_tenant_display_name": "Acme Corp",
#     "isolated_tenant_count": 0
#   }

# 2. Health check passes.
curl -s http://localhost:${API_PORT:-8000}/health
# Expect: {"status":"ok"}

# 3. Public profile resolves.
curl -s http://localhost:${API_PORT:-8000}/v1/tenant/public-profile \
  -H "Host: assessment.acme.com"

# 4. Audit chain verifier walks the seeded chain cleanly.
docker compose run --rm api python \
  apps/api/scripts/verify_tenant_audit_chain.py \
  --tenant-id "$AIW_DEDICATED_TENANT_ID"

# 5. Tenancy gates pass.
docker compose run --rm api python apps/api/scripts/check_tenant_coverage.py
docker compose run --rm api python apps/api/scripts/check_no_cross_tenant_fks.py
docker compose run --rm api python apps/api/scripts/check_analytics_no_pii.py
```

Before enabling invite email, configure the selected provider in the
[API settings](../../apps/api/.env.example) and verify its sender-domain DNS
and webhook delivery for this deployment. The Compose contract exposes the webhook signing secret
only to the API and the send credentials only to the API and worker; an
operator must still verify the provider and DNS prerequisites.

## Migration to dedicated FROM shared

A customer that already exists on the shared platform and is moving to
a dedicated deploy:

1. Stop traffic to that tenant on the shared platform (revoke staff
   tokens, mark `tenant_config.status='archived'`).
2. Use `migrate_tenant_to_isolated.py` to copy the tenant's
   TENANT_OWNED rows into a dump file (or to a temporary Postgres in
   the customer's region).
3. Stand up the dedicated stack with the dumped data restored as the
   initial Postgres state instead of an empty schema.
4. Run `bootstrap_dedicated_tenant.py` to flip
   `isolation_tier='dedicated'` on the migrated tenant config.
5. Verify (steps 1–5 above).
6. Cut DNS / SSO redirect_uri to the new stack.
7. After a soak period (commonly 30 days), delete the tenant's rows
   from the shared platform under a separately reviewed retention and deletion
   plan. Changing the isolation tier does not purge the shared copy.

## What's NOT different about dedicated vs. shared

The codebase is identical:

- The router still consults `tenant_config.isolation_tier`, but for a
  dedicated deploy, every query goes to the platform-wide Postgres
  (which IS the tenant's DB).
- RLS is still on, with the same FORCE policies. Dedicated doesn't
  mean "skip RLS" — it means "the entire DB serves one tenant, so
  RLS is a defense-in-depth no-op."
- The dev portal is forced off (`AIW_DEV_PORTAL_ENABLED=false`).
- Bootstrap-token auth is forced off (`AIW_BOOTSTRAP_AUTH_ENABLED=false`);
  use staff sign-in for operator access after first boot.
- Single sign-on is off unless `AIW_SSO_ENABLED=true` is set for the API.
- The analytics outbox emits to the same tables; cross-tenant
  aggregates simply have one cohort.

## Operational notes

- **Store JWT signing keys in managed secrets** and set
  `AIW_MANAGED_SECRETS_ENABLED=true`, `AIW_MANAGED_SECRETS_REQUIRED=true`,
  and `AIW_JWT_SIGNING_KEYS_SECRET_ID`.
- **Set one shared 64-hex `AIW_ASSESSMENT_TOKEN_SECRET`** on the API and worker.
  Invite-token derivation rejects the repo-checked JWT signing-key default and
  fails closed if the secret changes while a delivery is queued.
- **Build and publish immutable image tags** for the API and app before
  each deploy. The local Compose recipe can build both images; an AWS MVP
  should push those same tags to ECR and reference them from ECS/Fargate,
  App Runner, or the chosen container runtime. The repo-owned ECS/Fargate
  templates live in `deploy/aws/` and preserve this same first-boot sequence:
  migrations, bootstrap, API, worker, then app.
- **Keep bootstrap-token auth disabled** in the running config. It is a
  local/demo bootstrap path, not a production identity path.
- **Backup discipline** is the customer's responsibility — `pg_dump`
  the Postgres volume on whatever cadence the contract requires.
- **Audit log retention** lives in `tenant_config.review_policy` and
  the `admin_policies` table; honor what the customer signed.
