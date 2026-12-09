# Job attempt uniqueness

Run the [census](job-session-census-read.md). A nonzero
`duplicate_attempt_numbers` or `jobs_with_multiple_running_attempts` stops the
attempt rules. Bring those counts to the owner. Do not renumber or delete
attempts without the owner's decision. Score runs use the attempt number in a
unique key, and score publication checks that number against the job counter.
Status installation and validation can proceed once the status checks are clear.
Dispatch does not use the indexes, but its one-shot requires
`20261209_0002_job_attempt_rules`. Dispatch and the roll must wait.

A nonzero `jobs_with_stale_attempt_count` blocks both builds. It counts jobs
whose counter is below a stored `job_attempts.attempt_no`. A nonzero
`jobs_with_stale_score_attempt_count_only` needs the same repair but does not
block a build. Those jobs are below a stored `score_runs.job_attempt` only.

Use `schema-one-shot-job-attempt-counter-repair` to repair either group. The
migration task binds each tenant under forced row-level security and raises
only non-running jobs' counters to the highest number in `job_attempts.attempt_no`
or `score_runs.job_attempt`. It raises `max_attempts` by the same amount, so
`max_attempts - attempt_count` stays unchanged. It does not change attempt or
score-run rows. It prints repaired and stale-running counts only. A second run
does not change repaired jobs again. If any stale running job remains, rerun
the repair after it leaves running status, then rerun the census. Do not lower
counters to reverse this repair.

Do not install the indexes while any API or worker image that resets counters
still runs. The base commit `aed945274` and the last reviewed live image
`b003a41d2` both use the stored maximum on requeue
(`apps/api/app/services/job_lifecycle.py:101–112`). Check the source SHA of every
running API and worker image against the deployed task definitions. For each
SHA, run this read-only Git command and confirm requeue takes the maximum of
the current count, stored attempts and score-run attempts:

```sh
git show '<image-sha>:apps/api/app/services/job_lifecycle.py' | sed -n '/Older requeues/,/default_retry_budget/p'
```

If the command shows no match, inspect the full function at that SHA. Do not
start a build until every running image passes this check.

After status validation and once the census shows no build blockers, run these stages in order:

1. `schema-one-shot-job-attempt-index-number`
2. `schema-one-shot-job-attempt-index-running`
3. `schema-one-shot-job-attempt-rules`

The runner runs `job-attempt-index-preflight.sql` before each CREATE. The
preflight, final step and Alembic guard check counters against `job_attempts`
only. Run each build through the release runner. The bare files contain only
the concurrent CREATE, which cannot run in a transaction. The last step
requires both valid, ready unique indexes on job attempts before advancing
the revision.

| Statement | PostgreSQL lock and effect |
| --- | --- |
| Version, counter and validity reads | ACCESS SHARE. Ordinary reads and writes continue. |
| Counter repair | ROW EXCLUSIVE on job runs and row locks on jobs it repairs. Claims or updates of those jobs can wait until commit. Read locks on job attempts and score runs do not block ordinary writes. |
| Each CREATE UNIQUE INDEX CONCURRENTLY | SHARE UPDATE EXCLUSIVE on job attempts. Ordinary reads and writes continue. The build may wait for existing writer transactions and old snapshots, and it conflicts with other concurrent builds and schema work on that table. |
| Each DROP INDEX CONCURRENTLY | SHARE UPDATE EXCLUSIVE on job attempts. Ordinary reads and writes continue. It waits for conflicting transactions. |
| Revision update | ROW EXCLUSIVE on `alembic_version` and a lock on its row. Competing changes to the row wait. |

Use a quiet window and run one build at a time. Do not overlap a long read
such as the unit-pin census, which can run for 300 seconds. A transaction
anywhere in this database can block a build if it holds a snapshot older than
the second scan. Before each scan, a writer on job attempts can also block it.
If a blocking transaction keeps the build waiting for 5 seconds, the build
fails with a lock timeout. A failure after the index is registered leaves an
invalid index. Run `job-attempt-index-drop-invalid.sql` before retrying.
The runner also limits each build to 60 seconds. The preflight, repair, drops
and final step use the same 5-second lock and 60-second statement limits.
The census prints `job_attempts_total` for a rehearsal-scale estimate of scan
time and I/O.

An invalid unique index can still check new writes once the second scan has
started. If a build is still running, use
`schema-one-shot-job-attempt-index-cancel` and wait for it to stop. The cancel
stage signals only the two builds in this database and prints its cancellation
count. A stopped runner can leave the server building the index to completion.

Run `schema-one-shot-job-attempt-index-drop-invalid` after the builds stop.
It removes only invalid indexes and refuses an active build. Fix the cause
and rerun the census. Before retrying a build, run
`schema-one-shot-job-attempt-rules` to check validity. If it succeeds, both
indexes are valid and the revision has advanced. Do not rebuild either.
If it reports a missing or invalid index after cleanup, check that the named
index is missing and retry only its build. Use the same validity check again
before any further retry. The number build creates
`uq_job_attempts_tenant_job_number` and the running build creates
`uq_job_attempts_one_running`.

To abort after one build or to reverse the completed attempt step, use
`schema-one-shot-job-attempt-rules-reverse`. It refuses active builds and
drops the two indexes with separate concurrent statements. It restores
the status-check revision after the drops. If the head has moved to the
dispatch revision, reverse dispatch first.

[PostgreSQL CREATE INDEX](https://www.postgresql.org/docs/18/sql-createindex.html)
[PostgreSQL DROP INDEX](https://www.postgresql.org/docs/18/sql-dropindex.html)
