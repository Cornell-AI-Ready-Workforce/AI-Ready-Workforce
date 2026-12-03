# Frontend, validation, and deployment

Status: canonical | Last verified: 2026-12-03 (public tryout previews and explicit start; GitHub-hosted CI runners only; only the staging deploy job in the GitHub environment `staging`; CodeBuild runner resources exist only when bootstrap enables them; eight tenancy shards; serialized worker database bootstrap; affected tenancy checks and local evidence reuse; L604: organization-routed tryout; one score-wait owner for `/feedback` and `/reflection`; scan quiet period and ordered final reads; L598: main push cancellation, tested-ancestor CI planning, and release-commit deploy gates)

## Frontend boundaries

Next.js server routes and actions mediate authenticated API access. Server
Components own route reads; TanStack Query owns live client reads and polling
under the application query provider. The score wait on `/feedback` and
`/reflection` is the exception: one hook, `components/candidate/use-score-wait.ts`,
owns its capped poll timer, which refreshes the Server Component read, its wait
phase, and its last good read. A 5xx or a transport failure of a loader read is
transient (`lib/aiw/score-wait-read.ts`): the page keeps the last good read,
including a self-assessment draft, and the polls retry until the cap.
Authentication, session-binding, retirement and navigation errors stay final.
Production workspaces read real APIs.
Explicit development previews are separate and cannot become silent production
seed-data fallbacks. Types are generated from the committed API contract.

Oxlint scope rules in `apps/app/oxlint.config.mts` keep frontend imports one-way.
Shared code (`components/ui`, `design`, `hooks`, `lib`) imports no scope. The
evaluation scope (candidate reports), the candidate runtime scope
(`components/candidate/cowork`, the candidate proxy) and the platform scope
(operator, portal and employer surfaces) import only shared code and themselves.
The rules cover static imports, re-exports and string `import()` calls, and reject
any `..` segment in a relative path. Existing exceptions are listed per file and
fail lint once unused.

Shared visual values and primitives are specified in [DESIGN.md](../DESIGN.md).
[Agent rules](../AGENTS.md) define version-matched Next.js documentation,
React Effect restrictions, affected-check selection, and headed browser QA.

Candidate workspace, feedback, and operator query reads pass TanStack Query's
abort signal into `fetch`. Leaving a screen or replacing a query cancels its
pending read; mutations and durable jobs keep their completion contract.

## Test boundaries

The regular [backend suite](../apps/api/tests) creates and migrates an ephemeral
PostgreSQL database for each worker or serial run. The xdist controller only
reclaims stale databases; it does not create a database. Setup holds a session
advisory lock on the shared admin database through creation and migration, so
full-schema migrations from these workers run one at a time. The lock
releases on success or failure; test bodies still run in parallel. Alembic targets
the private test database explicitly, even when a caller sets an owner URL.
The privileged test connection does not prove RLS.
[The PostgreSQL tenancy suite](../apps/api/tests_tenancy_postgres) uses the runtime
role to verify forced RLS, absent-scope failures, and cross-tenant denial.
It applies every migration from empty and checks forced RLS and the four tenant
policies on every tenant-owned table. It verifies principal → setting → policy
end to end. Cross-tenant negative tests cover a subset of tables and endpoints.

Contract checks cover OpenAPI and generated frontend types, event registries,
resource validation, migration state, and release prerequisites. Frontend checks
cover lint, types, component behavior, and the default production build. Persona
simulation over the candidate API exercises candidate behavior; frozen-packet
evaluator benchmarks exercise scoring. Neither establishes population validity
or fairness alone.
Simulation fleets require a supervised end-to-end pass and owner sign-off before
scaling. Offline agent-bundle experiments keep checksums, repeat identities,
and budgets separately from production evidence.

The [GitHub workflows](../.github/workflows) validate workflow definitions before
they run backend, frontend checks, frontend builds, and release gates in parallel:

