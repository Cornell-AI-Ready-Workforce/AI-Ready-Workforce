# Revision format (`20261102_0001_revision_format`)

Last verified: 2026-11-11 (moved from README.md; text unchanged)

Three one-shots add the durable `format` column to
`candidate_workspace_artifact_revisions`
([workspace formats](../../../architecture/workspace-formats.md) § Revision
format column). Each file is one transaction with a 5-second lock timeout and a
60-second statement timeout. Each refuses to run unless `alembic_version` holds
one revision in the Requires column.

| File | Requires | Effect |
| --- | --- | --- |
| `revision-format.sql` | `20261102_0001_scenario_revs` | Adds the nullable column and a `NOT VALID` CHECK, then sets `alembic_version` to `20261102_0001_revision_format`. Metadata only: the brief ACCESS EXCLUSIVE lock scans no rows. |
| `revision-format-backfill.sql` | `20261102_0001_revision_format` or later | Fills at most 5,000 missing formats per run, tenant by tenant, under row locks. Reads and writes continue. |
| `revision-format-validate.sql` | `20261102_0001_revision_format` or later | Refuses while any revision still needs a format, then validates the CHECK under SHARE UPDATE EXCLUSIVE. Reads and writes continue. |

A revision whose content mode names no known format keeps a NULL format; the
API returns `format_unknown` for it, and validate does not count it.

Isolated data planes do not use these files. `migrate_all_isolated.py` runs the
Alembic migration on each plane and binds the plane's tenant, so the backfill
reaches its rows.

## Rollout

Run the release between Connect batches.

1. Scale the worker to 1:

   ```sh
   deploy/aws/release_fast_lane.sh scale-worker-1
   ```

2. Run `build`, `push`, `scan`, `render`, `plan`, `gate`, and `register` for the
   release SHA.
3. Apply `operator-keys-scenario-revisions.sql` first if production has not run
   it. Then add the column before the roll:

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-revision-format <sha>
   ```

4. Run the backfill one or more times. Each run fills at most 5,000 revisions;
   step 6 confirms that none remain.

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-revision-format-backfill <sha>
   ```

5. Roll all three services with `roll <sha>`. Do not use `roll-api-worker` for
   this release: the app reads the `format` and `read_only` fields that only
   the new API sends, and holds the HTML renderers, the output saves and the
   source bridge. New families default to HTML (H34). The older image writes
   NULL formats until the roll completes. Before any HTML session starts,
   confirm the app serves the new build and that an app page response carries
   `Content-Security-Policy: frame-src 'none'` (for example
   `curl -sI https://<app-host>/ | grep -i content-security-policy`).
6. After the roll, run the backfill again, then validate:

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-revision-format-backfill <sha>
   deploy/aws/release_fast_lane.sh schema-one-shot-revision-format-validate <sha>
   ```

   While revisions remain, validate exits nonzero and the stage prints
   `one-shot revision-format-validate failed`. The task log line
   `schema-one-shot: FAIL (revision-format: <n> revisions still need a format; …)`
   gives the count. Run the backfill and validate again until validate succeeds.
7. Set the worker count for the next batch with `scale-worker-<n>`.

Through `deploy-staging.yml`, the schema gate stops this release before any
image is published. Apply `revision-format.sql` first, then dispatch with
`schema_ack=revision-format.sql`. Run step 6 after the roll.

Research exports from the new image use schema `1.7` (raw revision `format`,
source quote segments, `quote_verified` on `context_added_to_chat`)
([retention and exports](../../../architecture/retention-and-exports.md)).

## Format switch

The assistant edit bench passed (H33) and the owner approved the switch (H34,
owner lock L519).
A family that this release creates stores `source_html_v1` sources and
`output_html_v1` drafts, unless its manifest sets
`flow_config.material_formats: as_authored`. Set it before you mint a new
family that must keep `document_v1` or `deck_html_v1`. A published family keeps
its materials when you sync it, and sessions keep their snapshots
([instruments-and-evidence.md](../../../architecture/instruments-and-evidence.md)
§ Material formats).

## Rollback

HTML material exists once any source pack material, published instrument
version or workspace revision uses `output_html_v1` or `source_html_v1`. New
families default to HTML (H34), so a published HTML instrument can exist before
any session does. Check both before you roll back:

```sql
SELECT count(*) FROM candidate_workspace_artifact_revisions
 WHERE format IN ('output_html_v1', 'source_html_v1');
```

and the source packs and published versions of every family created by this
release (their `flow_config.material_formats` is `html_v1`).

- Before any HTML material exists, roll the app back to the previous image
  first, and wait until it is stable. Then roll the API and worker back. The
  new app reads `format` fields that the previous API does not send, so the app
  must not be newer than the API. The previous app ignores the new API's extra
  fields. The previous API and worker ignore the column and write NULL
  formats, which the CHECK allows. On the next roll forward, the column is
  already present and `revision-format.sql` refuses on its version guard: start
  at step 4.
- After HTML material exists, the previous images have no output or source HTML
  support. Roll back only to an API, worker and app set that implements both
  formats, app first, then the API and worker, or roll forward with a repair.
  Never roll back the API and worker alone: the new app reads the `format`,
  `format_editable` and `read_only` fields that the previous API does not send.

Keep the column in both cases. The commented reverse in `revision-format.sql`
drops it. A later backfill can then give a purged revision without a format
marker only `purged_unknown`, so purged revisions lose their format.
