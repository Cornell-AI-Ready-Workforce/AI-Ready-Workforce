# Duplicate job attempt repair

**Run it only with the owner's approval.** The owner approved one production
run on 16 Dec 2026 (L753). It permanently changes
historical attempt numbers and raises job counters. It keeps every row.
It does not change score runs, scores, sessions, reports or checkpoints.

## Decision

Run the [census](job-session-census-read.md) and the
[duplicate read](job-attempt-duplicates-read.md) first. Resolve any coverage
gap. The repair covers every duplicate group visible through the same registry
under forced row-level security. It cannot check unregistered tenants.
The aggregate counts alone cannot confirm which attempt created each score run.

- Every affected job must be `completed`. Any other job status or any running
  attempt on an affected job blocks the whole batch, even if that attempt
  number occurs once.
- With a score run for the same tenant, job and attempt number, exactly one
  row must contain the run's `created_at` between `started_at` and
  `completed_at`, inclusive. That row keeps the number. A missing end,
  reversed interval, no match or multiple matches makes the group ambiguous.
  The [worker](../../../apps/api/app/services/job_claim.py) records the start
  before [score setup](../../../apps/api/app/services/score_job_setup.py)
  creates the run. A later failure can follow creation. Status alone cannot
  identify the attempt.
- Without a matching run, the earliest start keeps the number. The row's
  primary key breaks ties. No row is deleted, even for exact copies.
- For each job, order all other rows by start time, then primary key. Assign
  consecutive numbers above the largest of the job counter, all stored attempt
  numbers and all score-run attempt numbers on the job. This preserves gaps
  and prevents a new number from matching a previously unlinked score run.
- Only `job_attempts.attempt_no` and `job_runs.attempt_count` change. Each
  counter rises to the new maximum. The original `max_attempts` remains, so
  the counter can exceed it.

Historical numbers no longer give chronological order. Use start times for
that order. New candidate data archives expose the changed numbers and counters.
Latency counts that distinguish attempt 1 from retries can change.
Existing reports remain linked by score-run ID.

## Execution after approval

Use the reviewed release SHA at the query indexes revision
(`20261202_0001_query_indexes`) or the status checks revision
(`20261209_0001_job_status_checks`). Run before either
[attempt index build](job-attempt-rules.md).

No service stop is needed. [Workers](../../../apps/api/app/services/job_claim.py)
cannot claim completed jobs. The [requeue path](../../../apps/api/app/services/job_lifecycle.py)
accepts only permanently failed jobs, which the repair excludes.

Record the UTC start time before running the command. Proceed only after
confirming that the point-in-time restore range for RDS automated backups
includes that time.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-job-attempt-duplicates-repair <sha>
```

One repeatable-read transaction binds each tenant from organizations, public
profiles, dispatch summaries and the isolated migration tenant setting. It
locks affected jobs with `FOR UPDATE`, then locks all their attempts the same
way. The row locks last until transaction end. These reads take ROW SHARE on
both tables. Updates take ROW EXCLUSIVE on both. Ordinary reads continue.
Conflicting writes and row locks wait. The version, registry and score-run
reads take ACCESS SHARE. No score-run row is locked. The lock timeout is
5 seconds and the statement timeout is 60 seconds.

The repair checks all tenants before writing. SQLSTATE `JAD01` reports
`ineligible_groups`, `ambiguous_groups` on eligible jobs and total
`groups_left`. Any refusal rolls back the whole batch. Other database errors
report only the SQLSTATE. Stop on failure and bring the counts to the owner.
Do not guess a keeper.

## Verification and recovery

Require runner success. Check `groups_repaired` against the duplicate read,
`rows_renumbered` against rows minus groups, and `jobs_touched` and
`counters_raised` against affected jobs. Both `groups_left` and
`ambiguous_groups` must be zero. A repeat with no new duplicates prints
zero for all six counts.

Repeat the census and duplicate read. Require `duplicate_attempt_numbers 0`
and `duplicate_groups 0`. Check all other [attempt rules](job-attempt-rules.md)
prerequisites before building. The repair does not advance the revision.

There is no reverse. The repair retains no mapping of previous numbers or
counter values. Restoring them requires a pre-repair backup and an owner
decision. Reconstructing them from timestamps can break score-run links.
