# Judge checkpoints (`20261111_0001_judge_checkpoints`)

Last verified: 2026-11-11

`judge-checkpoints.sql` requires exactly one head: `20261110_0003_assignment_modes`.
It adds private per-dimension checkpoints and durable source provenance on score runs.
The checkpoint table uses forced tenant RLS, tenant-composite foreign keys, and runtime DML grants.
The schema, indexes, constraints, policies, and grants match Alembic in the PostgreSQL parity test.

The file runs one transaction with a 5-second lock timeout and a 60-second statement timeout.
A wrong, missing, or multiple head refuses before DDL. Version advancement commits with the schema.
A timeout rolls back the transaction. Resolve contention before retrying.

Apply assignment modes first, then this one-shot before rolling API and worker:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-judge-checkpoints <release-sha>
```

For `deploy-staging.yml`, set `schema_ack=judge-checkpoints.sql`.
Isolated data planes use `migrate_all_isolated.py` and the Alembic migration with its tenant binding.
Older images can leave the additive checkpoint schema unused. Keep the schema during an image rollback.


Pre-B3 rows retain SQL NULL in the new provenance column.
A job with only that legacy history and no checkpoint rows starts its first post-upgrade evidence snapshot before model calls.
Later retries retain that anchor, including after an attempt with zero checkpoints.
This does not recover the unknown pre-upgrade snapshot.
JSON null, malformed or conflicting metadata, and checkpoints without a known boundary refuse without deleting saved dimensions.

Drain old worker claims before enabling checkpoint-aware workers.
During rollback, drain checkpoint-aware claims before old workers resume; keep modern-anchored jobs away from old images.
An old-image attempt after a modern anchor creates missing metadata that the new image refuses rather than resets.
Existing status/owner/attempt fencing still governs claims; this release adds no mixed-image compatibility layer.
The additive schema can remain during rollback, but retaining it alone does not make mixed job histories safe.
