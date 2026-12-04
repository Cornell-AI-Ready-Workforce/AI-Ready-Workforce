# Identity and tenant isolation

Status: canonical | Last verified: 2026-12-03

## Identity and authorization

### Tenant principals

Organization hosts:

- The labels `app`, `api`, `rf`, `www`, `mail`, `ops`, and `operator` are reserved. Host parsing normalizes case and a terminal DNS dot and validates one label.

L174 (session-keyed candidate cookies):

- The contract appends `.<sessionId>` to `aiw-session`, `aiw-session-id`, `aiw-session-sig`, `aiw-session-candidate-id`, `aiw-session-organization-id`, `aiw-session-org-slug`, `aiw-session-expires-at`, and `aiw-csrf`. Unkeyed cookies do not authenticate.
- Readers select cookies by the URL's session ID or the owning route's ID; signatures bind that ID.

Production rate limits use a shared Redis fixed-window counter and require
`AIW_REDIS_URL` at startup. Repeated requests cannot extend the counter's expiry.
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
The callback consumes its SSO login state with one conditional update before the
code exchange. Of two callbacks with one state, one passes and the other gets
`SSO state has already been used`.

## Database and tenant isolation

### Roles and row-level security

### Routing and bootstrap

| Isolation tier | Data placement |
| --- | --- |
| `shared` | Platform PostgreSQL with RLS. |
| `isolated_data` | Registered per-tenant PostgreSQL on shared application infrastructure. |
| `dedicated` | A separate deployment whose platform database belongs to that customer. |

Tier migration with `migrate_tenant_to_isolated.py`:

- Before the run, the operator stops candidate traffic and worker jobs for the tenant and drains in-flight work. Traffic and jobs stay stopped from before the copy until the tool reports success, because GET polls can write.
- The operator resumes traffic and jobs only after success, when cached shared routes have expired.
