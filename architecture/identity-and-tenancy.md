# Identity and tenant isolation

Status: canonical | Last verified: 2026-12-28

## Identity and authorization

### Tenant principals

Organization hosts:

- The labels `app`, `api`, `rf`, `www`, `mail`, `ops`, and `operator` are reserved. Host parsing normalizes case and a terminal DNS dot and validates one label.

L174 (session-keyed candidate cookies):

- The contract appends `.<sessionId>` to `aiw-session`, `aiw-session-id`, `aiw-session-sig`, `aiw-session-candidate-id`, `aiw-session-organization-id`, `aiw-session-org-slug`, `aiw-session-expires-at`, and `aiw-csrf`. Unkeyed cookies do not authenticate.
- Readers select cookies by the URL's session ID or the owning route's ID; signatures bind that ID.

Production rate limits use a shared Redis fixed-window counter and require
`AIW_REDIS_URL` at startup. Repeated requests cannot extend the counter's expiry.
Redis connect and read timeouts are 250 ms each. If Redis fails, the API refuses
the request with HTTP 503 and error code `rate_limiter_unavailable`.
Development and tests can use the in-memory limiter. Implementation:
[rate limits](../apps/api/app/core/rate_limit.py) and
[runtime guard](../apps/api/app/core/runtime_guard.py).

### Platform operators

Ops participant counts:

- Last activity is the latest participant entry or completion time in that population.

Repair scripts for historical text-call estimates:

- `deploy/aws/one-shots/usage-backfill-list-price.sql` matches `priced_model_id` and discounts cache reads from retained response usage. Audio and transcription rows are excluded; purged or unparseable bodies stay unpriced. It runs as the table owner with no active pilot sessions. It lifts FORCE RLS under an ACCESS EXCLUSIVE lock and restores it in the same transaction.

### Invitations and identity linking

Invite acceptance is rate-limited and binds to the invite's normalized email.
It locks the invite, resolves or creates the user, and commits membership and
acceptance together. SSO aliases map a unique issuer/subject identity to the
canonical user. An existing alias wins. Without one, automatic linking is
limited to an active invite-created email owner with active membership in the
current tenant and an absent or exactly boolean-true `email_verified` claim.
Membership verification, alias creation, and audit commit together. Linking does
not create or activate membership, and conflicting identities fail closed.
With `auto_provision` on, an SSO login uses the user's active membership in the
tenant. It creates a membership only when the user has none in the tenant, and
refuses a user whose memberships there are all disabled. Every SSO login refuses
a user who is disabled globally with the same error, before any membership,
audit row or token; a first account link keeps its own error. A refusal after a
link that committed while the user was active leaves the link and its audit row.
Provisioning holds the user row lock to the commit of the user and membership
writes, so a global disable waits; its audit row commits after them and can name
a user disabled a moment later. A lock on the organization
row serializes the lookup and the insert, so concurrent first logins create one
membership.
The `sso_auto_provision` and `sso_account_link` audit rows hold no `email` key;
they identify the user by user id. When an IdP uses the email as `sub`, the user
id and `provider_identity` contain the address. Older rows keep `email`.
After it consumes the login state, the OIDC callback resolves `client_secret_ref`
through AWS Secrets Manager. A failed read ends that login; the user starts again. The name must be `aiw/sso/<tenant_id>/<name>`.
The tenant ID must match the login tenant exactly. The name is one nonempty
segment. ARNs, other prefixes and `..` are forbidden. Enable managed secrets.
Only an absent reference permits a literal `client_secret`.

`AIW_SSO_ENABLED` controls single sign-on for the deployment and is off by default.
While it is off, the start and callback routes answer 403 before they read the
tenant's configuration. Password sign-in does not read the setting. In AWS, only
the API's own task role `aiw-staging-api-task` can read `aiw/sso/*`, and only while
the Terraform variable `sso_enabled` is true in both roots. The workers use another role.
A release moves the API to its own role when the setting is on. A release with the
setting off keeps the role that the live API has.

The callback consumes its SSO login state with one conditional update before the
code exchange. Of two callbacks with one state, one passes and the other gets
`SSO state has already been used`.

## Database and tenant isolation

### Roles and row-level security

The runtime role has no superuser, `BYPASSRLS`, DDL, or ownership of tenant-owned
tables. Owner credentials are reserved for migration/provisioning tasks.
Long-running API and worker processes reject privileged runtime credentials
through the [startup probe](../apps/api/app/core/startup_probe.py).

At transaction start, [database sessions](../apps/api/app/db/session.py) set
`app.current_tenant_id` using transaction-local `set_config(..., true)` from the
verified principal context. A platform operator alone cannot seed that setting.
Every tenant-owned table uses forced row-level security (RLS); a missing tenant
setting fails closed. Composite keys preserve tenant identity across references.

Two unauthenticated lookup paths have narrow database policies:

- Launch exchange can select only the exact HMAC-matched participant through
  `app.assessment_launch_token_hash`.
- Verified Resend webhook correlation can select only the matching delivery
  through `app.resend_provider_message_id`.

Each resolves and establishes the tenant principal before ordinary writes.
Rubrics are tenant-owned rows (`owner_tenant_id`): saving one requires an owner,
tenant migration and export copy them with the tenant, and the isolated-tier
cleanup plan includes them. A rubric with `owner_tenant_id` NULL is global: every
tenant session reads it, and no tenant session inserts, updates, or deletes it.
The `rubrics` INSERT, UPDATE, and DELETE policies require `owner_tenant_id` to
equal `app.current_tenant_id`. Family activation (400 `activation_rubric_global`)
and scenario push (409 `scenario_rubric_global`) refuse a family whose rubric is
global, before any write. Rubric ID, version, owner, and content are frozen
into the session instrument.

Migration-owner tasks provision the runtime role and run the current [Alembic migrations](../apps/api/alembic). Deployment must use
[the migration-head check](../apps/api/scripts/check_migration_head.py); runtime
processes do not silently migrate or repair a database. [The live policy test](../apps/api/tests_tenancy_postgres/test_live_rls_state_at_head.py) pins each table's policies at the migration head.

### Routing and bootstrap

| Isolation tier | Data placement |
| --- | --- |
| `shared` | Platform PostgreSQL with RLS. |
| `isolated_data` | Registered per-tenant PostgreSQL on shared application infrastructure. |
| `dedicated` | A separate deployment whose platform database belongs to that customer. |

Tier migration with `migrate_tenant_to_isolated.py`:

- Before the run, the operator stops candidate traffic and worker jobs for the tenant and drains in-flight work. Traffic and jobs stay stopped from before the copy until the tool reports success, because GET polls can write.
- The operator resumes traffic and jobs only after success, when cached shared routes have expired.
