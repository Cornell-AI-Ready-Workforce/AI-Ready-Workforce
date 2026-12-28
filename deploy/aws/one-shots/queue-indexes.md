# Queue metrics indexes

Last verified: 2026-12-28

Start at `20261218_0001_result_per_run` after the unique score result index.
Run each build separately outside a transaction on the shared database.
Both builds allow writes and can wait for open transactions. Each checks
the exact starting revision in a separate command before it starts.

1. `queue-indexes-failures.sql` indexes running jobs and permanent failures.
2. `queue-indexes-completed.sql` indexes completed jobs by tenant, completion
   time and update time.
3. `queue-indexes.sql` verifies the table, validity, key order, included
   columns and predicate of each index against temporary reference indexes.
   It requires permission to create temporary tables and advances to
   `20261225_0001_queue_indexes`.

After an interruption, stop new builds. Run `queue-indexes-cancel.sql` and wait
for active builds to stop. Run `queue-indexes-drop-invalid.sql`, rebuild only
missing indexes and repeat the check. At the new revision, `queue-indexes-reverse.sql`
drops the two indexes concurrently and restores the previous revision.
Both drop scripts refuse to start if either name belongs to another table.
Use the release runner or `psql -X -v ON_ERROR_STOP=1 -f <file>` for each
script. Keep the included SQL files in the same directory. Each drop commits separately.
If a drop stops, rerun the same script before starting another release.

Drain writes before migrating an isolated database with `migrate_all_isolated.py`.
Alembic builds both indexes in one transaction and blocks writes to `job_runs`
until commit.
