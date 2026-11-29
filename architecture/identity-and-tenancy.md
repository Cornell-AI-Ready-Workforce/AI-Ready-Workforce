# Identity and tenant isolation

Status: canonical | Last verified: 2026-11-29 (L730: Gemini 4 Neon list prices; Hydrogen prices both steps phases; earlier 2026-11-21: L708: assistant Stop signal through Valkey; L704, L705: Gemini 4 Hydrogen list prices; earlier 2026-11-12: SSO refuses a globally disabled user; SSO audit rows hold the user id, not the email; W3: typed tenant ai_policy; W3 A-I5: the tenant settings save writes only its columns under the config row lock; staff setup-token lookup before tenant scope; W8: SSO state consumed by one conditional update; SSO auto-provision refuses a disabled member and serializes on the organization row; organization-routed platform tryout; rubric writes require the owning tenant)

## Identity and authorization

### Tenant principals

[Security](../apps/api/app/core/security.py) validates JWT signature, active key ID,
issuer, audience, and principal claims. Tenant scope comes from that verified
principal, never a client-selected tenant ID. A hostname or organization header
can be checked for consistency but cannot grant access. A disagreement is denied
and audited.

Staff setup links resolve before any tenant principal exists. Inspection sets the
transaction-local `app.staff_setup_digest` setting to the SHA-256 digest of the
presented token. A select-only RLS policy on `staff_setup_tokens` exposes only
the row with that digest. The token's organization must match the host's
organization slug. Completion then installs a principal for the token's
membership and locks the membership before the token
([staff auth](../apps/api/app/services/staff_auth.py)).

Organization hosts:

- `AIW_APP_BASE_DOMAIN` is the platform hostname. When it starts with `app.`, organization hosts use `<slug>.<domain>`; `<slug>.app.<domain>` is also accepted. Generated organization links use the shorter host.
- The labels `app`, `api`, `rf`, `www`, `mail`, `ops`, and `operator` are reserved. Host parsing normalizes case and a terminal DNS dot and validates one label.
- Platform study, candidate launch, tryout, and operator routes use the platform hostname.
- On an organization host, `/` with `participantId` uses the study front door; without it, `/` redirects to `/dashboard`. `/tryout` uses open entry. The proxy supplies the host-derived slug to these entry requests. Platform study requests use `AIW_STUDY_ENTRY_*`. Platform `/tryout` resolves `AIW_OPEN_ENTRY_ORG_SLUG`, then that organization's `open_entry_run_id`.
- Before it routes an organization host, the app proxy calls `GET /v1/tenant/by-slug/{org_slug}`. The endpoint returns only 204 for an existing slug or 404 for a missing slug. It returns no tenant data and establishes no tenant principal. A lookup failure returns 503 from the proxy and never routes to the platform app.

Staff authentication supports the configured
[SSO/OIDC provider](../apps/api/app/services/sso/oidc.py). Candidate launch uses a
rate-limited exchange of an HMAC-bound participant launch token. The server
resolves participant, candidate, organization, and session identity before
issuing the candidate JWT. The exchange accepts no caller-supplied identity and
mints no bootstrap token. Candidate server actions revalidate the
existing bearer against the requested session; an expired token requires
re-entry through the launch link.

L174 (session-keyed candidate cookies):

- The contract appends `.<sessionId>` to `aiw-session`, `aiw-session-id`, `aiw-session-sig`, `aiw-session-candidate-id`, `aiw-session-organization-id`, `aiw-session-org-slug`, `aiw-session-expires-at`, and `aiw-csrf`. Unkeyed cookies do not authenticate.
- Readers select cookies by the URL's session ID or the owning route's ID; signatures bind that ID.
- A browser holds at most four keyed sessions. Each write finds other sessions through their expires-at cookies and evicts the excess, earliest expiry first, by expiring every cookie with its original path and flags. The session being written is never evicted.
- Backend `next_attempt_session_id` forwards Task 1 workspace, feedback, and reflection pages to Task 2 after launch.
- Cookies otherwise clear by expiry; each Max-Age follows the token's remaining lifetime, including CSRF. Submit and exit keep cookies for feedback until expiry.

Forwarded client IPs are trusted only for an explicitly configured number of
proxy hops. The default ignores `X-Forwarded-For`; candidate Next.js launch
routes forward only the last app-ingress entry.

