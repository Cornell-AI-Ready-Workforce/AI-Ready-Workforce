# Scoring input and serving reads

Status: canonical | Last verified: 2026-11-29 (L730: the span Unicode repair applies to every model; earlier 2026-11-28: setup cleanup closes only score runs of earlier attempts and runs with no attempt number; L673: operator removal of unserved stored versions is the one delete path; public reports drop model confidence from any key of the served score, new interpretation breakdowns from objective_metrics, and stored copies are served as stored; score publication: staff surfaces read score available, candidate surfaces read feedback published, details in score-publication.md; the cohort report moved to cohort-report.md and the retired protocols to retired-protocols.md; the failed score-run write moves only a running run; item 32: submit and the debrief heal create the score job in the finalization transaction; the segment job enqueues after the commit and skips a void session; item 41: a retired session refuses submit, appeals and workspace writes; a malformed snapshot is not retired; the autorevoke skips a retired or malformed session; one named scoring protocol: any stored protocol other than steps_v1, or none, is retired; an unknown request value answers 422 scoring_protocol_retired; L541: scenario adoption and the tryout routes refuse a retired family).

## Input and call flow

Scoring uses a frozen instrument and evidence stream boundary. Trusted event
admission and capability manifests identify what the candidate could see and
edit. Action annotations must resolve packet-local pointers, hashes, exact
candidate excerpts, and source references. Assistant work and untrusted client
observations cannot become candidate judgment evidence.

Live scoring is `steps_v1` only. The retired protocols and every refusal of a retired row are in
[Retired scoring protocols](retired-protocols.md).

[Research segmentation](../apps/api/app/services/session_segments.py)
uses a submission-owned job, validates verbatim non-overlapping spans,
and has no reviewer-key input or candidate/employer output:

- When a span differs from the message only where the model wrote a non-ASCII letter as a stray code point (control, combining, private-use, unassigned, surrogate, or U+FFFD), the span maps to its one matching message slice, and the stored span text is that slice. A work budget can refuse such a span in highly repeated text; the repair call then runs.
- Manual submit and the freeze side effects enqueue the segment job after the finalization commit, not inside it. The enqueue returns without a job and without an error when a revoke voided the session after the submit committed; other statuses keep their rule. A crash between the commit and the enqueue loses that session's job.
- Segment jobs allow three attempts. Invalid output after the repair call retries up to twice with a fresh call.
- Validation diagnostics keep the exception class, check name, known field paths, error kinds, and the zero-based session segment index when available. They exclude model output and input values.
- Message-order failures name the mismatch kind with fixed precedence: duplicate, extra, missing, then reordered. `message_index` is the zero-based first differing position, regardless of which kind takes precedence.
- Span failures use `before_previous_end` for spans that start before the previous end, including non-overlapping spans returned out of order; `not_in_message` when span text has no match in the message; and `ambiguous_match` when the slip matcher finds several matches or exhausts its work budget. Offsets derive from non-empty span text, so a start-after-end span cannot occur.

Candidate-visible pack materials in segment prompts read `material_scoring_text`: an `output_html_v1`
draft as its Markdown, a `source_html_v1` source as its plain text, and every
stored format as its raw bytes ([workspace-formats.md](workspace-formats.md)).

