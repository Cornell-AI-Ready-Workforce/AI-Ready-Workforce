# Schema one-shots

Last verified: 2026-12-18

Apply reviewed SQL with the [release migrations task](../README.md#day-two-service-releases):
`deploy/aws/release_fast_lane.sh schema-one-shot-<name> <sha>`.
[Assignment modes](assignment-modes.md) precedes [judge checkpoints](judge-checkpoints.md).
Then apply [score promotions](score-promotions.md)
(`schema-one-shot-score-promotions`) before
`schema-one-shot-llm-call-metrics`. Apply these before rolling API and worker.

[Revision format](revision-format.md) (`20261102_0001_revision_format`): the rollout, the format switch and the rollback.

[Query indexes](query-indexes.md) follow call metrics.

[Tryout keys](tryout-keys.md) (`20261217_0001_tryout_keys`) follow the dispatch summary. Apply before rolling the API.

[One result per run](score-result-unique.md) follows tryout keys.

## Job lifecycle rules

Run on the reviewed release SHA before rolling API and worker:

1. [Census](job-session-census-read.md), `schema-one-shot-job-session-census-read`.
   Resolve any coverage gap and repair invalid statuses before installing checks.
   A nonzero duplicate-number or multiple-running-attempt count stops the attempt rules.
   Give the counts to the owner for a repair decision. Status installation and
   validation can still proceed when the status checks are clear.
   If `duplicate_attempt_numbers` is nonzero, optionally run the
   [duplicate attempt read](job-attempt-duplicates-read.md),
   `schema-one-shot-job-attempt-duplicates-read`, for the repair decision.
   The [duplicate attempt repair](job-attempt-duplicates-repair.md),
   `schema-one-shot-job-attempt-duplicates-repair`, renumbers them. Run it only
   with owner approval, after the read and before the first index build.
   Repeat both reads and confirm zero duplicate groups.
2. [Install status checks](job-status-checks.md), `schema-one-shot-job-status-checks`.
3. Validate, `schema-one-shot-job-status-validate`.
4. [Attempt rules](job-attempt-rules.md). Build with
   `schema-one-shot-job-attempt-index-number` and `schema-one-shot-job-attempt-index-running`,
   then use `schema-one-shot-job-attempt-rules` to confirm validity and advance the revision.
5. [Install and repair the dispatch summary](job-dispatch-summary-lock.md),
   `schema-one-shot-job-dispatch-summary-lock`. This one-shot requires
   `20261209_0002_job_attempt_rules`. It cannot run at the status revision even
   though the dispatch function does not use the indexes.
6. Roll API and worker. Acknowledge `job-dispatch-summary-lock.sql` when the rollout requires a schema acknowledgment.

The three runbooks list recovery and reverse steps. Restore the previous
dispatcher before reversing the trigger.

## Hot JSON columns (`20261104_0001_hot_json_columns`)

Eight one-shots add typed copies of hot JSON keys: the frozen case ID, title and
assessment format on `sessions`, and the score result ID on `reports`
([scoring](../../../architecture/scoring.md), [instruments and
evidence](../../../architecture/instruments-and-evidence.md)). The files that
start with `BEGIN` run each transaction with a 5-second lock timeout and a
60-second statement timeout, and refuse to run unless `alembic_version` holds one
revision in the Requires column. The three index files hold one statement each and
run outside a transaction. Ship this release after the release that carries
`20261102_0001_revision_format`.

| File | Requires | Effect |
| --- | --- | --- |
| `hot-json-columns.sql` | `20261102_0001_revision_format` | Adds the nullable columns and the sync triggers, then sets `alembic_version` to `20261104_0001_hot_json_columns`. Metadata only, under brief ACCESS EXCLUSIVE locks. |
| `hot-json-columns-index.sql` | none | Builds `ix_sessions_tenant_instrument_case` with `CREATE INDEX CONCURRENTLY`. Reads and writes continue. The build waits for open transactions on `sessions` to end. |
| `hot-json-columns-index-cancel.sql` | none | Cancels each active backend whose query holds the exact `hot-json-columns-index.sql` statement, with `pg_cancel_backend`. Fails when no build is running. |
| `hot-json-columns-index-drop.sql` | none | Drops the index with `DROP INDEX CONCURRENTLY IF EXISTS`. Run it only to retry a failed or canceled index build. |
| `hot-json-columns-escape-check.sql` | `20261104_0001_hot_json_columns` | Reads only. Counts the sessions and reports whose JSON holds a `\u0000` or lone surrogate escape. |
| `hot-json-columns-backfill.sql` | `20261104_0001_hot_json_columns`, `20261107_0001_thought_heading`, `20261110_0001_rubric_writes`, `20261110_0002_job_idempotency` or `20261110_0003_assignment_modes` | Refuses a missing or INVALID index. Fixes at most 500 rows per run whose columns differ from their JSON, tenant by tenant, under row locks, and commits them. The rows stay locked until the run commits. Then exits nonzero while rows still differ, or while a row needs a repair. |
| `hot-json-columns-not-null.sql` | `20261104_0001_hot_json_columns`, `20261107_0001_thought_heading`, `20261110_0001_rubric_writes`, `20261110_0002_job_idempotency` or `20261110_0003_assignment_modes` | Refuses a missing or INVALID index, any row that differs from its JSON or needs a repair, and a report whose embedded score differs from its score result. Then adds `NOT VALID` NOT NULL constraints. Metadata only. |
| `hot-json-columns-validate.sql` | `20261104_0001_hot_json_columns`, `20261107_0001_thought_heading`, `20261110_0001_rubric_writes`, `20261110_0002_job_idempotency` or `20261110_0003_assignment_modes` | Validates the NOT NULL constraints under SHARE UPDATE EXCLUSIVE and commits. Then drops the sync triggers under brief ACCESS EXCLUSIVE locks. If the task log names a lock timeout, run it again. |

The sync triggers set the columns on every insert and on every update of the
JSON, from either image, with the same SQL as the backfill. The previous image
writes rows without the columns, so the triggers keep its rows readable by the
new image during the roll. A test runs the triggers, the backfill and the runtime
write path on the same rows. The SQL checks the snapshot envelope and the fields
that the columns copy, not the full case schema. The SQL escapes a `\u0000` or
lone surrogate escape before it reads a document, so it reads every document
that the runtime reads. If a document still cannot be read as JSON, the trigger
sets its columns to NULL and the write continues.

A row needs a repair when the runtime refuses it or its document cannot be read
as JSON. The backfill and `not-null` then fail with the counts and up to 20
session IDs of each table, and no document text. Another backfill does not
change these rows.

The `NOT VALID` constraints come after the roll, not before the backfill. A NOT
NULL constraint applies to new writes at once, and the triggers leave a column
NULL when the runtime refuses the row.

Isolated data planes do not use these files. `migrate_all_isolated.py` runs the
Alembic migration on each plane and binds the plane's tenant, so the backfill
reaches its rows. The Alembic migration builds the index without
`CONCURRENTLY` and drops the triggers in the same transaction. Migrate an
isolated plane while no previous-image process writes to it.

### Rollout

Run the release between Connect batches.

1. Scale the worker to 1:

   ```sh
   deploy/aws/release_fast_lane.sh scale-worker-1
   ```

2. Run `build`, `push`, `scan`, `render`, `plan`, `gate`, and `register` for the
   release SHA.
3. Add the columns and the sync triggers. If the task log names a lock timeout,
   run it again.

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns <sha>
   ```

4. Build the index:

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-index <sha>
   ```

   The build waits for open transactions on `sessions`, and the task keeps
   running. To stop a waiting build, run
   `schema-one-shot-hot-json-columns-index-cancel <sha>`. It cancels the build
   in `pg_stat_activity` with `pg_cancel_backend`. A failed or canceled build
   can leave an INVALID index. Drop the index, then run step 4 again:

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-index-drop <sha>
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-index <sha>
   ```

5. Before the first backfill run, count the rows that hold a `\u0000` or lone
   surrogate escape. The task log line
   `schema-one-shot: NOTICE hot-json-columns: <n> sessions and <m> reports hold …`
   gives the counts. The SQL reads these rows only through the escape, so they
   are the rows where the SQL and the runtime can disagree. A count above 0 does
   not stop the rollout.

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-escape-check <sha>
   ```

   Then run the backfill until it exits 0. Each run fixes at most 500 rows, and
   they stay locked until the run commits. While rows remain, the task log line
   `schema-one-shot: FAIL (hot-json-columns: <n> sessions and <m> reports still differ from their JSON; …)`
   gives the counts. A failure that names rows to repair needs a repair of those
   rows.

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-backfill <sha>
   ```

6. Roll the API and the worker. The API and the worker write sessions and
   reports. The app writes neither table, so its roll does not change this
   order. Run one of these commands:

   ```sh
   # The release changes only the API and worker images:
   deploy/aws/release_fast_lane.sh roll-api-worker <sha>
   # The release also changes the app:
   deploy/aws/release_fast_lane.sh roll <sha>
   ```

7. After the roll, run the backfill once more. It confirms that no row differs
   from its JSON or needs a repair before `not-null` adds the constraints. If it
   exits nonzero with rows that differ, run it again until it exits 0. Then add
   and validate the constraints:

   ```sh
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-backfill <sha>
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-not-null <sha>
   deploy/aws/release_fast_lane.sh schema-one-shot-hot-json-columns-validate <sha>
   ```

   A `not-null` failure that names rows to repair, or reports that differ from
   their score result, needs a repair of those rows. Another backfill does not
   change them. If `validate` names a lock timeout, run it again.
8. Set the worker count for the next batch with `scale-worker-<n>`.

Through `deploy-staging.yml`, the schema gate stops this release before any
image is published. Run steps 3 to 5 first, then dispatch with
`schema_ack=hot-json-columns.sql`. Run step 7 after the roll.

### Rollback

Before step 7, roll the API and worker back to the previous images. The triggers
fill the columns for the previous image's writes. After `not-null`, first run the
commented reverse in `hot-json-columns-not-null.sql`. After `validate`, first run
the commented reverse in `hot-json-columns-validate.sql` instead: it drops the
constraints and restores the sync triggers, also when the triggers still exist.
Keep the columns. The next roll forward then starts at step 5. The commented
reverse in `hot-json-columns.sql` drops the triggers, the index and the columns;
the next roll forward then starts at step 3.

## LLM thought heading (`20261107_0001_thought_heading`)

[LLM thought heading](llm-thought-heading.md): requires exactly
`20261104_0001_hot_json_columns`. Apply before rolling API and worker.

## Open runs to the AI Fluency Scorer (no schema change)

Restore the reviewed Recovery Day switch, unit, and read SQL from the private
overlay at their original paths before building an image that will run them.
The overlay paths are Git-ignored. The synthetic SQL under the API test
fixtures is for database tests.

`recovery-day-steps-switch.sql` switches the two open Recovery Day runs to the AI
Fluency Scorer (L527). It changes only the family pinned in the SQL:
`flow_config.scoring_protocol` becomes `steps_v1`, and
`flow_config.scoring_binding` holds the study1 binding pins. The open tryout and panel runs launch from this family. Only sessions
launched after the commit score with steps_v1.

Run it after the roll: an API without steps_v1 refuses the family.

1. Roll the API, worker and app with `roll <sha>`. The release must hold the
   launch fence (`assessment_launch_insert.py`) and this file.
2. On that image, `python -m aiw_scoring.binding_resolution study1` must print
   the pins in the file.
3. Between Connect batches, run
   `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-steps-switch <sha>`.
4. Run the read-only post-check in the file header with the UTC time of the
   `recovery-day-steps-switch` NOTICE line in the task log.

One transaction runs the guards. A refusal names its guard and a count.

| Guard | Refuses when |
| --- | --- |
| a | The family is not on `moves_v1`. |
| b | A run is closed or is not on the family. |
| c | A non-preview session of the family is not scored or void and was active in the last 24 hours (L542): created, updated, a candidate event or a score run. Lab-import score runs do not count. A NOTICE counts older open sessions. |
| d | A `baseline_evidence` Task 1 with a later attempt is submitted or scored, Task 2 has no session, neither task is revoked, and Task 1 launched less than 24 hours ago (L310). |

A `/tryout` or Connect session blocks the switch. Run the stage again once it
is scored, or 24 hours after its last activity. This query lists the c and d
blockers. Substitute the tenant and family IDs from the reviewed SQL:

```sql
BEGIN READ ONLY;
SET LOCAL app.current_tenant_id = '<study-tenant-id>';
SELECT s.id, s.status, s.created_at FROM public.sessions s  -- c
 WHERE s.task_family_id = '<recovery-day-family-id>'
   AND s.status NOT IN ('scored', 'void') AND NOT s.is_preview
   AND greatest(s.created_at, s.updated_at,
       (SELECT max(e.created_at) FROM public.event_logs e WHERE e.session_id = s.id
         AND e.actor = 'candidate'),
       (SELECT max(r.created_at) FROM public.score_runs r WHERE r.session_id = s.id
         AND r.mode IS DISTINCT FROM 'lab_import'))
       > now() - interval '24 hours';
SELECT p1.id, p1.run_id, p1.launched_at + interval '24 hours' AS window_end  -- d
  FROM public.assessment_participants p1
  JOIN public.assessment_runs r ON r.id = p1.run_id
  JOIN public.sessions s1 ON s1.id = p1.session_id
 WHERE p1.task_family_id = '<recovery-day-family-id>'
   AND p1.attempt_role = 'baseline_evidence' AND p1.revoked_at IS NULL
   AND coalesce(p1.attempt_index, 1) < json_array_length(r.attempt_keys)
   AND s1.status IN ('submitted', 'scored') AND r.status <> 'closed'
   AND (p1.launched_at IS NULL OR p1.launched_at > now() - interval '24 hours')
   AND NOT EXISTS (SELECT 1 FROM public.assessment_participants p2
        WHERE p2.attempt_group_id = p1.attempt_group_id
          AND p2.attempt_index = coalesce(p1.attempt_index, 1) + 1
          AND (p2.session_id IS NOT NULL OR p2.revoked_at IS NOT NULL));
COMMIT;
```

Launch and staff session creation insert under a shared lock on the family
row. An insert that commits first makes guard c refuse. One that read
the family before the commit refuses with `launch_family_changed` (409,
retryable): the person sees "This assessment can’t start yet" and "Contact your
facilitator." Opening the link again starts the session.

The file header explains the post-check labels and what to do with a
`suspected race` row.

Set the same two keys in the family manifest: `sync_family` sends
`flow_config` whole.

The switch has no revert one-shot: since L539, a `moves_v1` session cannot
score.

The Recovery Day v1, v2 and v3 scoring-unit runbooks accompany their SQL in
the private overlay. These one-shots make no schema change.

[Rubric backfill](rubric-owner-backfill.md), [rubric
writes](rubric-write-policies.md) and [job idempotency](job-idempotency.md),
in order:

1. `schema-one-shot-rubric-global-read`
2. `scale-worker-1`
3. `schema-one-shot-rubric-owner-backfill`
4. `schema-one-shot-rubric-write-policies`
5. `schema-one-shot-job-idempotency`
6. The roll, or `deploy-staging.yml` with `schema_ack=job-idempotency.sql`
7. `scale-worker-<n>`

The lifecycle and diagnostic reads and the orphan repair accept `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys` and `20261218_0001_result_per_run`. In this section, "a job database revision" means any of these five.

`lifecycle-census-read.sql` is read only. Accepts
`20261110_0002_job_idempotency`,
`20261110_0003_assignment_modes`,
`20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or
`20261202_0001_query_indexes` or a job database revision.

`rubric-global-read.sql` is read only. Accepts
`20261107_0001_thought_heading`,
`20261110_0001_rubric_writes`,
`20261110_0002_job_idempotency`,
`20261110_0003_assignment_modes`,
`20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or
`20261202_0001_query_indexes` or a job database revision.

[Latency censuses](latency-census-read.md): assistant and scorer timing, read only.

[Orphans](orphan-job-attempts.md): post-roll data repair. Accepts
`20261110_0003_assignment_modes`,
`20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or
`20261202_0001_query_indexes` or a job database revision.

[Score publication read](score-publication-read.md): read only. Accepts
`20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or a job database revision.

[Library organization read](library-org-read.md).

[`retirement-census-read.sql`](retirement-census-read.sql): read-only; runs only on the owner's word.
Counts deck materials and deck deliverables without output slots by status and either preview marker,
stored `moves_*` job codes, `lab_import` runs by status, and non-preview served `moves_v1` results.
Reports snapshots excluded by the `\u0000` guard and numeric planner estimates (-1 means never analyzed).
Fixed labels and counts only; totals cover registered tenants under forced RLS.
Accepts `20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or a job database revision.

`recovery-day-open-pairs-read.sql` (private overlay): read only. Apply the same guard changes as the reviewed fixture before using it on a job database revision.
It runs before step 3 of the private Recovery Day v3 unit swap runbook.
Output lines start `recovery-day-open-pairs-read:`. Counts the family's unit
label, its binding reference, Task 1 sessions by status, and the non-void Task 1
sessions with no launched Task 2 (`pairs_at_risk`). Act on
`pairs_at_risk_launchable`: the pairs whose Task 2 can still launch. The counts
are valid only while the output shows `scoring_config recovery_day_v1 1` and
`scoring_binding recovery_day_v1 1`.
Accepts `20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or a job database revision.

[Call metrics](llm-call-metrics.md): `llm-call-metrics.sql` requires exactly
`20261115_0001_score_promotions` and advances to `20261113_0001_call_metrics`.
Run it after score promotions and before rolling API and worker.

`score-switch-census-read.sql` (private overlay): read only. Apply the same guard changes as the reviewed fixture before using it on a job database revision. It
accepts `20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or a job database revision.
It prints serving counts and ends in `ROLLBACK`.

[Edit failure census](edit-failure-census-read.md).
[Assistant cache census](assistant-cache-census-read.md).
[Unit pin census](unit-pin-census-read.md).
