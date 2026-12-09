# Dispatch summary lock order

Apply `job-dispatch-summary-lock.sql` after `job-attempt-rules.sql` and before
rolling the API and worker. Both transactions must finish.

| Transaction and statement | PostgreSQL lock and effect |
| --- | --- |
| Both version guards | ACCESS SHARE on `alembic_version`. Does not block ordinary reads or writes. |
| First, LOCK TABLE and CREATE OR REPLACE FUNCTION | SHARE ROW EXCLUSIVE on `job_runs` fences writers that could still execute the old function. It permits reads and blocks job writes until the function replacement commits. The replacement changes catalog metadata only and does not scan jobs. |
| Second, summary repair | ROW SHARE then ROW EXCLUSIVE on `job_dispatch_summary`. Takes FOR NO KEY UPDATE on each existing summary row before reading its jobs under ACCESS SHARE. Reads continue. Only writers for a locked summary row wait until commit. |
| Second, revision update | ROW EXCLUSIVE on `alembic_version` and a row lock. It blocks competing changes to the revision row. |

Both transactions set a 5-second lock timeout and a 60-second timeout per
statement. The repair recomputes counts and extrema for each existing tenant
summary under forced row-level security. The new trigger maintains rows created
after the repair's tenant list starts. No service pause is required. If the
repair fails, the new function stays installed and the revision does not
advance. For SQLSTATE `40P01` (deadlock) or `55P03` (lock timeout), let the
lock contention clear and rerun the file. The revision moves only after the
repair succeeds. For other failures, correct the cause and rerun.
To reverse, first restore the earlier API and worker images that handle a
NULL lease extremum. Then run `schema-one-shot-job-dispatch-summary-reverse`.
It accepts the dispatch revision or its immediate predecessor after a partial
run. It uses the same SHARE ROW EXCLUSIVE writer fence and timeouts, restores
the old function, and returns the head to attempt rules in the same commit.
It does not restore stale summary values.
[PostgreSQL locks](https://www.postgresql.org/docs/18/explicit-locking.html)
