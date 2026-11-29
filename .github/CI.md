# Continuous integration

## Events and required checks

| Event | `api-ci` checks |
| --- | --- |
| Pull request with `ci:full`, including a stacked PR | All checks |
| Pull request whose base is not `main` | Workflow validation and the final `CI` result |
| Pull request targeting `main`, changing only approved public documents that backend and frontend tests do not read | Workflow validation and the final `CI` result |
| Pull request targeting `main`, changing only `CHANGELOG.md` and/or `.release-please-manifest.json` | Workflow validation and the final `CI` result |
| Any other pull request targeting `main` | Full backend, frontend build and static checks, release gate, and `CI`; full frontend tests when their inputs change |
| Push to `main` | PR scope from the newest tested ancestor |
| Manual run, merge group | All checks, including documentation-only changes |

Feature branches run checks when a PR opens or receives new commits. Branch
pushes do not start a second workflow. Branches without PRs can run `api-ci`,
`secret-scan`, and `dependency-audit` manually.

[The planner](../apps/api/scripts/plan_ci.py) owns the document, release, and backend/frontend input lists.
Owner decision L345 requires the full backend suite for every platform PR.
Import graphs cannot account for shared fixtures, source scans, or string patch targets.
Frontend tests also run in full or skip; they never use `vitest related`.

Any change under `apps/app/` or in `FRONTEND_DISK_INPUTS` runs all frontend tests.
That list covers `api-ci.yml` and external templates, fixtures, service sources, contracts, examples, and documents read through the filesystem.
The planner tests scan tracked frontend sources for filesystem reads and external imports, including `?raw`, and reject missing external inputs.
`README.md`, `AGENTS.md`, and `DESIGN.md` therefore require the platform despite being public documents.

PR planning requires a nonempty string base ref. Without `ci:full`, stacked PRs omit platform checks.
The label overrides all PR skips and forces full frontend tests. Adding or removing it reruns planning.
Release-only PRs skip platform jobs. [release_gate_sha.py](../apps/api/scripts/release_gate_sha.py) selects the release commit itself, including metadata-only merges.
Deployment waits for that commit's successful push runs. Adding any non-release file restores platform checks.
Other unknown paths require the full backend and platform gates; frontend tests depend on their input list.
Markdown under application directories can be runtime input and is not exempt.
Renames include the old and new paths. An unavailable PR base revision fails
planning, and an empty diff requires full CI.

L598 (main CI waste reduction): main pushes use the same path rules as PRs into `main`.
The base is the newest ancestor with a completed, successful main push `api-ci` run, not `event.before`.
The search reads at most five pages of 100 successful runs. Cancelled code changes remain in the next head's diff.
No proven base, an API failure, zero `before`, or a force push outside HEAD ancestry selects full checks with a reason.
Main's file-size gate uses that proven base. Without one, it uses HEAD's first parent and fails if no parent exists.
`BACKEND_DOCUMENT_INPUTS` keeps documents read by backend tests in the platform plan, including the frontend/deployment architecture topic.
Planned skips still produce a successful head run through the final `CI` job.
Each new main push or main push rerun cancels older in-progress main runs of `api-ci` and `secret-scan`.
Rerunning an older push can cancel the current head's run; the next push cancels that rerun.
PR, merge-group, and manual concurrency remains unchanged.

After publishing these workflows and verifying their first runs, configure
repository rules to require `CI` and `gitleaks`. These files do not configure repository
rules or enable a merge queue. Avoid requiring workflows with path filters or
weekly schedules: they do not produce a check on every pull request.

## Job dependencies

[api-ci](workflows/api-ci.yml) validates all workflows with checksum-verified
actionlint and applies the file size gate to changed files before starting
platform jobs. Backend tests, frontend checks, frontend builds, and release
checks then run independently.

- `backend-checks`: backend lint, types, documentation, import contracts, and other contract checks.
- `backend-tests`: eight concurrent pytest shards, each with its own PostgreSQL container.
- `scoring-tests`: two pytest shards for `packages/aiw-scoring`, independent of backend checks.
- `frontend-checks`: three Vitest shards when planned; otherwise the job skips.
- `frontend-build`: API type drift, lint (Oxlint), TypeScript, and the default production build, with the Next.js build cache.
- `release-checks`: eight PostgreSQL tenancy shards on 2-core runners; the suite runs on one core.
- `release-smoke`: migrations, runtime-role setup, release-gate tenants, and the smoke and load checks against a running API and worker.
- `CI`: requires workflow validation and every platform job to succeed;
  accepts skipped platform jobs only when the planner omits the platform, and
  skipped frontend tests only when the planner skips them.

