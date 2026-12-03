# Query indexes

Last verified: 2026-12-02

Two indexes bound tenant-wide reads. `ix_event_logs_session_started` serves the
first `session_started` time per session in the operator organization reads and
the employer dashboard. `ix_job_runs_tenant_created` serves the newest-first job
list (`GET /v1/jobs`). Apply after `llm-call-metrics.sql`. The previous image
reads the same columns, so the API and worker roll may come before or after.

| File | Requires | Effect |
| --- | --- | --- |
| `query-indexes-event-logs.sql` | none | Builds `ix_event_logs_session_started` with `CREATE INDEX CONCURRENTLY`. Reads and writes continue. The build waits for open transactions on `event_logs` to end. |
| `query-indexes-job-runs.sql` | none | Builds `ix_job_runs_tenant_created` the same way, on `job_runs`. |
| `query-indexes-drop-invalid.sql` | `20261113_0001_call_metrics` | Drops each of the two indexes that a failed or canceled build left INVALID, under a 5-second lock timeout. A valid index stays. |
| `query-indexes.sql` | `20261113_0001_call_metrics` | Refuses a missing or INVALID index, then sets `alembic_version` to `20261202_0001_query_indexes`. The commented reverse drops both indexes. |

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-query-indexes-event-logs <sha>
deploy/aws/release_fast_lane.sh schema-one-shot-query-indexes-job-runs <sha>
deploy/aws/release_fast_lane.sh schema-one-shot-query-indexes <sha>
```

If a build fails, run `schema-one-shot-query-indexes-drop-invalid <sha>`, then
that build again. The Alembic migration builds both indexes without
`CONCURRENTLY` for development, test and isolated databases.
