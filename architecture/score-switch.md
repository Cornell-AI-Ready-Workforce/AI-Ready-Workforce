# Serving a stored score version

Status: canonical | Last verified: 2026-12-02 (the census one-shot holds production ids and is not in the public tree; L673-L675: `recovery_day_v3` import, promote, reverse and remove routes, `score_promotions`, original dates, bonus basis, research export rows, serving census)

A stored score version becomes the serving score of a session in a separate operator step.
The import stores a version and never serves it ([Score versions](scoring.md#score-versions)).
Promote makes one stored version the score that every staff read shows. Reverse restores the
rows that promote replaced. Remove deletes stored versions that are not served.

## Routes

- `POST /v1/operator/organizations/{organization_id}/score-versions/promote?dry_run=<bool>` with
  `version_label`, `family_ids` and `session_ids`.
- `POST /v1/operator/organizations/{organization_id}/score-versions/reverse?dry_run=<bool>` with
  `session_ids`.
- `POST /v1/operator/organizations/{organization_id}/score-versions/remove?dry_run=<bool>` with
  `session_ids` and, on a real call, `payload_sha256`.

Each needs a platform operator. The service takes the tenant from the delegated principal of
the target organization, never from the body. `dry_run` is required. A dry run checks the whole
chunk and writes no serving row, no promotion record and no ledger row. A refused or failed real
call appends one row with outcome `error` to the shared operator ledger, as the import does. A
real call locks the session rows in id order and commits the chunk in one transaction. One
refused session refuses the whole chunk; there is no partial result.

The route scope appends the success row after the tenant commit. When that ledger write fails,
the client gets 500, the committed change stays and no error row is written, as in the import.

## Promote

A session passes when all of these hold; each refusal is a 409 with the code shown.

| Check | Code |
|---|---|
| The session exists in the tenant | `score_switch_session_not_found` |
| No score job is pending, running or retrying | `score_switch_score_job_active` |
| Not a preview | `score_switch_session_preview` |
| Its family is in `family_ids` | `score_switch_family_not_allowed` |
| Its frozen unit reads as the import reads it | the import's code |
| It has a participant row | `score_switch_participant_missing` |
| It holds no promotion record | `score_switch_already_promoted` |
| One completed current run, on `moves_v1` | `score_switch_current_run_invalid`, `score_switch_prior_protocol_invalid` |
| Exactly one stored version with the label | `score_switch_version_count_invalid` |
| The version's label and pins equal the deployed pins of the label | `score_switch_version_label_mismatch`, `score_switch_version_pins_mismatch` |
| The reports row points at the current result | `score_switch_report_mismatch` |

Promote accepts `recovery_day_v3` only. Any other label, `recovery_day_v1` included, is 422
`score_version_label_unknown`; a repeated session id is 422
`score_switch_session_duplicate`.

One transaction per chunk. Steps 1 to 4 run for each session; step 5 runs once for the chunk.

1. Save the reports row, the `employer_session_views` row (or null) and both run ids in
   `score_promotions`.
2. Set `is_current` false on the old run, then true on the version run.
3. Write the report payload from `report_summary` over the version result. No model call. The
   objective metrics come from the original result; the collaboration timeline and the decision
   audit fields come from the old report. The interpretation line is the line a live `steps_v1`
   session of that unit label shows.
4. Write the score fields of the staff view (`report_available`, `score`, `needs_human_review`,
   `trigger_count`, `last_scored_at`), or create the view row when none exists; identity, case
   and review fields of an existing view stay.
5. After the commit, append one row to the shared operator ledger with the operation, the label
   and the count.

Promote never calls `persist_score_report`, `complete_score_session` or `finalize_score_attempt`.
It writes no job, session event, completion or outbox row, email, feedback instance or bonus
computation, and it changes no `sessions` or `assessment_participants` row.

## The promotion record

`score_promotions` is tenant-owned under forced RLS: `session_id` (primary key), `tenant_id`,
`prior_run_id`, `promoted_run_id`, `saved_report`, `saved_view`, `created_at`. Composite tenant
foreign keys bind the session and both runs. Candidate data exports leave the table out.
Production gets the table from the schema one-shot
[`score-promotions.sql`](../deploy/aws/one-shots/score-promotions.md), applied at exactly
`20261111_0001_judge_checkpoints` before the roll; a parity test compares it with the Alembic
revision.

Reverse needs the session in the tenant (`score_switch_session_not_found`), no active score job
(`score_switch_score_job_active`), the record (`score_switch_saved_rows_missing`), the promoted run
as the current run (`score_switch_current_run_changed`) and a reports row
(`score_switch_report_mismatch`). It restores both run flags, the saved reports row and
the saved view row (or deletes a view that promote created), and deletes the record.

## What readers show

- Staff serving reads (reports, dashboards, cohort report, participant list, run CSV, review
  queue, research serving rows) follow `is_current` and the reports row, so they show the
  promoted score.
- Dates: a `recovery_day_v3` import stores `created_at` of the session's served run and
  `scored_at` of its result. Promote keeps `created_at` and `updated_at` of the reports and view
  rows. Readers show the original serving dates.
- Provenance: the stored run keeps `mode = lab_import` and its lab run id. Serving reads, serving
  export rows and the candidate data archive present the promoted run with `mode = live`, no lab
  run id, and the original dates.
- Copies written from the old protocol (interpretation views, session digests, memory entries,
  fairness runs, interpretation and digest job results) stay retired while the promotion record
  exists and the copy is older than the record's `created_at`. A copy without a date stays
  retired. No copy is deleted. A copy dated after the record is served. A job result takes the
  date its job was created, so a job created before promote stays retired even when it ran after.
- An export or `candidate_debrief_summary` job result that names a result of a `lab_import` run
  that is not current reads as retired. After a reverse such a result is retired; it is served
  again when that run is promoted again.
- A requeued score job on a promoted session fails before it creates a run, because the frozen
  protocol is retired; the serving rows do not change.
- Candidate side: a session whose frozen snapshot is a retired protocol still refuses every
  score page. `record_feedback_reaction` and the assistant feedback write check the frozen
  protocol before their first insert. Served feedback content, the served receipt, feedback chat
  lineage and the original score rows do not change.
- Run CSV: the protocol and level columns show the promoted score. `bonus_status` stays on the
  original score (L675). When both tasks of a group hold a promotion record and both prior runs
  are `moves_v1`, the cell is `improved` or `not_improved` by the original rule: the shown overall
  of Task 2 is higher than Task 1, or both are 5. The value comes from the stored payload of each
  prior result. A payload without a whole number from 1 to 5 gives `incomplete_task<n>`. A group
  with one promoted task, and a retired group without promotion, show `scoring_protocol_retired`.
  The overall cells stay empty (L498).
- Research exports: for a promoted session the derived `scores` and `score_runs` classes hold
  only the promoted run and its result. The reports row must point at that result; any other
  serving state fails the export with `research_export_score_switch_serving_invalid`. Columns do
  not change. Sessions without a promotion record and the packet history keep their rows.

## Remove

Remove is the one path that deletes score history. For each session it selects every
`lab_import` run that is not current and is neither run of the promotion record, with its
results. It keeps the original runs and results, the promoted run and result, the promotion
record, the reports and view rows, and every old-protocol copy.

- Each session needs a promotion record (`score_switch_saved_rows_missing`) whose promoted run is
  the completed current run (`score_switch_current_run_invalid`, `score_switch_current_run_changed`).
  A preview, an active score job, a session outside the tenant and a repeated id refuse with the
  promote codes.
- A row that another table depends on (a model call, a judge checkpoint, a reports pointer)
  refuses `score_switch_removal_dependent_row`. Nothing cascades.
- A dry run reads in one read-only snapshot and returns the rows to remove as one canonical JSON
  string (sorted keys, fixed separators, rows in id order) with its sha256. The payload is the
  saved copy; the operator stores it before the real call. A stored value that canonical JSON
  cannot carry (NaN, infinity) refuses `score_switch_removal_payload_invalid`. A dry run with
  `payload_sha256` is 422 `score_switch_removal_payload_forbidden`.
- A real call needs `payload_sha256` (422 `score_switch_removal_payload_required`). It locks the
  session rows in id order, builds the payload again, and refuses
  `score_switch_removal_payload_mismatch` when the hash differs. It deletes results before runs
  and commits once, then appends one operator ledger row with counts only. A chunk with no row to
  remove writes no ledger row.
- The operator runs removal with `aiw_ops score-versions remove ORG --sessions FILE --payload FILE`.
  Without `--yes` the command makes the dry run, writes the payload to a new file and checks the
  file's sha256 against the response; it refuses a path that exists. With `--yes` it sends the
  sha256 of that saved file. It prints counts and the hash, never the payload. A failed dry run
  leaves the reserved file, so the next dry run needs a new path.

## Census

`score-switch-census-read.sql` is a read-only one-shot for the Study 1 family. It holds
production ids, so it is not in the public tree; a maintainer checkout adds it to
`deploy/aws/one-shots/`. It prints counts by served protocol, frozen protocol
and stored version label, accepts `20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` and ends with `ROLLBACK`.