- The backend suite runs across eight deterministic pytest shards. Lint, type, and contract checks run independently. `test` requires all shards and static checks.
- Frontend server/helper tests use Node and DOM tests use jsdom, with file isolation across three Vitest shards. `frontend` requires all shards and the production build.
- Eight tenancy shards use separate PostgreSQL containers to isolate their shared runtime-role name. Tenancy runs only when the shared input planner selects it. Release smoke, migration and load checks remain separate platform gates. The final `CI` result requires the exact planned tenancy outcome; an unexpected skip fails.
- The final `CI` result rejects failed, cancelled, or unexpectedly skipped gates.
- Tenancy selection skips documentation, frontend components/styles/tests and independent Python test modules. API runtime code, server routes/actions/auth, migrations, roles, fixtures, dependencies, CI/test configuration and unknown paths require the full suite. The planner follows references from the PostgreSQL tests into ordinary API and scoring test helpers, including imports embedded in subprocess strings and transitive helpers. A changed or deleted shared helper remains in scope. Missing or unreadable test inventories require the suite. It does not infer safety for other backend code.
- Local `make prepush` uses the same selector against the `origin/main` merge-base and includes staged, unstaged and untracked files when dirty runs are allowed. A clean, unchanged checkout can record a successful tenancy run in ignored `output/prepush/tenancy-pass.json`. Later runs compare all changes since that revision; an unchanged relevant input set can reuse the pass even while the branch still differs from `origin/main`. Evidence is checked under the heavy-lane lock. A selected rerun invalidates the old record before execution; failed or interrupted runs cannot leave it reusable. Dirty or concurrently changed checkouts do not save evidence. Reuse prints `SKIPPED` with its evidence revision, never a new pass. `PREPUSH_TENANCY=1` forces a fresh run.
- Main CI evaluates tenancy changes since its proven successful push ancestor, so cancelled risky pushes remain in scope. The first scope-policy change requires the suite because CI configuration is an input. Manual runs, merge groups, `ci:full`, empty or unproven scope still run the full suite. This changes selection and evidence reuse, not RLS requirements or negative-test coverage.
- Stack-internal PRs run `workflow-checks` and the final `CI` result; they omit platform checks. Main pushes use the same scope rules as PRs into `main`. Approved public documents and release metadata can skip platform jobs. Frontend tests run when frontend sources or disk inputs change. Merge groups and manual runs retain full platform checks. Feature branches use PR or manual checks; automatic push checks run only on main.
- L598 (main CI waste reduction): each main push or push rerun cancels older main push runs of `api-ci` and `secret-scan`. Rerunning an older push can cancel the head's run. PR, merge-group, and manual concurrency stays unchanged. Only the newest main commit is assured deployable without a manual rerun.
- Main push planning compares HEAD with the newest ancestor having a completed, successful push-event `api-ci` run on main. It searches at most five pages of 100 successful runs with ten-second request timeouts. The planner uses `GITHUB_TOKEN` with job-scoped `actions: read`. It does not use `event.before` as the diff base. Cancelled code pushes remain in the next head's diff.
- Main's file-size gate uses the same proven base. An unproven base selects HEAD's first parent; no parent fails closed. Backend document inputs remain in scope, including this topic, `deploy/aws/README.md`, and the staging Terraform README.
- An unproven base selects full checks and prints the reason. This includes missing green ancestors, run-history API failures, zero `before` SHAs, and force pushes whose `before` is outside HEAD's history. Planned skips still produce a successful head run through the final `CI` job.

[CI policy](../.github/CI.md) defines the check graph and repository-rule
recommendations. Deployment consumes validated CI results. Runtime versions belong
in [mise.toml](../mise.toml) and [mise.lock](../mise.lock), with application dependency
locks in [uv.lock](../uv.lock) and [package-lock.json](../apps/app/package-lock.json).

