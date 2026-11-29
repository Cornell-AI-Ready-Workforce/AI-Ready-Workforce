# Job idempotency (`20261110_0002_job_idempotency`)

Last verified: 2026-11-10

`job-idempotency.sql` requires `20261110_0001_rubric_writes`. It adds the
unique index `uq_job_runs_idempotency` on `job_runs (idempotency_scope,
idempotency_key)` for rows with a key ([jobs](../../../architecture/jobs.md)
§ Submission), and sets `alembic_version` to `20261110_0002_job_idempotency`.
It runs one transaction with a 5-second lock timeout and a 60-second statement
timeout.

The guard counts, tenant by tenant, the idempotency keys that have more than
one job. While the count is above 0, the file refuses and changes nothing. The
task log line `schema-one-shot: FAIL (uq_job_runs_idempotency refused: <n>
idempotency keys each have more than one job (<m> jobs). Nothing changed.)`
gives the counts. The file deletes and rewrites no rows: duplicates need an
owner decision. The guard counts the tenants with an `organizations` row and,
on an isolated data plane, the tenant that Alembic binds. A duplicate in any
other tenant fails the index build, and nothing changes.

From the count to the commit, the file holds a SHARE lock on `job_runs`. Job
reads continue. Job inserts, claims and lease updates wait. Scale the worker to
1 first, so the lock waits for fewer writers. If the task log names a lock
timeout, run the file again. After the roll, set the worker count with
`scale-worker-<n>`.

Apply it before the roll. The new API inserts with `ON CONFLICT` on this index
and fails without it. The previous images insert without `ON CONFLICT`: when
two of their requests race on one key, the second fails instead of adding a job.

```sh
deploy/aws/release_fast_lane.sh scale-worker-1
deploy/aws/release_fast_lane.sh schema-one-shot-job-idempotency <sha>
```

Through `deploy-staging.yml`, dispatch with `schema_ack=job-idempotency.sql`.
To roll back, roll the API and worker back first, then run the commented reverse.
Isolated data planes do not use this file: `migrate_all_isolated.py` runs the
Alembic migration, which has the same guard. Run it before the roll, because the
new API's `ON CONFLICT` fails on a plane without the index.
