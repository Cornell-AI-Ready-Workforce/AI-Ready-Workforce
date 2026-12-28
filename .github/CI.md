# Continuous integration

## Events and required checks

[The planner](../apps/api/scripts/plan_ci.py) owns the document, release, and backend/frontend input lists.
Owner decision L345 requires the full backend suite for every platform PR.
Import graphs cannot account for shared fixtures, source scans, or string patch targets.
Frontend tests also run in full or skip; they never use `vitest related`.

After publishing these workflows and verifying their first runs, configure
repository rules to require `CI` and `gitleaks`. These files do not configure repository
rules or enable a merge queue. Avoid requiring workflows with path filters or
weekly schedules: they do not produce a check on every pull request.

## Job dependencies

The `plan` job only plans, because every test job waits for it. `workflow-checks` lints the
workflows and runs the file-size and repository rules beside the tests.

GitHub runs at most 20 jobs at once for this account. More jobs wait for a free runner, and the last
one to start sets the total time. A full run therefore has 19 jobs after the plan: 11 backend shards,
two tenancy jobs, and one each for scoring, frontend tests, the frontend build, backend checks,
workflow checks and release smoke. Count the jobs before you add one. On `main`, the secret scan,
Release Please and the two dependency audits use the same limit.

Frontend static checks stay in `frontend-build` so skipping tests cannot omit these gates.
Frontend tests and the build remain independent; neither waits for the other.
`CI` checks every job directly, so no intermediate gate job waits for a runner.

Each tenancy job [runs four of the eight shards](scripts/run-tenancy-shards.sh) as separate
processes. Each process has its own PostgreSQL container because the runtime role is
cluster-wide. They run without xdist. A local [composite action](actions/start-postgres/action.yml)
[starts the pinned image](scripts/start-postgres.sh) in the background while the job installs Python.
It polls TCP readiness once per second, for up to 90 attempts.
The temporary Unix-socket bootstrap server cannot pass this check. A
[wait step](scripts/wait-postgres.sh) before the first use returns its exit code. Each shard migrates a fresh database and
retains the forced-RLS and cross-tenant negative tests. Backend fixtures use the
migrated schema directly; they no longer repeat ORM schema creation before each API test.

[The shard plugin](../apps/api/scripts/pytest_shard.py) assigns each test file to one shard
by recorded duration. A shard can import files that another shard collects.
Only xdist workers move recorded slow cases toward the front of the test order.
A new file gets the mean time until `update_ci_test_durations.py RUN_ID` records it.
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
image from the Actions cache, keyed by the script that pins its digest. On a miss they make up to
three pull attempts with bounded delays, fail on exhaustion, and save the tarball
for later runs. Health checks remain mandatory. Earlier successful revisions are not pooled with the final result.

Every original test case remains. Backend relative coverage loss was 0.00944%
for lines and 0.03075% for branches. Frontend metrics were identical; tenancy
coverage increased. The coverage snapshot precedes only the shell retry repair
and its isolated executable test; application source and suite partitioning match.
Coverage instrumentation emitted SQLite resource warnings in both local variants;
the final hosted candidate passed the unchanged strict warning gate.

## Other workflows

- [Release Please](workflows/release-please.yml): on each `main` push, maintains
  the release pull request with the next version and the CHANGELOG entry.
  `.release-please-manifest.json` carries the release version; package versions
  stay at `0.1.0`. On merge it creates the GitHub release and the tag
  `ai-ready-workforce-vX.Y.Z`. It can open the pull request only when "Allow
  GitHub Actions to create and approve pull requests" is on or a
  `RELEASE_PLEASE_TOKEN` secret exists; with the workflow token, `pull_request`
  CI on the release PR waits for approval by a user with write access.

## Local workflow validation

From the repository root:

```bash
mise exec -- uv run --frozen --extra dev python -m pytest --noconftest \
  apps/api/tests/test_ci_plan.py \
  apps/api/tests/test_ci_main_plan.py \
  apps/api/tests/test_pytest_shard.py \
  apps/api/tests/test_ci_database_jobs.py \
  apps/api/tests/test_release_gate_workflow.py \
  apps/api/tests/test_deploy_staging_workflow.py -q
```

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
