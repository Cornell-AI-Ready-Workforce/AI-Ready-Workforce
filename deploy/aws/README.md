# AWS synthetic staging deployment

Last verified: 2026-12-28

Staging runs synthetic data only on ECS/Fargate without high availability.
Two Terraform roots define the AWS foundation. JSON templates define ECS
workloads, schedules and rollouts.

Both `staging_smoke.py` modes require a valid audit chain, SLO status `ok`
and an empty stale lease list.

Gate A is repository-only. It permits formatting, `terraform init
-backend=false`, validation, template rendering, and dry-runs. It does not
permit image builds, Terraform planning against a real backend, `apply`, AWS
resource writes, or DNS, ACM, and email-provider changes.

The later live deployment sequence is:

1. Apply `terraform/bootstrap` from an explicitly allowed AWS account to create
   the state bucket, Terraform deployment role, and separate live-gate
   workload-operator role.
2. Apply `terraform/staging` to create the synthetic staging foundation.
3. Build and push immutable ECR images for the API and app; the worker reuses
   the API image.
4. Render and register the one-shot and long-running ECS task definitions.
5. Assert that the database is fresh, run owner-role migrations, provision the
   runtime role, and check both the runtime role and migration head as private
   one-shot ECS tasks pinned to exact registered revisions.
6. Bootstrap the synthetic tenant and one-shot staff handoff for the live
   gates, then create the API, worker, and app services.
7. Wait for service stability and probe API readiness at `/v1/meta/ready` and
   app health at `/health`.

[Infrastructure and templates](infrastructure.md)

## Day-two service releases

A pilot release after first boot uses a commit on `main` with successful
push-event `api-ci` and `secret-scan` runs. Dispatch `deploy-staging.yml` from
`main` with `revision=<full 40-character lowercase commit SHA>` and
`confirmation=deploy-staging`. The validate job requires main ancestry and skips
tag and manifest-version checks for SHA revisions.

A signed annotated `vMAJOR.MINOR.PATCH` tag is optional. Its push runs
`.github/workflows/release-tag.yml`, which dispatches `deploy-staging.yml` on
`main` with `revision=<tag>` and `confirmation=deploy-staging`.
The validate job checks the tag signature, main ancestry, and the release
manifest version at the tagged commit. The deploy job rechecks the verified
tag against the resolved SHA and requires an allowed signer before building images.

Release-please is the milestone release path. It keeps one release pull request on `main` with the next version
and the CHANGELOG entry. On merge, release-please creates
the GitHub release and the tag `ai-ready-workforce-vX.Y.Z`. The owner's signed
`vX.Y.Z` tag on the same commit can trigger deployment. Package versions in
`pyproject.toml` and `apps/app/package.json` stay at `0.1.0`; the manifest carries
the release version. Before release-please can open one, enable
"Allow GitHub Actions to create and approve pull requests" in the repository
settings or add a `RELEASE_PLEASE_TOKEN` secret. With a PAT, `pull_request` CI
runs on the release PR at once; with the workflow token, those runs wait for
approval by a user with write access.

### Release settings

The deploy job uses the GitHub environment `staging` after revision validation.
It checks the tagger allowlist and the other required settings before building images.

Environment secrets

- `AWS_ACCOUNT_ID` holds the 12-digit AWS account ID.
- `RELEASE_TAGGER_ALLOWLIST` holds the comma-separated list of tagger email addresses.
- `AIW_STUDY_ENTRY_TENANT_ID` and `AIW_STUDY_ENTRY_RUN_ID` select the panel study tenant and run.
- `AIW_STUDY_COMPLETION_REDIRECT_URL` holds the study completion survey URL.
- `AIW_STUDY_COMPLETION_CODE` holds the study completion code.

Environment variables