Production rate limits use a shared Redis fixed-window counter and require
`AIW_REDIS_URL` at startup. Repeated requests cannot extend the counter's expiry.
Development and tests can use the in-memory limiter. Implementation:
[rate limits](../apps/api/app/core/rate_limit.py) and
[runtime guard](../apps/api/app/core/runtime_guard.py).

Live assistant turn progress uses the same Redis (L530). The key
`turn-progress:{tenant}:{session}:{turn}` takes the tenant from the
authenticated principal, and the conversation read takes the turn ID from the
RLS-scoped event stream, never from the client. The assistant Stop key
`turn-stop:{len(tenant)}:{tenant}:{session}:{turn}` uses the same store. The
Stop endpoint takes the tenant from the authenticated principal; the stream
takes it from the server-built call context. The session passes the
principal's access check, and the server derives the turn ID. Durable headings stay in
`llm_call_records` and tool steps in `candidate_workspace_tool_invocations`,
both under forced RLS, which the runtime role reads. The
[tenancy test](../apps/api/tests_tenancy_postgres/test_turn_progress_rls.py)
checks both paths across tenants.

Every resolved HS256 key, including managed and retired verification keys, must
be at least 32 UTF-8 bytes and must not equal a repository example. The active
`kid` must resolve. [Token validation](../apps/api/app/core/token_secrets.py), API
startup, worker startup, and readiness use the same invariant. Configuration
has no usable signing-key default. The local demo launcher can generate a
process-scoped key shared by its API, worker, and frontend, and binds listeners
to loopback unless explicitly overridden.
`make qa-stack` and `make demo-stack` supply a fixed local-only session-binding
key when none is provided; the launcher keeps the caller's key over local
env files. Production configuration has no session-binding-key default.

### Platform operators

A `PlatformOperatorContext` has an allowlisted identity and no tenant claim or
staff membership. Operator login uses a deployment-held email allowlist and
password, requires the configured Cornell email boundary, compares the password
in constant time, and returns a generic denial. Operator credentials and signing
material never belong in Git.

An operator login token lives at most 24 hours. The request schema and the
issuer cap `expires_in_seconds` at 86,400. Validation rejects an operator token
without integer `iat` and `exp`, or with a longer lifetime.

Longer automation uses a revocable operator API key: `aiw_opk_` plus 43
URL-safe characters (256 random bits). The create response shows the key once;
`operator_api_keys` stores its SHA-256 digest. Only a password session can
create, list, or revoke keys, and any operator can list and revoke any key.
Authentication sets the transaction-local `app.operator_api_key_digest` setting
and reads the one matching row. The key must be unrevoked, and its subject must
still be on the allowlist. One transaction under the verified operator then
stamps `last_used_at` and appends an `operator_api_key_use` row with
`api_key_id` to the operator audit chain. If key lookup or that transaction
fails, the auth middleware returns 503 before any route runs, public routes
included. The middleware authenticates once and stores the result on the request,
so each request writes one use row. An unknown key writes no row. A key yields only a
`PlatformOperatorContext`, never a tenant principal.

Routes that manage keys or return a staff credential or preview token return
403 to a key: the three key routes, staff creation, staff setup links, and the
scenario-library preview session. A key can upload employee emails and download
their participation links: each link grants only a candidate session, and
issuing links is the routine OPS work that keys automate.

`operator_api_keys` has forced RLS: separate SELECT, INSERT, and UPDATE
policies for `platform_operator` actors, a SELECT policy for the digest
setting, and no DELETE policy. The runtime role has no DELETE grant on the
table. The audit hash appends `|api_key_id` only when the column is set, so older
rows keep their hash bytes.
The migration downgrade refuses while any audit row has an `api_key_id`.
The `aiw_ops` CLI keeps one key per normalized API origin in the macOS login
Keychain and sends it before the cached login.

Tenant principals cannot call operator routes; operator principals cannot use
ordinary tenant staff routes. Cross-organization reads enumerate or resolve
organizations from the server-owned registry, then establish a temporary tenant
principal inside a bounded context. That context is restored even on failure.

Organization and activity reads reach a dedicated organization only when the
deployment tier is `dedicated` and its registered ID and slug both match
`AIW_DEDICATED_TENANT_ID` and `AIW_DEDICATED_TENANT_SLUG`. Missing settings fail
closed. That organization's participant counts, assignments, health, usage, and
activity use the same tier-neutral reads and delegated tenant scope as shared
organizations, against this deployment's database. Shared-only portal write
guards still apply. Other dedicated organizations return
`dedicated_tenant_unavailable`; routing and read failures return explicit errors.

