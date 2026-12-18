# Tryout keys (`20261217_0001_tryout_keys`)

Last verified: 2026-12-17

`tryout-keys.sql` requires exactly one head: `20261209_0003_dispatch_summary`.
It adds the nullable `scenario_assignments.tryout_key` column (`VARCHAR(64)`) and the partial unique index
`uq_active_tryout_key` on `(tenant_id, tryout_key)` where `removed_at IS NULL AND tryout_key IS NOT NULL`.
Then it advances `alembic_version` to `20261217_0001_tryout_keys`.
The existing table-level forced RLS, policy and grants cover the new column.
The schema matches Alembic in the PostgreSQL parity test.

The file runs one transaction with a 5-second lock timeout and a 60-second statement timeout.
A wrong, missing or multiple head refuses before DDL. A timeout rolls back the entire operation; retry after resolving contention.

| Statement | PostgreSQL lock and effect |
| --- | --- |
| Version guard | ACCESS SHARE on `alembic_version`. |
| `ADD COLUMN` | ACCESS EXCLUSIVE on `scenario_assignments` until commit. Metadata only: no default, no table rewrite. Reads and writes of assignments wait until commit. |
| `CREATE UNIQUE INDEX` | Runs under the lock above. Scans `scenario_assignments` once. The predicate matches no row, because every `tryout_key` is NULL, so the index starts empty. |
| Revision update | ROW EXCLUSIVE on `alembic_version` and a row lock. |

The index is built in the transaction, not with `CREATE INDEX CONCURRENTLY`.
`scenario_assignments` holds one row for each organization scenario assignment. The scan takes milliseconds.
A concurrent build would need a separate file, an invalid-index recovery path and a second revision step.
That gives no benefit on a table this small.

Apply the one-shot after `register` and before rolling the API:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-tryout-keys <release-sha>
```

For `deploy-staging.yml`, set `schema_ack=tryout-keys.sql`.
The previous API and worker images do not select or write `tryout_key`. They keep working on the additive schema.
The new API image selects `tryout_key` on every assignment read, so it fails without this one-shot.
Isolated data planes use `migrate_all_isolated.py` and the Alembic migration.

## Reverse

For image rollback, roll the app back before the API. Keep the additive schema.
Reverse the schema only when the release is abandoned:

1. Run `aiw_ops tryout list`. For each keyed entry, run `aiw_ops tryout remove <key> --yes` on the new API.
2. Restore the previous API image.
3. Run `deploy/aws/release_fast_lane.sh schema-one-shot-tryout-keys-reverse <sha>`.

`tryout-keys-reverse.sql` requires exactly `20261217_0001_tryout_keys`. It uses the same timeouts.
It takes ACCESS EXCLUSIVE on `scenario_assignments` first, the lock `DROP COLUMN` needs, so no key can be set after the count. Assignment reads and writes wait until commit.
Then it counts active assignments with a key, organization by organization, through `app.current_tenant_id`.
A count above 0 refuses. A removed assignment keeps an inert key, and the reverse drops that key with the column.
On success it drops `uq_active_tryout_key` and the column and returns the head to `20261209_0003_dispatch_summary`
in the same commit.