- `AIW_SES_IDENTITY_DOMAIN` holds the verified SES identity domain.
- `AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN` holds the domain of the configured platform operators.
- `AIW_OPEN_ENTRY_ORG_SLUG` selects the public tryout organization.
- `AIW_LEGACY_DOCUMENT_ACCENT` holds the retired accent name stored in older document looks.
- `AIW_SSO_ENABLED` is off by default. See "Single sign-on" in `infrastructure.md`.
- `AIW_WAIT_FILM_ALIASES` holds a JSON object from stored scenario slugs to wait film names. Each target must name an SVG in `apps/app/public/wait-films/` without the `.svg` extension. The app runs without aliases if it is missing.

`deploy/aws/.env` keys for local releases

- `AIW_AWS_ACCOUNT_ID` holds the 12-digit AWS account ID. The script stops before checking AWS login if it is missing.
- Set `AIW_SES_IDENTITY_DOMAIN` and `AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN` to the same values as the staging environment variables.
- Set `AIW_OPEN_ENTRY_ORG_SLUG`, `AIW_STUDY_ENTRY_TENANT_ID`, and `AIW_STUDY_ENTRY_RUN_ID` to the same values as in the staging environment.
- Local `verify` requires `AIW_API_BASE_URL` for the API version and `AIW_APP_BASE_URL` for the app front door.
- `AIW_STUDY_COMPLETION_REDIRECT_URL` holds the study completion survey URL. The local render stage fails if it is missing.
- `AIW_STUDY_COMPLETION_CODE` holds the study completion code. The local render stage fails if it is missing.
- `AIW_LEGACY_DOCUMENT_ACCENT` holds the retired accent name. The local render stage fails if it is missing.
- `AIW_WAIT_FILM_ALIASES` holds the optional alias map. Each target must name an SVG in `apps/app/public/wait-films/` without the `.svg` extension. Wrap the JSON in single quotes in the env file.

### Cutting a release

1. Push the batch to `main`.
2. For a pilot release, wait for successful push-event `api-ci` and `secret-scan`
   runs. Dispatch `deploy-staging.yml` from `main` with `revision=<full SHA>` and
   `confirmation=deploy-staging`.
3. For a milestone, merge the release pull request "chore(main): release X.Y.Z".
   Release-please creates the GitHub release and `ai-ready-workforce-vX.Y.Z` tag.
   To deploy by signed tag, pull `main`, then sign and push the merged release commit's tag.
   Push one tag at a time; a push of more than three tags creates no event.

   ```sh
   git pull --ff-only
   version="$(jq -r '."."' .release-please-manifest.json)"
   git tag -s "v${version}" -m "Release v${version}"
   git push origin "v${version}"
   ```

   Tag the release commit before further changes land on `main`: the deploy runs
   `main`'s workflow file with scripts from the release commit, and a changed
   script interface stops the run.
4. A release whose schema files changed stops in the deploy job before any image
   is published. Apply the reviewed one-shot, then dispatch `deploy-staging.yml`
   from `main` with the same `revision`, `confirmation=deploy-staging`, and the
   one-shot filename in `schema_ack`. Multi-step one-shots:
   [one-shots/README.md](one-shots/README.md).
5. When the gate names a failed CI run on the gate commit, rerun it with
   `gh run rerun <id>`. A new main push or push rerun cancels older in-progress
   main runs of `api-ci` and `secret-scan`. Rerunning an older push can cancel
   the head's run. Then dispatch the deploy again, same revision.
6. After the roll, run local `reissue`, `render`, `plan`, `verify` with the released SHA.

The workflow builds arm64 API and app images while push-triggered
`api-ci` and `secret-scan` runs finish, then polls for successful push runs on the
release SHA, including metadata-only merges, before AWS authentication (25-minute limit).
Main pushes use PR scope from the newest green push ancestor, so cancelled code stays in scope.
`apps/api/scripts/release_gate_sha.py` selects the release SHA for both lanes. The workflow
publishes immutable SHA image tags. Scans settle 120s; any HIGH or CRITICAL
finding in ECR or Inspector fails the gate.

