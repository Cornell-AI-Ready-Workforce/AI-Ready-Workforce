# Orphan job attempts (no schema change)

Last verified: 2026-12-25

`orphan-job-attempts.sql` closes each `job_attempts` row that is still
`running` while its `job_runs` row is `completed` or `failed_permanent`.
It requires `20261110_0003_assignment_modes`,
`20261111_0001_judge_checkpoints`, `20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes`, `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. It does not change `alembic_version`.

## Cause

Before attempt fencing closed superseded attempts, a claim after lease expiry added a new
attempt and left the earlier attempt `running`. The superseded worker's
terminal write failed the attempt check, so it did not close its attempt
row. The new attempt then ended the job. Claims and shutdown releases now
close earlier `running` attempts
([jobs](../../../architecture/jobs.md) § Leases and ownership).

## Change

Each orphan attempt gets the values that a claim writes to an earlier
attempt that lost its lease (`interrupt_lost_attempts` in
`apps/api/app/services/job_lifecycle.py`):

| Column | Value |
| --- | --- |
| `status` | `interrupted` |
| `error_code` | `lease_expired` |
| `completed_at` | `now()`: the repair time, not the reclaim time |

One shared timestamp marks the repaired rows; the operator export shows it.
`error_detail`, `started_at` and `attempt_no` do not change. The file changes
no `job_runs` row and no attempt of a `pending`, `running` or `retrying` job.
A shutdown release does not count a `lease_expired` attempt for its refund,
so a later requeue and release of these jobs keeps its retry limit.

The file reads tenant by tenant under forced row level security, as
`lifecycle-census-read.sql` does. It does not lift
`FORCE ROW LEVEL SECURITY`. The tenants are the rows of `organizations`,
`tenant_public_profiles` and `job_dispatch_summary`, and the bound migration
tenant. Each job insert adds its tenant to `job_dispatch_summary`.

## Locks

One transaction, with a 5-second lock timeout and a 60-second statement
timeout.

- `FOR SHARE` on each `completed` or `failed_permanent` job that holds a
  `running` attempt, until the commit.
- Row locks on the attempts that change, until the commit.

Only attempts of the jobs that the `FOR SHARE` statement locked change. A job
that ends after that statement keeps its `running` attempt; a second run
closes it.

Claims select only `pending`, `retrying` and lease-expired `running` jobs,
so no claim waits. An operator requeue or a timebox sweep reuse of a locked
job waits for the commit. If a lock wait passes 5 seconds, the run fails and
changes nothing; run it again. The worker can keep its current count.

## Run

Before the run, check that the database is at a revision listed above.
The script refuses any other revision before it changes anything.

Run it after the roll of the release that contains this file:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-orphan-job-attempts <sha>
```

The task log gives three NOTICE lines with counts only, then the OK line:

```text
schema-one-shot: NOTICE orphan-job-attempts: before: running attempts by job status: completed <a>, failed_permanent <b>, pending <c>, retrying <d>, running <e>; other 0
schema-one-shot: NOTICE orphan-job-attempts: running -> interrupted (error_code lease_expired): <n> attempts on <j> jobs; job completed <nc>, job failed_permanent <nf>; below the job attempt_count <x>, at or above it <y>
schema-one-shot: NOTICE orphan-job-attempts: after: running attempts on completed or failed_permanent jobs <r> in the <t> registered tenants
schema-one-shot: OK file=orphan-job-attempts.sql sha256=<sha256>
```

- `<a> + <b>`: `running` attempts on finished jobs before the update.
- `<n>`: closed attempts, on the jobs that the `FOR SHARE` statement locked.
- `<r>`: `running` attempts on finished jobs after the update.

Usually `<n>` equals `<a> + <b>` and `<r>` is 0. A job that ends during the
run can make `<n>` smaller than `<a> + <b>` and `<r>` larger than 0. The
release session compares `<n>` with the census count from the same tenant
sources: 15 on 14 jobs on 2026-11-11. The count on the day can differ.
"Below the job attempt_count" counts attempts that a later claim
superseded.

Run the file a second time to verify. The second run changes nothing. Its
first line shows `completed 0, failed_permanent 0`, and its last line ends
in `; nothing to change`. If a job ended during the first run, the second
run closes its attempt and the third run changes nothing.

## Refusals

The file refuses and changes nothing in these cases. The `before:` line
prints only before the two count refusals.

- A `running` attempt belongs to a job whose status is not one of the five
  `JobRunStatus` values: `<n> running attempts belong to jobs with a status outside completed, failed_permanent, pending, retrying, running; nothing changed`.
- The counts do not reconcile: `closed <n> of <m>; <k> still running on locked jobs; nothing changed`.
- `alembic_version` is not one of the four accepted revisions. No NOTICE
  line prints.
- Any other database error, such as the lock timeout, the statement
  timeout or a cancel. The task log holds one fixed line with the SQLSTATE
  and no row content. A failure before the first NOTICE prints no NOTICE
  line. A later failure can leave earlier NOTICE lines in the log; nothing
  is committed.

```text
schema-one-shot: FAIL (orphan-job-attempts: failed: SQLSTATE 55P03 lock_not_available; nothing changed
CONTEXT:  PL/pgSQL function inline_code_block line <n> at RAISE)
```

The condition name is `lock_not_available`, `query_canceled` or
`deadlock_detected`, else `other`.

On a refusal, stop. Bring the task log lines to the owner. Do not edit job
rows by hand.

## Reverse

None. A `running` attempt on a finished job has no worker, and no code reads
it as a live claim.

## Limits

- A tenant in none of the four sources is not reached and not counted. The
  `after:` line counts only the registered tenants.
- An isolated data plane runs this file only when an operator applies it
  there; `migrate_all_isolated.py` does not run it.

The attempt index does not prevent one running attempt on a final job.
The repair can still close that attempt on the new revisions.
