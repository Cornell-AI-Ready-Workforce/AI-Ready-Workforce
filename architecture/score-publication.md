# Score publication

Status: canonical | Last verified: 2026-11-11 (three publication states; staff surfaces read score available, candidate surfaces read feedback published; the mixed state on each surface).

[`services/score_publication.py`](../apps/api/app/services/score_publication.py)
derives three states of a session in one function, `score_publication`:

| State | Values | Source |
| --- | --- | --- |
| Score available | yes, no | A report on a completed current run (the serving read). |
| Feedback | `published`, `unpublished`, `not_required` | A `feedback_instance_served` event. Task 1 of the `self_reflection` condition is `not_required`. |
| Job | `idle`, `active`, `failed` | The latest score job: none or `completed` is `idle`; `pending`, `running` or `retrying` is `active`; `failed_permanent` is `failed`. |

Staff surfaces read score available: the participant list status and the
cohort report status show `scored`. Candidate surfaces read feedback: the
debrief and the self-reflection `score_state` are ready only when the score is
available and the feedback is `published` or `not_required`.

## Mixed state

The two reads differ only while a report is committed and its feedback is
unpublished. The participant list and the cohort show `scored`. The debrief
answers 409 "Assessment feedback is not ready yet." The self-reflection status
answers by job state:

| Job | `score_state` | `score_stage` | `score_error_detail` |
| --- | --- | --- | --- |
| `active` | `pending` | null | null |
| `failed` | `failed` | null | the job's fixed failure text |
| `idle` (latest job `completed`, or none) | `pending` | null | null |

Effects on the self-reflection page in the mixed state:

- With a `failed` job, the page shows the Task 1 overall score next to the
  failure text: `steps_reflection_fields` fills `overall_score_out_of_5` from
  the report, as before score publication.
- With `improvement_bonus`, "Begin Task 2" stays blocked while the state lasts,
  because `score_state` is not `ready`. Before score publication, Task 2
  started and its score then failed with `steps_prior_record_required`.
- With an `idle` job, the wait card shows until it times out: no job stage
  reaches the page.

No read repairs the state. A retry within the attempt budget serves the
feedback ([steps scoring](steps-scoring.md)); after the last attempt, the
session stays in this state until a staff requeue.
[`score-publication-read.sql`](../deploy/aws/one-shots/score-publication-read.md)
counts such sessions.

The participant list and the cohort derive the state from rows they already
load. The self-reflection status adds one existence read of the served event,
only when a report exists and feedback is required.
