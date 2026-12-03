# Query indexes

Last verified: 2026-12-03 UTC

On the shared database, start at `20261113_0001_call_metrics`. Run the files below in order with
`deploy/aws/release_fast_lane.sh schema-one-shot-<filename without .sql> <sha>`.
Each build runs one CREATE INDEX CONCURRENTLY outside a transaction. Reads
and writes continue. An open transaction can delay a build.

| Step | File | Query |
| ---: | --- | --- |
| 1 | `query-indexes-event-logs.sql` | First trusted session entry for operator counts and the employer dashboard. |
| 2 | `query-indexes-job-runs.sql` | Newest jobs for a tenant. |
| 3 | `query-indexes-llm-call-records.sql` | Model spend for a tenant and date range. |
| 4 | `query-indexes-employee-links.sql` | Employee links for one upload in row order. |
| 5 | `query-indexes-employee-upload-batches.sql` | Link totals for one scenario. |
| 6 | `query-indexes.sql` | Checks all five indexes and advances to `20261202_0001_query_indexes`. |

## Interrupted build

Stopping the ECS task can leave the database backend building the index. Stop dispatching builds for this release. Run `query-indexes-cancel.sql` to request cancellation of active builds for the five named indexes in the current database. Run `query-indexes-drop-invalid.sql` after the builds stop. It refuses while a build is active and requires the predecessor revision.

The retry runs one `DROP INDEX CONCURRENTLY IF EXISTS` per invalid index. Each drop commits separately and can wait for an open transaction while reads and writes continue. Valid indexes stay in place. Repeat the build for each missing index, then run step 6.

## Reverse

At `20261202_0001_query_indexes`, run `query-indexes-reverse.sql` through the same release runner. It drops each remaining release index concurrently, including an invalid index, and restores `20261113_0001_call_metrics` after the last drop succeeds. If interrupted, rerun the reverse. Completed drops stay committed. Keep other build and release steps idle during recovery or reversal.

## Isolated data planes

Schedule a write pause for each isolated tenant. Drain its API and worker writes before running `uv run python apps/api/scripts/migrate_all_isolated.py --tenant-id <tenant-id>`. The script binds that tenant and runs `alembic upgrade head` on its registered database. Alembic builds the indexes on `event_logs`, `job_runs`, `llm_call_records`, `employee_links` and `employee_upload_batches` in one transaction. A build blocks writes on its table and holds the lock until commit. Check that the tenant reports `migrated` before resuming writes.