Frontend static checks stay in `frontend-build` so skipping tests cannot omit these gates.
Frontend tests and the build remain independent; neither waits for the other.
Job timeouts are 10 minutes for backend tests, eight for scoring tests, release checks and release smoke, and six for the frontend build.
Backend checks, frontend tests, workflow validation, and the `CI` gate have five-minute limits.
`CI` checks every job directly, so no intermediate gate job waits for a runner.

Failed, cancelled, or unexpectedly skipped jobs cannot pass the final gate.
Backend, scoring, and tenancy shards partition collected pytest node IDs by recorded
duration: each runner assigns cases longest first to the least-loaded shard, using
[ci_test_durations.json](../apps/api/scripts/ci_test_durations.json). Cases under
0.5s, and new cases, share one mean weight. Parameterized cases belong to exactly one shard.
Each shard prints its durations to the job log. To refresh the file, run
`uv run python apps/api/scripts/update_ci_test_durations.py RUN_ID` for a successful run. Backend shards retain PostgreSQL,
xdist workers, and the full default collection before partitioning. Each matrix
keeps running after a shard fails so every result remains available. Local
`make test` continues to run the complete suite.

Tenancy shards use separate PostgreSQL containers because their runtime role is
cluster-wide. They run without xdist. A local [composite action](actions/start-postgres/action.yml)
starts the pinned image for each database job and polls TCP readiness once per second, for up to 90 attempts.
The temporary Unix-socket bootstrap server cannot pass this check. Each shard migrates a fresh database and
retains the forced-RLS and cross-tenant negative tests. Backend fixtures use the
migrated schema directly; they no longer repeat ORM schema creation before each API test.

Frontend server and pure-helper tests run in Node. Browser storage, hooks, and
rendered component tests use jsdom with the existing DOM setup. Both Vitest
projects share the same coverage scope and run files without worker isolation
(`isolate: false`). `vitest.shared-setup.ts` re-evaluates app modules for each
file and restores environment variables, stubs, and timers after it;
`vitest.setup.ts` also cleans up rendered trees and resets jsdom storage,
cookies, the document, and the URL. Packages and the test environment stay
loaded per worker, which halves local shard time.

Sharding preserves every test. Extra jobs repeat
dependency setup and can increase runner usage. Measure total completion time,
including queues and aggregate jobs, separately from runner usage.

One pull request exposed duplicate push and PR runs for the same head revision.
Its PR run took 6m42s while a push run used runners concurrently. Its first frontend shard started 163s after workflow
validation finished, versus 3s in the push run. Restricting automatic push checks
to `main` removes this duplicate workload; PR and merge-group checks remain.

The 2026-10-12 benchmark targets 40% lower total CI completion time and at most
3% relative coverage loss per metric. Completed runs passed every workflow gate:

| Revision | Workflow creation to completion |
| --- | --- |
| Control | 8m09s, 8m08s |
| Final candidate | 3m50s |

The final candidate took 230s against a 488.5s control median: 52.9% lower,
including queues, setup, and aggregate jobs. This is one final-candidate trial;
repeated verification remains pending. Both variants restored matching warm
uv, npm, and Next.js caches. The candidate's secret scan passed before CI ended.
Dependency locks did not change, so the dependency-audit workflow was not triggered.

Runner duration rose from a 1,538s control median to 2,384s, or 55.0%.
Per-job minutes rounded upward increased from a median 31 to 50; this is a
usage estimate, not an invoice. The speedup trades runner usage for shorter waits.

Two warmups and superseded candidates are excluded. One candidate failed an
obsolete synthetic timing assertion; its replacement checks concurrency directly.
Another hit ECR image-pull throttling. Both database jobs now restore the pinned
image from the Actions cache, keyed by its digest. On a miss they make up to
three pull attempts with bounded delays, fail on exhaustion, and save the tarball
for later runs. Health checks remain mandatory. Earlier successful revisions are not pooled with the final result.