The dimensions and the live protocol are owned by
[the evaluation framework](../spec.md#evaluation-framework). Shared score code:
[scoring service](../apps/api/app/services/scoring.py) (internal trigger codes,
conformance, objective metrics),
[public scores](../apps/api/app/services/public_scores.py) (public reports, public trigger codes) and
[scoring projection](../apps/api/app/projections/scoring_input.py).
A public report (report, employer report detail, export) drops any key of the served score that
contains "confidence" or the word "certainty", at any depth. A new interpretation breakdown drops
such keys from `objective_metrics`. The strip applies when a copy is made: an interpretation view,
its memory entry text, and an export or `interpretation_generate` job result stored before
2026-11-12 are served as stored. No score of a servable protocol ever held a matching key. The
stored row and the `GET /v1/operator/candidate-data.zip` members keep the keys.

What a stored `moves_v1` row returns, and the live feedback chat, are in [Steps feedback chat](steps-feedback-chat.md).

Staff indexes, dashboards, fairness reads and review statistics take the score from
`score_results`. Each report write copies `payload.score_result.id` to
`reports.score_result_id`; a report without that ID fails at persistence with
`report_score_result_id_required`. During the rollout, a database trigger also derives the
column from the payload on every report write, so the previous image's writes keep it. Serving summaries compare the column with the
completed current result. Migration `20261104_0001_hot_json_columns` refuses to add the
NOT NULL constraints while any report's embedded score differs from the row that the
column names. Legacy report JSON omits `scoring_protocol` when its value is `legacy`;
the check reads the omission as `legacy`. The rollout order is in
[deploy/aws/one-shots/README.md](../deploy/aws/one-shots/README.md).

## Attempts and serving reads

Live submit performs a read-only scoring/worker preflight before mutation and
creates one submit-owned score job in the transaction that commits the status. Repeated submit heals or returns that job. The assessment debrief heal creates a missing job in `finalize_submission` repair mode, with the participant mirror in the same transaction.
There is no staff score endpoint; submit starts the only score job. A stored job
whose mode is not `live` fails setup with `steps_v1_<mode>_mode_unsupported`.

Each score job attempt creates a `running` score run tied to its job attempt and
input stream position. Before an attempt records its run, it fails the job's
`running` runs from earlier attempts and those with no attempt number. It never
closes the run of its own or a later attempt, so a worker whose lease expired
cannot fail the live attempt's run. An exhausted score job fails every `running`
run of the job. Score results have a required tenant-composite foreign
key to a run. A new run appends a result; it never overwrites a prior
result. The one path that deletes a run is the operator removal of stored versions that are not
served ([Remove](score-switch.md#remove)). At most one completed run per session is current.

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

The debrief records the exact feedback instance a session was served: a
`feedback_instance_served` event (one per session, first write wins) plus the
retained served body, and a client-reported `feedback_instance_displayed`
outcome through the candidate `displayed` endpoint (idempotent, 204). Uptake
analysis reads the retained served text and marks pre-record sessions as
reconstructed; both events are excluded from scorer prompts.

Feedback copy provenance (L318, L321):

- New receipts record `FEEDBACK_COPY_VERSION`, defined beside the served-copy renderer in `feedback_assistant.py`. `copy_version` identifies the authored feedback copy independently of the release tag.
- The fingerprint covers fixed labels, headings, sentences, receipt renderers, and the paired feedback, reflection, and chat surfaces. Model prompts and code-only edits do not change the copy version. Model-written text has a separate `content_sha256` on each receipt.
- A fixed-copy change requires new version/hash pairs in `apps/api/tests/test_feedback_copy_version.py` and `apps/app/__tests__/lib/feedback-copy-version.test.ts` in the same commit. Each test guards its toolchain's copy sources. Existing version/hash pairs must not change.
- Research exports keep the recorded string; existing receipts are not backfilled.

Serving reads require a completed current run. A report's embedded score-result
ID must match that run's result; coexistence with a current result is
insufficient. Each serving read (score result or report) runs as one SQL
statement, so concurrent finalization cannot mix score attempts.
Missing or contradictory backing evidence raises an explicit
integrity error, not a stale report. No current score exists only when the
session is genuinely unscored. Score status reports actual evaluating,
summarizing, and reviewing stages and does not hide terminal failures.

The employer cohort summary and its disclosure rule are in [Cohort report](cohort-report.md).

Implementation: [score runs](../apps/api/app/services/score_run.py),
[SQL store](../apps/api/app/repositories/sql_store.py),
[scoring preflight](../apps/api/app/services/candidate_scoring_preflight.py), and
[cohort report](../apps/api/app/services/cohort_report.py).

## Score publication

[`services/score_publication.py`](../apps/api/app/services/score_publication.py)
derives three states of a session in one function: score available, feedback
(`published`, `unpublished`, `not_required`) and job (`idle`, `active`,
`failed`). Staff surfaces (the participant list status, the cohort report
status) read score available. Candidate surfaces (the debrief, the
self-reflection `score_state`) read feedback. The two reads differ only while a
report is committed and its feedback is unpublished; [score
publication](score-publication.md) gives the sources and each surface's answer
in that state.
