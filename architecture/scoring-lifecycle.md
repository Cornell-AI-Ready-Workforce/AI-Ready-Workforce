# Scoring input and serving reads

Status: canonical | Last verified: 2027-01-01

## Input and call flow

Scoring uses a frozen instrument and evidence stream boundary. Trusted event
admission and capability manifests identify what the candidate could see and
edit. Action annotations must resolve packet-local pointers, hashes, exact
candidate excerpts, and source references. Assistant work and untrusted client
observations cannot become candidate judgment evidence.

What a stored `moves_v1` row returns, and the live feedback chat, are in [Steps feedback chat](steps-feedback-chat.md).

## Feedback review

The skill writers run in parallel after grading. The engine [checks each
line](scoring.md#reviewing-the-cards) locally. No model reviews the report.
Self-reflection skips Task 1 writing. The job can restore judge checkpoints
on retry and run the writers again.

A served receipt records praise and tip counts by skill. Its display receipt
records these counts only for a successful display. A failed render counts
as no written feedback. An empty display distinguishes a failed card check
from no written lines. Older receipts without counts give no delivery evidence.
A display does not prove the person read the report.

## Attempts and serving reads

Finalization validates complete evidence and matching session/run identities,
then atomically inserts the result, writes the report and caches, demotes the
old current run, and promotes the new one. It locks **session before job** and
checks the immutable owning attempt. A conditional `running`-state transition
also fences an already superseded run. Stale attempts cannot promote; failure
keeps the last successful current result. The failed write moves only a
`running` run, under its row lock: when a finalize commits but its caller sees
an error (a lost commit acknowledgement), the run stays completed and current
and keeps serving. The permanent-failure path uses
the same lock order.

A score result belongs to a run only when the tenant, session and run ID
all match. The database allows at most one result per tenant and run.
Rescoring the same session creates a new run and preserves the previous result.
A scored session must have exactly one result for its completed
current run. Its report must name that result. If two results match, the
score, report, dashboard and cohort readers refuse the ambiguous score
regardless of ID order. Both the staff and operator dashboards return
HTTP 409 with the same data consistency message and no score details.
A missing current run also raises an integrity error.

Feedback chat reads the run recorded on the feedback receipt. It and other
explicit run reads require a single result for that completed run, even
when a later run is current. A reversal requires one original result.
Ordinary research archives retain the stored rows. The export score selector
and the Task 2 packet reject multiple served results for one session.

Feedback copy provenance (L318, L321):

- Research exports keep the recorded string; existing receipts are not backfilled.

The employer cohort summary and its disclosure rule are in [Cohort report](cohort-report.md).