Ops participant counts:

- The population is employee-link, study-entry, and tryout participants in every organization. Each run/attempt group counts once; an ungrouped participant uses its own ID.
- Preview and revoked participants, preview sessions, and void sessions are excluded. An excluded first attempt excludes its group.
- Entry is the `created_at` of the earliest server-authoritative `session_started` event from the `session_lifecycle` producer and `system` actor.
- Completion requires a session and `submitted_at` for every required attempt index in the run's `attempt_keys`; its time is the latest of those submissions. An empty attempt list does not complete.
- Last activity is the latest participant entry or completion time in that population.

The employer dashboard is an employee-link roster.

Organization health/activity reads exclude candidate identity. Research and
raw candidate exports use separate operator endpoints and audit records.

Spend accounting uses attributed call records and `Decimal` list-price estimates;
unpriced calls and missing attribution are reported separately from dollars:

- `GET /v1/operator/spend` accepts 7, 30 (default), or 90 New York calendar days, including today.
- Tenant queries aggregate costs, tokens, and calls in SQL by New York day, purpose, and priced model. The response includes category, model, organization, and zero-filled daily metrics.
- Unknown purposes keep their own category keys; unrecognized models use a null model key. Legacy records in the window count as calls, with missing costs counted as unpriced. Explicitly excluded simulation calls do not enter the ledger.
- Each organization read still delegates a tenant principal and writes its operator audit record.

