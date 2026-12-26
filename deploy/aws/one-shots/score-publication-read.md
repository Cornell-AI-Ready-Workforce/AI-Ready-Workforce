# Score publication read (no schema change)

Last verified: 2026-12-25

`score-publication-read.sql` is read only and ends in `ROLLBACK`. It counts
the sessions whose score is available while its feedback is unpublished: the
report belongs to a completed current score run, and the session has no
`feedback_instance_served` event. It also counts the `failed_permanent` score
jobs. The owner uses the counts to decide whether the publication repair
(keep judge checkpoints at `failed_permanent`, then requeue) is built
([score publication](../../../architecture/score-publication.md)).

It requires `20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or one of `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`
and does not change `alembic_version`.

## Counts

1. Sessions whose score is available and whose feedback is unserved. The
   count is split three ways: by bucket (below), by session status, and by
   the status of the current run's score job. Only the `required` bucket
   holds sessions the repair would serve.
2. Of the `required` sessions in count 1, the sessions whose current run's
   score job (the job a requeue would run again) holds judge checkpoint
   rows. A second number gives the `required` sessions with checkpoint rows
   under any score job of the session. Neither number proves reuse (see
   `<k>` and `<a>` below).
3. All `failed_permanent` score jobs, with or without a report. It counts
   jobs, not sessions.

## Buckets

Each counted session is in one bucket: the first row that matches. The
buckets follow the serve decision in `steps_scoring.score_steps`.

| Bucket | Sessions |
| --- | --- |
| `other_protocol` | `score_results.scoring_protocol` is not `steps_v1`. Before `steps_v1`, the served event was written only when the candidate opened the debrief, and the serving code refuses these sessions, so the repair cannot serve them. |
| `unread` | The stored `sessions.policy` text holds a `\u0000` escape. The file does not parse it: a parse fails and can quote the value. |
| `not_required` | `sessions.policy` `feedback_condition` is `self_reflection`, and no non-preview `assessment_participants` row of the session has `attempt_index` 2 (Task 1). Task 1 of the self-reflection condition serves no feedback instance by design. |
| `preview` | A staff family preview: the session's `assessment_participants` row or its `sessions` row has `is_preview`, as `session_timebox_sweep` reads it. An open-entry tryout session is not a preview and stays in `required`. |
| `required` | Every other session. A missing `feedback_condition` is `ai_feedback`, as `_session_feedback_condition` reads it. |

The job of a session is the score job of its current run
(`score_runs.job_id`): the job that a requeue would run again. `none` means
the run has no job id.

Statuses print as SQL literals: a `CASE` maps each declared status to its
literal, so no stored value reaches a NOTICE line. The session statuses are
`active`, `scored`, `submitted` and `void`; the job statuses are `completed`,
`failed_permanent`, `pending`, `retrying` and `running`. Any other stored
status prints as `other`, as does a job id with no `job_runs` row.

## Plan

One transaction: `SET TRANSACTION READ ONLY`, a 5-second lock timeout and a
300-second statement timeout, as `lifecycle-census-read.sql` sets. It takes
`ACCESS SHARE` locks only and blocks no write.

The file reads tenant by tenant under forced row level security, as
`lifecycle-census-read.sql` does. It does not lift
`FORCE ROW LEVEL SECURITY`. The tenants are the rows of `organizations`,
`tenant_public_profiles` and `job_dispatch_summary`, and the bound migration
tenant.

Access paths for the largest tenant, from `EXPLAIN (ANALYZE, BUFFERS)` as the
runtime role with `enable_seqscan` on. The seeded database has the production
sizes of `sessions` (1,237) and `job_runs` (4,187), 2,100 score runs and
results, 1,050 reports, 1,980 checkpoint rows and 600,900 `event_logs` rows.
PL/pgSQL can use the custom plan (the tenant as a constant) or the generic
plan (the tenant as a parameter); the table gives both where they differ.

| Read | Custom plan | Generic plan | Rows read |
| --- | --- | --- | --- |
| No served event (anti join) | `ix_event_logs_event_type` (event type; tenant filter) | `ix_event_logs_session_type_position` per report (session id and event type; tenant filter) | Custom: 900 served events, 24 shared buffers. Generic: 998 probes that return 855, 3,849 shared buffers |
| `reports` | sequential scan | sequential scan | 1,050 |
| `score_results` | sequential scan | sequential scan | 2,100 |
| `score_runs` (current, completed) | sequential scan | sequential scan | 2,100 |
| The session | `sessions_pkey` per unserved report | same | 143 probes |
| The job of the current run | `job_runs_pkey` per unserved report | same | 143 probes |
| Task 2 and preview participants | sequential scan, hashed once | `ix_assessment_participants_tenant_source` (tenant), hashed once | 1,237 |
| Checkpoints of the run's job | sequential scan, hashed once | same | 1,980 |
| Checkpoints under any score job | sequential scans of `job_runs` and the checkpoints, hashed once | `ix_job_runs_tenant_id` (tenant) and a checkpoint scan | 4,187 and 1,980 |
| `failed_permanent` score jobs | `ix_job_runs_status` (status; tenant filter) | same | 837 |
| Registered tenants | sequential scans of the three small tables | same | one row per tenant |

No read scans `event_logs` without the event type or the session id in the
index condition. No index of `event_logs` holds both `tenant_id` and
`event_type`; a session id belongs to one tenant through the
`(tenant_id, session_id)` foreign key. In the custom plan, the served-event
read covers the served events of every tenant, with the tenant as a filter,
and it runs once per tenant. The query took 2 to 4 ms.

## Run

Run it after the roll of a release that contains this file:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-score-publication-read <sha>
```