Every original test case remains. Backend relative coverage loss was 0.00944%
for lines and 0.03075% for branches. Frontend metrics were identical; tenancy
coverage increased. The coverage snapshot precedes only the shell retry repair
and its isolated executable test; application source and suite partitioning match.
Coverage instrumentation emitted SQLite resource warnings in both local variants;
the final hosted candidate passed the unchanged strict warning gate.

Runtime versions follow [Mise](../mise.toml). Python and npm installs use the
committed dependency locks. Frontend jobs restore `apps/app/node_modules` from a
cache keyed by the lockfile, runner, Node, and npm versions, and run `npm ci`
only on a miss. `api-ci` jobs that sync Python dependencies restore the uv cache
under the `sync` key suffix, so it holds the synced wheels; `dependency-audit` saves
the default key after `uv export`, without them. CI tokens have read-only contents permission. The `api-ci`
`workflow-checks` job also has `actions: read` to read run history with `GITHUB_TOKEN`;
`api-ci` and secret scanning do not persist checkout credentials. CI and scheduled
checks cancel obsolete runs for the same ref. Every `api-ci` job has a timeout.

## Runners

Every workflow job uses a GitHub-hosted runner. The ARM canary and staging
deploy job use `ubuntu-24.04-arm`. Other jobs use `ubuntu-latest`.

## Other workflows

- [Secret scanning](workflows/secret-scan.yml): scans full Git history with redacted
  output on PRs, merge groups, pushes to `main`, and manual runs.
- [Dependency audit](workflows/dependency-audit.yml): runs on dependency changes,
  weekly, or manually. Python includes development dependencies. npm audits
  production dependencies and gates moderate or higher advisories across all dependencies.
- [Retired console routes](workflows/instant-navigation.yml) and
  [accessibility](workflows/samples-a11y.yml): weekly or manual checks.
- [ARM canary](workflows/arm-canary.yml): manually builds API and frontend images
  on a native ARM runner.
- [Release Please](workflows/release-please.yml): on each `main` push, maintains
  the release pull request with the next version and the CHANGELOG entry.
  `.release-please-manifest.json` carries the release version; package versions
  stay at `0.1.0`. On merge it creates the GitHub release and the tag
  `ai-ready-workforce-vX.Y.Z`. It can open the pull request only when "Allow
  GitHub Actions to create and approve pull requests" is on or a
  `RELEASE_PLEASE_TOKEN` secret exists; with the workflow token, `pull_request`
  CI on the release PR waits for approval by a user with write access.
- [Release tag](workflows/release-tag.yml): a push of a `vX.Y.Z` tag dispatches
  `deploy-staging.yml` on `main` with `revision=<tag>` and `confirmation=deploy-staging`.
- [Staging deployment](workflows/deploy-staging.yml): dispatch-only. `revision`
  is a full commit sha on `main` or a signed `vX.Y.Z` tag. A sha requires `main`
  ancestry. A tag also requires an annotated, GitHub-verified signature, an
  allowlisted tagger email, and a version equal to the manifest at that commit.
  Successful push-event CI and secret scanning must cover that release commit,
  including a release metadata-only merge,
  before cloud authentication; a PR or manual CI run does not replace that
  evidence. Reruns and schema changes dispatch from `main` with the same
  `revision`; a schema change also needs the applied one-shot's filename in
  `schema_ack`.

## Local workflow validation

From the repository root:

```bash
mise exec -- uv run --frozen --extra dev python -m pytest --noconftest \
  apps/api/tests/test_ci_plan.py \
  apps/api/tests/test_ci_main_plan.py \
  apps/api/tests/test_pytest_shard.py \
  apps/api/tests/test_release_gate_workflow.py \
  apps/api/tests/test_deploy_staging_workflow.py -q
```

These tests exercise planning with real Git changes, execute aggregate gate
scripts against success and failure results, and check deployment prerequisites.
They do not require PostgreSQL or replace the application suites.

With [actionlint 1.7.12](https://github.com/rhysd/actionlint/releases/tag/v1.7.12)
installed, run the same workflow checks as CI:

```bash
actionlint -color -shellcheck= -pyflakes=
```

ShellCheck and Pyflakes integrations are disabled in this command. Local checks
do not establish that a workflow has run successfully on GitHub.

## References

- [GitHub workflow triggers](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow): path filters and required checks.
- [GitHub workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows): pull requests and merge groups.