The workflow reads the three current task definitions as configuration
metadata, never secret values or Terraform state. It plans API/worker and app
from their own deployed commits, publishes, scans, renders, registers, and
updates only selected units, and registers nothing for a healthy no-op. API and
worker roll together. App rolls with them unless `contracts/api/**` or
`apps/app/lib/aiw/api-schema.d.ts` changed since the deployed API commit.
Then app rolls after API and worker complete. Fail-safe full deploys also use that order.
Both lanes poll every 5 seconds for PRIMARY `rolloutState == COMPLETED` and
`runningCount == desiredCount`.
They fail when the expected revision's deployment reports `FAILED`, including
circuit-breaker rollback, or after 15 minutes.
INACTIVE deployment entries do not delay completion.
Workflow success requires the exact PRIMARY revision,
the actual positive desired count running, zero pending tasks, and HEALTHY
tasks, within 10 minutes. Failure restores or verifies only services in the attempted-update
mutation ledger.

This lane deliberately cannot run migrations or first-boot tasks, create or
delete services, read logs, change infrastructure, widen ALB ingress, or send
email. Changes in `apps/api/alembic/` or `apps/api/app/models/` since the deployed
API commit stop the deploy before image publication; the message lists the changed
files and the `schema_ack` dispatch recipe (step 4 above).