The task log gives these NOTICE lines with counts only, then the OK line:

```text
schema-one-shot: NOTICE score-publication-read: report on a completed current run, no served feedback <t>; required <r>, not_required <n>, preview <p>, unread <u>, other_protocol <o>
schema-one-shot: NOTICE score-publication-read:   <bucket>, session <status>, current run score job <job status>: <c>; judge checkpoints held <h>
schema-one-shot: NOTICE score-publication-read: required with judge checkpoints held by the current run score job <k>; under any score job <a>
schema-one-shot: NOTICE score-publication-read: score jobs failed_permanent <f>
schema-one-shot: NOTICE score-publication-read: <g> registered tenants; registered tenants only
schema-one-shot: OK file=score-publication-read.sql sha256=<sha256>
```

- `<r>`: count (1), the sessions the repair would serve: `steps_v1`
  results only. One line per bucket, session status and job status splits
  it.
- `<o>`: the sessions on any other protocol. The repair cannot serve them.
- `<k>`: count (2), the `required` sessions whose current run's score job
  holds judge checkpoint rows.
- `<a>`: the `required` sessions with checkpoint rows under any score job of
  the session.
- For `<k>` and `<a>`, checkpoint presence does not prove that a requeue
  reuses the rows. A requeue reads only the rows of its own job, and
  `steps_checkpoint_store.load` checks their session, binding, version and
  payload first.
- `<f>`: count (3), every `failed_permanent` score job, with or without a
  report. It counts jobs, not sessions: a superseded job and several jobs
  of one session each count.

The test seed in `apps/api/tests/test_score_publication_read.py` gives this
shape (one breakdown line per bucket, session status and job status, in
byte order):

```text
score-publication-read: report on a completed current run, no served feedback 15; required 8, not_required 2, preview 2, unread 1, other_protocol 2
score-publication-read:   not_required, session scored, current run score job completed: 2; judge checkpoints held 0
score-publication-read:   other_protocol, session scored, current run score job completed: 2; judge checkpoints held 0
score-publication-read:   preview, session scored, current run score job completed: 2; judge checkpoints held 0
score-publication-read:   required, session other, current run score job completed: 1; judge checkpoints held 0
score-publication-read:   required, session scored, current run score job completed: 2; judge checkpoints held 0
score-publication-read:   required, session scored, current run score job other: 1; judge checkpoints held 0
score-publication-read:   required, session submitted, current run score job failed_permanent: 2; judge checkpoints held 2
score-publication-read:   required, session submitted, current run score job none: 1; judge checkpoints held 0
score-publication-read:   required, session submitted, current run score job running: 1; judge checkpoints held 0
score-publication-read:   unread, session scored, current run score job completed: 1; judge checkpoints held 0
score-publication-read: required with judge checkpoints held by the current run score job 2; under any score job 3
score-publication-read: score jobs failed_permanent 4
score-publication-read: 3 registered tenants; registered tenants only
```

With no such session, the first line reads `... no served feedback 0;
required 0, not_required 0, preview 0, unread 0, other_protocol 0`, no
breakdown line follows, and the checkpoint line reads 0 twice.

A `required` session whose job is active (`pending`, `running` or
`retrying`) can still heal by itself. Bring the task log lines to the owner.

## Refusals

- `alembic_version` is not one of `20261111_0001_judge_checkpoints`,
  `20261115_0001_score_promotions`, `20261113_0001_call_metrics`,
  `20261202_0001_query_indexes` or one of the four later revisions listed above. No NOTICE line prints.
- Any other database error, such as the lock timeout, the statement timeout
  or a cancel. The task log holds one fixed line with the SQLSTATE and no row
  content. All NOTICE lines print after the tenant loop, so a failure in the
  loop prints none.

```text
schema-one-shot: FAIL (score-publication-read: failed: SQLSTATE 55P03 lock_not_available; nothing read
CONTEXT:  PL/pgSQL function inline_code_block line <n> at RAISE)
```

The condition name is `lock_not_available`, `query_canceled` or
`deadlock_detected`, else `other`. On a lock timeout, run it again.

## Reverse

None: the file changes nothing.

## Limits

- A tenant in none of the four sources is not reached and not counted.
- A session whose report belongs to a run that is not current or not
  completed is not counted: the serving read refuses it as an integrity
  error.
- The Task 2 test reads `assessment_participants`; a session without a
  participant row is Task 1.
- An isolated data plane runs this file only when an operator applies it
  there.
