# Assignment modes (`20261110_0003_assignment_modes`)

Last verified: 2026-11-11

`assignment-modes.sql` requires exactly one head: `20261110_0002_job_idempotency`.
It adds the pinned assignment default, the mode check, and `scenario_copies` with forced tenant RLS.
It backfills the earliest assignment for each tenant/family pair, preserving its version, actor and timestamp.
Each organization is selected through `app.current_tenant_id`, including when the table owner cannot bypass RLS.
The one-shot grants runtime DML and advances `alembic_version` to `20261110_0003_assignment_modes`.
The schema, policies, grants and backfill match Alembic in the PostgreSQL parity test.

The file runs one transaction with a 5-second lock timeout and a 60-second statement timeout.
A wrong, missing or multiple head refuses before DDL. A timeout rolls back the entire operation; retry after resolving contention.
Assignment writes wait on the DDL locks until commit. Existing images continue using pinned assignments on the additive schema.

Do not assign or import between the one-shot and the API roll.

Apply the one-shot before rolling API and worker, then roll app:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-assignment-modes <release-sha>
```

For `deploy-staging.yml`, set `schema_ack=assignment-modes.sql`.
Isolated data planes use `migrate_all_isolated.py` and the Alembic migration with its tenant binding.

For image rollback, roll app back before API and worker. Keep the additive schema.
Alembic downgrade permits only pinned assignments and exactly reproducible backfill provenance.
An adoption, follow-latest move or other non-backfill copy refuses downgrade; do not delete provenance to bypass the guard.

## Tryout rollout

Follow the [seven-step order](../../../architecture/organization-portal.md) before the first roll.
Prepare the shared Tryout organization and its entry using the checkout of the
production release. The owner picks its allowed email domain; the orchestrator fills the command value.
Apply `assignment-modes.sql` at step 6, then roll API/worker before app.

The prior API task definition has two retired entry settings. Set `AIW_FAST_LANE_ENV_DEVIATIONS`
to a JSON file containing these first-render drops:

```json
[
  {"service": "api", "name": "AIW_OPEN_ENTRY_TENANT_ID", "action": "drop"},
  {"service": "api", "name": "AIW_OPEN_ENTRY_RUN_ID", "action": "drop"}
]
```

Without both declarations, render refuses the unexpected settings. No worker drop is needed.
Set `AIW_OPEN_ENTRY_ORG_SLUG=tryout` in the deployment settings for this installation.
Omit the declarations after the first roll removes the old pair.
Rendering details are in [the deployment guide](../README.md#day-two-service-releases).