Every CI job runs on a GitHub-hosted runner: `ubuntu-latest`, or `ubuntu-24.04-arm`
for the ARM canary and the staging deploy job. No workflow selects a CodeBuild runner.
[Bootstrap](../deploy/aws/terraform/bootstrap/ci-runners.tf) still defines ephemeral AWS
CodeBuild runners. It creates the runner,
its connection, its log key and its log group only when the Terraform variable
`enable_codebuild_ci_runner` is true. The default is false.
A GitHub App connection
is the trust edge between repository workflow jobs and AWS runner registration.
The runner role can write its own logs and obtain tokens from that connection;
it has no workload or release permissions. Accepted risk:
[`codeconnections:GetConnectionToken`](https://docs.aws.amazon.com/service-authorization/latest/reference/list_codeconnections.html)
has no repository condition key. The GitHub App installation must be limited to
`Cornell-AI-Ready-Workforce/AI-Ready-Workforce`. CI logs use a dedicated bootstrap
KMS key and `/aiw/ci/runner`, outside staging log permissions.

## Deployment boundary

Release triggers:

- A pilot release deploys from a full commit sha on main (L325); a signed annotated `vX.Y.Z` tag marks a milestone and may deploy too.
- The operator dispatches the [staging workflow](../.github/workflows/deploy-staging.yml) on main with `revision` set to the sha or the tag. A tag push runs [Release tag](../.github/workflows/release-tag.yml), which dispatches the same workflow. The deploy therefore always runs main's workflow file. The deployment role trusts only jobs in the GitHub environment `staging` of the configured repository.
- Both revision forms require main ancestry. A tag is accepted when GitHub verifies its signature, the tagger is allowlisted, and the tag version equals the release-please manifest at that commit; a sha skips the tag and manifest checks.
- Manual dispatch with the same tag serves reruns and, with `schema_ack`, releases whose schema files changed.
- Release-please maintains the release pull request (version and CHANGELOG); the operator merges it as soon as it opens. On merge, release-please creates the GitHub release and its own tag `ai-ready-workforce-vX.Y.Z`. It needs the repository setting "Allow GitHub Actions to create and approve pull requests" or a `RELEASE_PLEASE_TOKEN` secret.

Deploy workflow:

- Only the deploy job runs in the GitHub environment `staging`; the validate job reads no secret and no variable. Both jobs use GitHub-hosted runners; the deploy job uses `ubuntu-24.04-arm`. `AWS_ACCOUNT_ID`, `RELEASE_TAGGER_ALLOWLIST` and the four study settings are environment secrets; the other deploy settings are environment variables. The deploy job's first step requires the tagger allowlist and, for a tag, re-reads the tag and checks that it still matches the verified release and that its signer is allowlisted, before checkout, build or AWS credentials.
- The workflow requires successful push-event `api-ci` and `secret-scan` runs before cloud authentication, with a 25-minute gate deadline. Both deploy lanes gate on the release commit itself, including release-metadata merges. Its tested-ancestor plan covers code whose previous run was cancelled. If that code already passed, metadata-only jobs can skip and the release commit remains green-able.
- The workflow builds ARM images before cloud authentication and deploys selected units. API and worker release together. App rolls with them unless `contracts/api/**` or `apps/app/lib/aiw/api-schema.d.ts` changed since the deployed API commit; contract changes and fail-safe full deploys delay app until API and worker complete.
- Any change under `deploy/aws/one-shots/`, including README edits, selects API and worker. Staging publishes and scans that image before registration and roll. The plan states this image requirement beside the changed paths. The fast lane uses the same component plan. App selection and contract ordering keep their existing rules.
- Component selection ignores backend and app tests when no one-shot, migration, or model changes exist in either component's release diff. Those changes restore previous test-file service selection, which also gates image publication and scanning. Test-only inputs cover `apps/api/tests/**`, `apps/api/tests_tenancy_postgres/**`, app `__tests__` folders, `apps/app/tests/**`, `*.test.ts`, `*.test.tsx`, and `*.e2e.ts`. The `apps/api/tests/fixtures/document_v1/**` resources remain runtime inputs because the packaged scale seeder reads them. Backend tests reject runtime path references to test-only inputs, except reviewed references in a narrow allowlist. The guard ignores comments and scans deployment command templates and existing tracked runtime sources. Image contents are unchanged. Generated API types retain app selection and contract ordering. Release helpers `release_ship.sh`, `release_manual_stages.sh`, and `release_gate_timeout.py` remain inert. Unknown paths still select a full roll.
- Both lanes poll PRIMARY `rolloutState == COMPLETED` and `runningCount == desiredCount` every 5 seconds. They fail when the expected revision's deployment reports `FAILED`, including circuit-breaker rollback, or after 15 minutes. Ten consecutive read failures abort after nine retry waits, preserving the 45-second retry window. INACTIVE deployment entries do not delay completion.
- Both lanes gate the arm64 child digest through `deploy/aws/require_settled_scan.sh`. ECR must report COMPLETE/ACTIVE. Inspector coverage must match the digest, report ACTIVE/SUCCESSFUL or INACTIVE/SCAN_FREQUENCY_SCAN_ON_PUSH, and have `lastScannedAt` at least 120 seconds old. A passing attempt reads coverage, Inspector findings, then ECR findings again, in that order. HIGH/CRITICAL findings from either source fail and print each title once per image. Absent ECR severity counts are allowed only after the quiet period and these three checks pass. Invalid timestamps and timestamps more than five seconds ahead of the clock fail. Every other INACTIVE reason fails. Unsettled scans fail after 49 attempts, 15 seconds apart; terminal states, unknown states, and read errors fail closed. Both deployment role policies declare the region-scoped Inspector list reads.
- The local lane checks AWS login from its checkout before AWS-stage work and preserves authmux errors. Its CI gate uses native `gh`. It prevents idle sleep on battery. Run local `render` and `plan` for the released sha before `verify`. Verification requires the plan's API sha and a front-door HTTP 200; missing or invalid plans fail. The expected API sha is the release sha for an API/worker roll, or the recorded deployed API sha when skipped. Both endpoint results print even after failure.
- Local `ship <full-sha>` runs login, build, push, scan, render, plan, gate, register, roll, and verify. Its gate polls successful push runs for up to 25 minutes. Each subprocess shares the remaining deadline; expiry kills its process group and rejects late success. Each stage appends UTC timestamps and its exit code to the release work folder's `logs/<stage>.log`. Resume requires done-markers and fresh Docker, ECR, and ECS evidence. Relative manifests verify fixed render and plan artifacts inside the current work folder; absolute-path markers cannot authorize reuse. Render also binds the release sha, deviation declaration checksum, and service image tags. Login, schema checks, CI gates, and endpoint verification always repeat. Ship's AWS reads preserve authentication errors and the login hint. Before register and roll, ship checks live revisions against the render capture. Foreign revisions require render and plan again. Completed registered revisions resume at verify, including recovery of missing register/roll markers. Completion uses the shared rollout waiter's rule. Schema changes under `apps/api/alembic`, `apps/api/app/models`, or `deploy/aws/one-shots` stop after plan, before registration. Ship lists changed paths and leaves one-shots and remaining stages to the operator.
- The local fast lane accepts declared carry/drop actions for extra live environment variables through `AIW_FAST_LANE_ENV_DEVIATIONS`. Required settings and secrets keep their validation. Each deviation appears in `plan.tsv` without its value; drops schedule the affected deployment unit even when its image is unchanged. The fast lane requires a completed render before plan, register, or roll; each re-render clears prior registered task-definition ARNs.
- Migrations and runtime-role provisioning run as separately reviewed one-shot owner tasks, not inside API/worker startup. They take a password-free owner URL; ECS injects the owner password from the RDS-managed master secret at task start, so weekly master rotation needs no manual sync. Deployment attempts and rollback use durable state to avoid overwriting a concurrent release.
- Releases carry an optional annotated `v<major>.<minor>.<patch>` git tag that the workflow and the fast lane pass into the task definitions. `GET /v1/meta/version` returns it as `release_tag` beside the git sha.

Infrastructure is split into
[bootstrap](../deploy/aws/terraform/bootstrap) for shared deployment prerequisites
and [synthetic staging](../deploy/aws/terraform/staging) for the staging stack:

- Staging declares ALB WAF protection, enhanced ECR scanning, and GuardDuty findings routed through EventBridge to the encrypted alerts topic.
- Synthetic staging is a non-HA environment, uses SES, and does not enable the candidate code-executor endpoints. Container roots are read-only with bounded writable temporary storage where required.
- Budget alarms report spend; they are not a hard spending cap.
- `aiw-job-queue-failed-permanent` alarms only on unrecovered jobs through `FailedPermanentUnrecoveredRecent`; no worker log alarm duplicates these failures. Worker log metric filters alarm on bursts of `llm_call_failed` events and on individual `session_timebox_sweep_session_failed` events.
- Dedicated deployment configuration lives under [deploy](../deploy).

Organization entry settings live in four nullable columns on the global
`organizations` directory: study run, open run, completion redirect URL, and
completion code:

- The operator-only `GET`/`PUT /v1/operator/organizations/{organization_id}/entry` API audits reads and replaces all four settings atomically; null clears a setting.
- `make set-org-entry ORG=<id> STUDY_RUN=<id> OPEN_RUN=<id> COMPLETION_URL=<url> COMPLETION_CODE=<code>` calls it with `AIW_OPERATOR_TOKEN`; omitted values clear the corresponding settings.
- The ops organization page reads and replaces them through the operator BFF route `/api/operator/organizations/<id>/entry`, beside `PATCH /api/operator/organizations/<id>` for the organization edit.
- Each configured run must belong to the organization, checked on write and on entry, including repeat arrivals. Slug lookup uses the public organization directory. Unknown or library slugs return 404, unconfigured entry returns 503, and non-shared tiers return 409 `isolated_tenant_unsupported`. Org entry writes keep the shared tier lock in each transaction.
- The operator research export includes these sessions through their organization-owned run.
- Production applies migration `20260930_0004_org_entry` (follows `20260930_0003_scenario_refs`) with `deploy/aws/one-shots/ws23-org-entry.sql`.

Optional paid-panel completion and redirect handling use server-held run
configuration and HMAC-bound identity. Completion codes stay withheld until
the configured final debrief requirement is recorded. Client input never selects
a tenant or grants candidate access.
Sessions on an organization's configured study run use only that organization's
completion settings and the ID query rewriting. Missing settings yield
the minted code. Other sessions on the env study run use
`AIW_STUDY_COMPLETION_*`; there is no fallback from org settings to env settings.

Organization status rules are in [Organization portal](organization-portal.md#organization-status).

The platform `/tryout` resolves `AIW_OPEN_ENTRY_ORG_SLUG` through the organization registry and its shared-tier open entry (L604).
The API task template sets the slug to `tryout`. `AIW_OPEN_ENTRY_TENANT_ID` and `AIW_OPEN_ENTRY_RUN_ID` are removed.
Missing configuration or a run outside that organization returns an explicit unavailable response. There is no default run.
Operators use `aiw_ops tryout set` and `tryout show`; changing the selected scenario after setup requires no deployment.
A visit to `/tryout` reads the current assessment introduction and its time limit without creating a participant or session. The introduction posts to `/tryout/start` on the same origin. This action resolves the selected run again, opens the participant's session, and records the existing preflight acknowledgment before sending the participant to the workspace. An active session with a valid session cookie can return through its existing launch page. When re-entry needs finalization or renewal, the participant continues through `/tryout/start`.
The study entry configuration remains independent. Production organization creation and rollout remain manual.
