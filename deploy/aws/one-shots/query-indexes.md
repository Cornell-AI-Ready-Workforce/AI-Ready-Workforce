# Query indexes

Last verified: 2026-12-02

Start at `20261113_0001_call_metrics`. Run the files below in order with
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

If a build fails, run `query-indexes-drop-invalid.sql`, then repeat that build.
The retry drops only invalid indexes from this release. It uses a five-second
lock timeout. After all builds succeed, run step 6. Its commented reverse
drops the five indexes and restores the predecessor revision.

The previous application version reads the same columns. The application
roll can run before or after the indexes. The ordinary Alembic migration
builds the same indexes in one transaction for development and test databases.
