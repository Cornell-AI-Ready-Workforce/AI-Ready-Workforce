# Job and session status checks

Run the [census](job-session-census-read.md). Any unrecognized stored status in
sessions, job runs or job attempts blocks installation. The install also counts
invalid rows under forced row-level security before its first ALTER and refuses
with counts only. NOT VALID does not exempt old rows from later updates. Even an
update to an unrelated column fails while an old row still has an invalid status.
The guard uses the census tenant registry and cannot see rows outside it.
Validation checks the whole table and is the backstop for an invalid row
outside the registry.

After `query-indexes.sql`, run these stages in order:

1. `schema-one-shot-job-status-checks` installs the checks without validating.
2. `schema-one-shot-job-status-validate` validates and advances the revision.

| Statement | PostgreSQL lock and effect |
| --- | --- |
| Version guards and invalid-row preflight | ACCESS SHARE. Ordinary reads and writes continue. The preflight uses 5-second lock and 60-second statement timeouts. |
| Each ADD CONSTRAINT NOT VALID | ACCESS EXCLUSIVE on one table. A queued request can block new readers and writers. Each ALTER has a 5-second lock and statement timeout in its own transaction. No table stays locked while the next ALTER waits. |
| Each VALIDATE CONSTRAINT | SHARE UPDATE EXCLUSIVE through the validation commit. Ordinary reads and writes continue. Validation can wait on vacuum, other validation or schema changes. |
| Revision update | ROW EXCLUSIVE on `alembic_version` and a lock on its row. Competing writes to that row wait. |

Each install transaction runs a version guard and one metadata-only ALTER.
Each statement stops at 5 seconds, so the guard and ALTER together have
up to 10 seconds of statement time per table. Only the ALTER can queue
traffic to that table. The validation stage uses a 5-second lock wait
and 60 seconds per statement.

If install fails after an earlier table committed, run
`schema-one-shot-job-status-reverse` before retrying install. It drops any
installed checks from the predecessor, one table per transaction with the
same timeouts and exclusive locks. If validation fails, immediately repair
the rows and rerun validation, or run the reverse to drop the checks. Do not
leave invalid rows unable to accept writes. The reverse also accepts the
validated revision and restores the query-indexes revision after all drops.
Reverse the later job migrations first if the database has advanced beyond
status validation.

Local Alembic retains the hot JSON migration pattern. It installs and validates
in one transaction. Use the two one-shots for the live rollout.
[PostgreSQL ALTER TABLE](https://www.postgresql.org/docs/18/sql-altertable.html)