When a served model has no LiteLLM price, pricing resolves only an explicit
catalog alias to its canonical ID. Unrecognized names stay unpriced.
Argon uses fixed Google standard paid-tier list prices: $4.00 input, $20.00 output, and $0.20 cached input per million tokens (L280). Gemini 4 Hydrogen uses Google standard list prices: $1.50 input, $7.50 output, and $0.075 cached input per million tokens (L704); since L730 it prices every steps judge and card call. Gemini 4 Neon uses fixed Google standard list prices: $3.00 input, $15.00 output, and $0.15 cached input per million tokens (L730).
Output includes thinking tokens. These rates have no date or prompt-size tiers.
The repository supplies these rates to LiteLLM after alias resolution.
A provider-reported cost takes precedence over the local estimate unless it is exactly 0, which counts as no report (L281).
Sources: [Google pricing](https://ai.google.dev/gemini-api/docs/pricing), read 15 October 2026 (Argon); [Google AI Studio pricing](https://aistudio.google.com/docs/pricing#gemini-4-hydrogen), read 19 November 2026 (Gemini 4 Hydrogen); [Google pricing](https://ai.google.dev/gemini-api/docs/pricing), read 28 November 2026 (Gemini 4 Neon).
Completed provider responses are recorded before parsing, including responses
whose parser raises.

Repair scripts for historical text-call estimates:

- `deploy/aws/one-shots/usage-backfill-list-price.sql` matches `priced_model_id` and discounts cache reads from retained response usage. Audio and transcription rows are excluded; purged or unparseable bodies stay unpriced. It runs as the table owner with no active pilot sessions. It lifts FORCE RLS under an ACCESS EXCLUSIVE lock and restores it in the same transaction.
- `usage-backfill-zero-reported.sql` re-prices provider-reported $0 text calls on the three Flash aliases since 6 October 2026 at list price and marks the other provider-reported $0 rows from that period unpriced. It runs after the L281 build is live.

Implementation: [principal context](../apps/api/app/core/principal_context.py),
[operator reads](../apps/api/app/services/platform_operator_reads.py), and
[operator exports](../apps/api/app/services/platform_operator_research_exports.py).

### Invitations and identity linking

Organization invite tokens are stored as digests. Create/regenerate reveals the
plaintext once; list, revoke, and workspace reads omit it. Durable email bodies
store a nonsecret sentinel, and the worker reconstructs the delivery-bound token
in memory with a domain-separated HMAC and verifies its digest.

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
The callback consumes its SSO login state with one conditional update before the
code exchange. Of two callbacks with one state, one passes and the other gets
`SSO state has already been used`.

Implementation: [invite tokens](../apps/api/app/services/org_invite_tokens.py) and
[SSO service](../apps/api/app/services/sso/oidc.py).

## Database and tenant isolation

PostgreSQL is the development, test, and deployment database. There is no
implicit SQLite development database: `AIW_DATABASE_URL` is required.
Workspace and post-submit polling use PostgreSQL system columns and do not support SQLite isolated development databases.
[Configuration](../apps/api/app/core/config.py) owns pool, statement, lock,
idle-transaction, and recycling limits.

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

### Routing and bootstrap

| Isolation tier | Data placement |
| --- | --- |
| `shared` | Platform PostgreSQL with RLS. |
| `isolated_data` | Registered per-tenant PostgreSQL on shared application infrastructure. |
| `dedicated` | A separate deployment whose platform database belongs to that customer. |

Organization bootstrap creates the organization and explicit tenant
configuration atomically. Reads never provision or repair missing configuration
or infer an active/shared default. Dedicated bootstrap writes its final tier in
the initial transaction.

Tenant database routing uses the authenticated context, the registered database,
and the same transaction-local RLS setting. Isolated engines use a bounded LRU
cache; eviction and credential rotation dispose old pools. Tenant-scoped object
and cache keys reject path separators rather than accepting arbitrary prefixes.

Tier migration with `migrate_tenant_to_isolated.py`:

- Before the run, the operator stops candidate traffic and worker jobs for the tenant and drains in-flight work. Traffic and jobs stay stopped from before the copy until the tool reports success, because GET polls can write.
- After the tier flip, the tool logs and waits for the 30-second tier-cache TTL plus five seconds. Idempotent re-runs also wait, so an interruption after the flip cannot bypass the drain. There is no cross-process invalidation.
- The operator resumes traffic and jobs only after success, when cached shared routes have expired.
- The admin tenant-config endpoint rejects isolation-tier changes with 409 and names the migration tool; an unchanged tier value is accepted.
  The settings save locks the `tenant_configs` row, compares the tier under that lock, and writes only the columns it sends plus its version fields.
  A save during the migration therefore cannot restore the old tier. The public-profile mirror commits with the save, and its first-read backfill takes a shared lock on the same row and keeps an existing profile; the audit entry is a separate write after it.
- `TenantAIPolicy` is the contract for `tenant_configs.ai_policy`: a closed object that holds only the keys the provider resolver reads.
  The keys are `model_provider`, `model_id`, `reasoning_effort` and `thinking_budget_tokens`; each is optional, typed and bounded.
  The settings save refuses an unknown or mistyped key with 422 `validation_error` before it takes the row lock.
  `model_id` must not be empty after `strip()`, because the provider trims it and picks its default when it is blank.
  Every read through `TenantConfig` (the repository read, the settings save and the profile backfill) refuses a stored `ai_policy` that is not an object with `tenant_ai_policy_invalid:<tenant_id>:not_an_object`.
  Readers that load the row without building `TenantConfig` do not read `ai_policy`: SSO (`services/sso/oidc.py`), portal access (`core/portal_access.py`), tier routing (`db/tenant_config.py`), scenario adoption and follow-latest, and the organization directory.
  The resolver parses the stored object through `TenantAIPolicy`. A value that fails raises `tenant_ai_policy_invalid:<tenant_id>:keys=<declared keys>;unknown_keys=<n>` and does not fall back.
  The error never holds a stored value or an unknown key name, which are stored text; job rows keep only the code.

Sources: [tenant configuration](../apps/api/app/services/tenant_config.py),
[database layer](../apps/api/app/db),
[tenant storage](../apps/api/app/core/tenant_storage.py), and
[tenancy classifications](../apps/api/app/models/tenancy_classification.py).

### Audit and migrations

Tenant audit records form per-tenant hash chains. A tenant advisory lock,
unique `(tenant_id, prev_hash)`, and monotonic timestamps serialize append.
Operator actions use a separate global chain. Runtime privileges allow append,
not update/delete; unauthenticated denial records use fixed subjects and
server-owned correlation data.

The migration history starts from a replacement baseline; there is no upgrade
bridge from the pre-baseline chain. Migration-owner tasks provision the runtime role
and run the current [Alembic migrations](../apps/api/alembic). Deployment must use
[the migration-head check](../apps/api/scripts/check_migration_head.py); runtime
processes do not silently migrate or repair a database.
