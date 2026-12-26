# Rubric owner backfill

Last verified: 2026-12-25

Production refused `rubric-write-policies.sql`: task families reference
global rubrics (`owner_tenant_id` NULL). Two one-shots give each such rubric
to the one tenant that uses it. Run them in the order in the
[README](README.md): the diagnostic, `scale-worker-1`, the backfill, then
the rubric write policies and the job idempotency stages.

## Diagnostic: `rubric-global-read.sql`

It runs at `20261107_0001_thought_heading`, `20261110_0001_rubric_writes`,
`20261110_0002_job_idempotency`, `20261110_0003_assignment_modes`,
`20261111_0001_judge_checkpoints`, `20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or one of `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. It is one read-only transaction that ends
in `ROLLBACK`, so it changes nothing.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-rubric-global-read <sha>
```

The task log gives these NOTICE lines, in rubric id order:

- `rubric-global-read: rubric <id> version <v>; analytics_score_completions <n>`
- One line for each tenant with a reference:
  `rubric-global-read:   tenant <tenant>: families <family id> <status>/<lifecycle>, ...; sessions <n>; score_runs <n>; memory_entries <n>; memory_chunks <n>; scenario_revisions <n>; jobs open <n>; jobs closed <n>`
- Last: `rubric-global-read: <n> global rubrics; by family: <a> one tenant, <b> several, <c> none; by any reference: <d> one tenant, <e> several, <f> none; registered tenants only; the backfill counts families in every tenant`

"By family" counts the tenants whose task families name the rubric as the
family rubric or as an attempt rubric. Families and open jobs (`pending`,
`running`, `retrying`) load the rubric row at run time. Sessions, score runs,
memory entries, memory chunks, scenario revisions and closed jobs hold frozen
copies or provenance. `analytics_score_completions` has no tenant.

The counts other than families match the rubric id as stored text. An id
stored with JSON escapes is not counted; the platform's JSON serializer does
not escape the letters, digits and hyphens of an id.

The diagnostic shows registered tenants only: `organizations`,
`tenant_public_profiles`, `job_dispatch_summary` and the bound migration
tenant. A read-only transaction cannot lift row level security, so a tenant
in none of these is not shown. The backfill counts families in every tenant.

## Backfill: `rubric-owner-backfill.sql`

It requires `20261107_0001_thought_heading` and does not change
`alembic_version`. For each global rubric, it finds the tenants that use it:

- Task families in every tenant that reference it, as the family rubric or as
  an attempt rubric. These are the references that `rubric-write-policies.sql`
  counts. To see every tenant, the file lifts `FORCE ROW LEVEL SECURITY` on
  `task_families` and sets it again before any write. A refusal or failure
  rolls back both changes.
- Open jobs (`pending`, `running`, `retrying`) whose request names it, in the
  tenants of `organizations`, `job_dispatch_summary` and the bound migration
  tenant.

The file holds a SHARE lock on `job_runs` and an ACCESS EXCLUSIVE lock on
`task_families` until the commit. Job inserts, claims and lease updates wait
for the run. Family reads and writes, and so session starts, also wait. The
lock timeout is 5 seconds. If a lock times out, the run fails and changes
nothing; run it again.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-rubric-owner-backfill <sha>
```

- A rubric with families in one tenant gets that tenant as
  `owner_tenant_id`. No other column or table changes. The task log line is
  `rubric-owner-backfill: rubric <id> -> <tenant>`.
- A rubric with no family and no open job stays global, also when sessions,
  score runs or closed jobs name it.
- The last line is
  `rubric-owner-backfill: <n> rubrics changed, <m> left global`. A second
  run changes nothing and ends in `; nothing to change`.

The one-shot refuses and changes nothing in these cases:

- A rubric has families or open jobs in several tenants:
  `rubric-owner-backfill: rubric <id> has families or open jobs in tenants <a>, <b>`.
- A tenant that uses a rubric is not in `organizations` and is not the bound
  migration tenant:
  `rubric-owner-backfill: rubric <id> has families or open jobs in tenant <t>, which is not in organizations or the bound tenant`.
- The FAIL line for these two cases gives both counts:
  `<a> rubrics in several tenants, <b> tenants outside the inventory`. `<b>`
  counts distinct tenant ids.
- The role does not own `task_families` (`the role does not own task_families`),
  cannot lock every global rubric (`locked <x> of <n>`), or a row does not
  change (`did not change for tenant`).
- `alembic_version` is not `20261107_0001_thought_heading`.

On a refusal, stop the release. Bring the task log lines and the diagnostic
output to the owner. Do not edit rubric or family rows.

After the backfill, the guard in `rubric-write-policies.sql` passes for the
same data. The release continues with the steps in the README. The deploy
gate does not change: the new files are under `deploy/aws/one-shots/`, not
under `apps/api/alembic` or `apps/api/app/models`, so dispatch
`deploy-staging.yml` with `schema_ack=job-idempotency.sql`.

## Reverse

Use the `rubric <id> -> <tenant>` lines from the task log. Under the baseline
policies, a tenant may set the owner of its own rubric to NULL. Ship a new
one-shot with one pair of statements for each line:

```sql
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT set_config('app.current_tenant_id', '<tenant>', true);
UPDATE public.rubrics SET owner_tenant_id = NULL WHERE id = '<id>' AND owner_tenant_id = '<tenant>';
COMMIT;
```

After `rubric-write-policies.sql`, the write policies refuse this update.
Run that file's commented reverse first.

## Limits

- An isolated data plane is not covered. It runs `migrate_all_isolated.py`;
  its rubric migration refuses in the same way while a family references a
  global rubric. Bring that refusal to the owner.
- The backfill refuses a family or open job in a tenant that has no
  `organizations` row and is not the bound migration tenant. Bring that line
  to the owner.
- An open job is found only in a tenant of `organizations`,
  `job_dispatch_summary` or the bound migration tenant.