`deploy/aws/release_fast_lane.sh <stage> [<full-sha>|<vX.Y.Z tag>]` is a local
ARM lane for a machine with Docker and an `authmux` AWS session:
`build`, `push`, `scan`, `render`, `plan`, `gate`, `register`, `roll`,
`reissue` (synthetic-staff token, written only to
`~/.cache/aiw-release/<sha>/staff.token`), then `verify`. A tag argument must be
annotated, pass `git verify-tag` with the operator's keys, carry its own name in
the tag header, and match the manifest version at the resolved commit; the script
prints the tag and the resolved commit. The local lane does not check the tagger
allowlist or `main` ancestry. The read-only `gate <sha>` stage checks both workflows
for completed successful push runs on the gate SHA. Without a revision argument,
`build` uses `HEAD` and later stages use `~/.cache/aiw-release/CURRENT`. A release whose
`plan` names a schema change runs `schema-one-shot-<name>` (a reviewed
`deploy/aws/one-shots/<name>.sql`, applied by the migrations one-shot on the
new image) between `register` and `roll`. `roll-api-worker` and `roll-app` remain
available as separate stages and use the same PRIMARY poll. `scale-api-<n>`,
`scale-app-<n>` and `scale-worker-<n>` (1–9) change one service; see
[service autoscaling](infrastructure.md#service-autoscaling). Rolls preserve counts.
Read the [batch capacity checks](terraform/staging/README.md#batch-capacity)
before `scale-batch`. A deploy at batch size can double the possible database
connections from 396 to 792. Before `scale-rest`, close entry and push the API
image for the chosen SHA. It must contain `deploy/aws/one-shots/open-work-read.sql`.

Build refuses a dirty tree or a `HEAD` that differs from the SHA. Run
`plan` after `render`; unchanged units are skipped. Build, push, and scan may
start before CI concludes. `register`, all roll stages, and `schema-one-shot-<name>`
require the same green push runs as `gate`. Before any update, a roll checks
every service targeted by the stage. Each live revision must match the
revision captured at render or the revision registered for this release. If
another revision is live, run `render` and `plan` again.
Each `render` removes prior rendered task definitions, registered task-definition ARNs, and its completion marker.
`plan`, `register`, and `roll` require the marker written after a successful render.

`restore <full-sha>` uses the same AWS login as `roll` and does not check CI.
Run it with the original release work directory before rendering or registering
again. It checks all ledger services before any update and waits for the prior
revisions to finish rolling out. It uses the first prior revision for each
service and skips services already at that revision. Each first prior revision
must match the capture for that service. If the capture is missing or a
revision differs, restore stops. Restore by hand.
If the plan put the app after the API and worker, restore completes the app
first. A live revision from
another release or a schema change stops restore. For a schema change, earlier
code may not run on the new schema. Restore by hand.

`deploy/aws/release_fast_lane.sh ship <full-sha>` runs login, build, push,
scan, render, plan, gate, register, roll, and verify. The gate polls every
10 seconds for green push-event api-ci and secret-scan, with a 25-minute limit.
Each gate subprocess shares that deadline.
Failures name the stage and exit code. Logs append UTC start/end times and exit
codes in `~/.cache/aiw-release/<sha>/logs/<stage>.log` and print to the terminal.

A repeat call confirms done-markers against local images, ECR scans, and ECS
revisions and deployment state. Relative manifests check fixed files, the release sha,
and the deviations input before reuse.
Login, schema checks, the CI gate, and verification always run again.
Foreign revisions stop ship; run `render` and `plan` again.
Completed registered revisions resume at `verify`.
Changes since the deployed API sha in `apps/api/alembic`,
`apps/api/app/models`, or `deploy/aws/one-shots` stop after plan with exit 3
and the changed paths. Run reviewed one-shots and remaining stages by hand.
Ship never runs a one-shot. Individual stages remain available.

For owner-approved extra environment variables, set `AIW_FAST_LANE_ENV_DEVIATIONS`
to a JSON file when running `render`:

```json
[
  {"service": "worker", "name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "action": "carry"}
]
```

```bash
AIW_FAST_LANE_ENV_DEVIATIONS=/path/to/approved-env-deviations.json \
  deploy/aws/release_fast_lane.sh render <full-sha>
deploy/aws/release_fast_lane.sh plan <full-sha>
```

`service` accepts `api`, `worker`, or `app`. `carry` preserves the exact live
value for that service. `drop` omits the variable from the new task definition.
Declarations contain names and actions, never replacement values. Each name must
exist in that service's live environment and fall outside its existing contract.
Required settings, template-owned settings, release metadata, and secret references
cannot be changed through this input. Undeclared extra names still fail.

Render leaves the captured task definitions unchanged. It saves validated audit
rows in `env-deviations.tsv`; `plan` includes each row in `plan.tsv` as
`env-deviation<TAB>service<TAB>action<TAB>name`, without values. Drops force the
affected deployment unit to roll, including API and worker together.
Rerendering clears the prior plan and deviation report. Declare each deviation
again on every render that needs it.

Direct script calls accept `--env-deviations <file>` and
`--env-deviations-report <tsv-file>` on `derive_aws_service_release_env.py`.
The derived env file carries the validated declarations to the service renderer.

## Pre-batch database gate (#406)

Use the authored manifest passed to `sync_family`; private pilot packs must exist locally.

```sh
make db-scale-gate SCALE_ARGS='--sessions 2000 --family-manifest /path/to/manifest.yaml --output output/scale-2k'
make db-scale-gate SCALE_ARGS='--sessions 20000 --family-manifest /path/to/manifest.yaml --baseline output/scale-2k/plans.json --output output/scale-20k'
make load-test-local SCALE_ARGS='--family-manifest /path/to/manifest.yaml --output output/scale-load'
```

The commands own isolated Compose projects and free loopback ports, including signal cleanup.
`AIW_SCALE_DB_PORT` selects an explicit port; shared database ports are refused by the seeder.
All arrivals use one tenant. A second tenant supports negative checks.
The seed copies a real two-task lifecycle with mixed states and dated history.
`seed.json` records actual rows, state counts, and relation sizes.
`participants.json` contains synthetic arrival identifiers; runtime passwords are random and removed after cleanup.

`plans.json` records aggregate SQL evidence, replayed setting names, plan modes, write table-counter deltas, and failures without parameter values.
The staff table in `plans.md` includes `plan_mode`.
SELECT and read-only WITH statements run in custom and forced-generic modes under captured RLS settings.
UPDATE, DELETE, and writable WITH statements run once.
All EXPLAIN executions use rolled-back transactions.
Startup requires a non-superuser runtime role without BYPASSRLS, forced RLS, and an empty sessions result without a tenant.
The plan gate fails on node work above 500 rows.
SQL, EXPLAIN execution, and trigger times are diagnostic on the shared host; they do not fail the gate.
`AIW_SCALE_SQL_BUDGET_MS` sets only the threshold for `latency_observations`; its default is 50 ms.
Statement-ceiling breaches and unequal statement counts between 2k and 20k fail the gate.
Outside `BOUNDED_SCANS`, the gate rejects sequential scans with one read-only exception.
The two-tenant fixture has one scenario assignment and at most one scenario copy per tenant.
A scan of `scenario_assignments` or `scenario_copies` must fit the recorded size of that table, at most two rows.
Both table counts must stay fixed between 2k and 20k. Returned and filtered rows across loops must total at most 500.
The buffer checks and all write checks still apply.
Write EXPLAIN measures `pg_stat_xact_user_tables` before and after execution within the same rolled-back transaction.
Deltas include `seq_scan`, `seq_tup_read`, and `idx_tup_fetch`.
The deltas include AFTER-trigger work only for writes whose replay changes rows; a write whose replay matches no rows has no trigger work measured.
Outside `BOUNDED_SCANS`, a sequential-scan delta fails admission, and each counter's 20k delta must not exceed twice its 2k delta.
Existing named staff scan exceptions remain applicable.
Each statement's top-node shared hit plus read blocks must stay within twice its baseline, with an 8-block floor.
The absolute ceiling is 1,000 shared blocks per statement. Comparisons use route, `sql_sha256`, source, and plan mode.
Missing routes, EXPLAIN errors, and cross-tenant reads without a 404 response fail the gate.
Every session count except 2,000 requires a baseline; admission comparisons require 2,000 and 20,000 sessions.
The explicit staff-growth exceptions name #405; all other failures fail the gate.
The scale test skips unless `AIW_SCALE_DB_URL` is set. A skip is not a pass.
Plans mode requires a fresh `plans.json` with `passed: true`, even when pytest exits successfully.

The [local load test runbook](../scale/README.md) defines the load evidence, budgets, score-job replay, and before/after compare.

Do not raise statement ceilings, `MAX_SELECT_ROWS`, or buffer ceilings to pass.
Do not add `BOUNDED_SCANS` or `EXPECTED_FAILURES` entries to pass.
The only `EXPECTED_FAILURES` entries are the #425 staff buffer reads; they pass only with a measured block count within 11 shared blocks per staff-tenant session.
A failed gate blocks batch admission.

RDS PostgreSQL exports use `/aws/rds/instance/${local.name_prefix}-postgres/postgresql`, encrypted with 14-day retention.
Existing logs are not backfilled. [RDS log export](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_LogAccess.Concepts.PostgreSQL.html).
`shared_preload_libraries` needs a reboot; check the live parameter status before changing it.
`provision_postgres_diagnostics.py` installs `pg_stat_statements`; it does not preload the library or reboot RDS.
`log_parameter_max_length = 0` and `log_parameter_max_length_on_error = 0` suppress bound values.
`log_error_verbosity = terse` suppresses DETAIL row values, including lock-wait DETAIL lines.
Lock diagnosis uses Performance Insights and `pg_locks`. [PostgreSQL logging](https://www.postgresql.org/docs/18/runtime-config-logging.html).
Validate with `terraform -chdir=deploy/aws/terraform/staging fmt -check` and `validate -no-color`.
No gate applies Terraform, reboots RDS, or authorizes batch admission after a failed result.
