# Frontend, validation, and deployment

Status: canonical | Last verified: 2027-01-01

## Frontend boundaries

Shared visual values and primitives are specified in [DESIGN.md](../DESIGN.md).
`apps/app/scripts/check-no-direct-use-effect.mjs` holds the React Effect
allowlist. [DESIGN.md](../DESIGN.md) §10 holds the headed browser check.

## Test boundaries

Contract checks cover OpenAPI and generated frontend types, event registries,
resource validation, migration state, and release prerequisites. Frontend checks
cover lint, types, component behavior, and the default production build. Persona
simulation over the candidate API exercises candidate behavior; frozen-packet
evaluator benchmarks exercise scoring. Neither establishes population validity
or fairness alone.
Simulation fleets require a supervised end-to-end pass and owner sign-off before
scaling.

- The final `CI` result rejects failed, cancelled, or unexpectedly skipped gates.

[CI policy](../.github/CI.md) defines the check graph and repository-rule
recommendations. Deployment consumes validated CI results. Runtime versions belong
in [mise.toml](../mise.toml) and [mise.lock](../mise.lock), with application dependency
locks in [uv.lock](../uv.lock) and [package-lock.json](../apps/app/package-lock.json).

## Deployment boundary

Release triggers:

- A pilot release deploys from a full commit sha on main (L325); a signed annotated `vX.Y.Z` tag marks a milestone and may deploy too.

Deploy workflow:

- A code release preserves the active study tenant, run and scoring unit. Before accepting traffic, the API resolves the configured run in its tenant and checks the stored scoring unit against the approved digest. This check creates no participant or session.

- Migrations and runtime-role provisioning run as separately reviewed one-shot owner tasks, not inside API/worker startup. They take a password-free owner URL; ECS injects the owner password from the RDS-managed master secret at task start, so weekly master rotation needs no manual sync. Deployment attempts and rollback use durable state to avoid overwriting a concurrent release.

- The API and worker reject unknown `AIW_RUNTIME_ENV` and `AIW_SYNTHETIC_STAGING`
  values at startup. `AIW_RUNTIME_ENV` accepts `dev`, `development`, `staging`,
  `production`, and `test`. `AIW_SYNTHETIC_STAGING` accepts `true` and `false`,
  ignoring surrounding whitespace. Unset or empty values default to `dev` and
  `false`, respectively. Only `production` triggers the production hardening checks.

Infrastructure is split into
[bootstrap](../deploy/aws/terraform/bootstrap) for shared deployment prerequisites
and [synthetic staging](../deploy/aws/terraform/staging) for the staging stack:

- Budget alarms report spend; they are not a hard spending cap.

- Staging capacity changes require the configured AWS account. Returning to
  rest also requires an idle workload, registry coverage of all sessions and
  stable services before and after the [owner check](../deploy/aws/one-shots/README.md#scale-down-guard).

- Dedicated deployment configuration lives under [deploy](../deploy).

Organization entry settings live in four nullable columns on the global
`organizations` directory: study run, open run, completion redirect URL, and
completion code:

- The ops organization page reads and replaces them through the operator BFF route `/api/operator/organizations/<id>/entry`, beside `PATCH /api/operator/organizations/<id>` for the organization edit.

- The operator research export includes these sessions through their organization-owned run.

Optional paid-panel completion and redirect handling use server-held run
configuration and HMAC-bound identity. Completion codes stay withheld until
the configured final debrief requirement is recorded. Client input never selects
a tenant or grants candidate access.
Sessions on an organization's configured study run use only that organization's
completion settings and the ID query rewriting. Missing settings yield
the minted code. Other sessions on the env study run use
`AIW_STUDY_COMPLETION_*`; there is no fallback from org settings to env settings.

Organization status rules are in [Organization portal](organization-portal.md#organization-status).
