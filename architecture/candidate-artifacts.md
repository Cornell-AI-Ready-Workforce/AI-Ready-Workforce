# Candidate artifacts

Status: canonical | Last verified: 2026-11-18 (L702: experimental rule blocks removed; split from candidate runtime; document_v1 writes retired)

## Assistant persona

The assistant prompt is selected by the frozen `assistant_persona` in the
instrument snapshot:

- `None` (legacy) keeps the assessment-framed single user message; its workspace action text and the shared tool descriptions follow the flow without Apply.
- `generic_v3` sends a system message and one user message. The system message holds the role ("You are the AI assistant in the {company} workspace ...", `company` from the frozen attempt) and the instruction blocks: style, grounding, workspace actions, files and slots, change note, and examples. It holds no data. The user message holds the workspace context, the conversation window, and the request, with the person's message last. Neither message has rubric, brief, stage, runtime, other-task, or assessment wording.
- The v3 workspace JSON lists the files and the deliverable slots with their linked file. The person links a file to a slot; the assistant cannot.

The generic_v3 instruction blocks:

- They name no deliverable type: the Files block refers to "the file the user will submit for each slot".
- A question answer reaches the model as the agent question, every option offered (label and description), and the picked option in the same form, or the free text verbatim. The stored message, the API response, and the chat bubble keep the label only.
- The workspace-actions block offers the question card for any decision the person has to make. It does not tell the assistant when to act or when to ask, with one exception: a document changes only on the person's request for a change. A decision or an answer in chat, including one that answers the assistant's question, gets a one-sentence confirmation and no file change.
- The grounding block keeps the person's terms for the items they name. The style block caps a chat reply at 200 words unless the person asks for detail.
- The system message says the assistant reads the shared files the person attaches. The files block tells it to use the attached sources and, when an answer needs another source, to name that file and ask the person to attach it.

The conversation window is the newest 24,000 characters of messages and change
notes. It drops whole entries from the oldest end; when the newest entry alone
is longer, code keeps its tail. A cut window starts with a note that earlier
messages were cut. The events that a turn writes after preparation carry
`history_truncated`. The start and retry-request events leave it out, so a
duplicate request writes the same claim and gets the stored outcome. Older
turns can also carry it on the start event. A turn cancelled or orphaned before
any later event records no value.

A `generic_v3` family cannot activate unless every attempt names a company. The
persona id rides on every `assistant_turn_*` event payload. Reasoning effort
comes from the tenant AI policy, not from the prompt code.
The legacy `POST /v1/sessions/{id}/assistant/message` endpoint rejects v3
sessions with 409 `assistant_persona_unsupported_endpoint`.

## Artifacts and submission

Artifact rendering is content-first: a declared `document_v1` payload must
validate and renders as a semantic document or email. Malformed
semantic content fails rather than falling back by extension. Other supported
formats use explicit Markdown, CSV, workbook, HTML, and plain-text dispatch.
New writes refuse retired document presentations with `document_presentation_unsupported`.
They refuse `table_cell` blocks with `document_block_unsupported`.
Email From/To/Cc/Bcc/Subject/body are editable; date is system-owned. Source links
use stable material IDs. Other HTML (`html_text`) uses an empty iframe sandbox, restrictive CSP, and
no-referrer policy; Markdown does not enable raw HTML.

The validated deck renderer and the HTML deck v1 contract are in [HTML deck v1](deck-html-v1.md).

The server resolves every artifact's format through one format registry
([workspace formats](workspace-formats.md)).
Artifact and revision payloads carry three server-resolved fields: `format`,
`format_editable` (the Save guards accept a save body for the revision), and
`read_only` (the candidate cannot save now). A stale-revision 409 carries them
in `current_revision`. The frontend format registry
(`apps/app/components/candidate/cowork/formats/`) picks the view, the editor, and
the Add to chat anchor from `format`; `read_only` decides whether Save is
offered. Within the text and data formats, the path extension still picks the
Markdown, CSV, workbook, sandboxed HTML or raw text view (L148). Each revision
stores its `format`, so a purged body keeps it.

Two formats carry HTML deliverables and sources:

- An `output_html_v1` Output is a document, email, or deck profile. The candidate types on the rendered page, and the AI Assistant edits the same HTML by element ID. Both paths run one validator ([output HTML v1](output-html-v1.md)).
- A `source_html_v1` Source is free, pack-authored HTML and stays read-only for the candidate and the Assistant. It runs in an iframe with `sandbox="allow-scripts"` and a CSP that blocks network access. A selection in the frame reaches **Add to chat** over a challenged `postMessage` bridge and becomes a quote context item. The Assistant reads the source's extracted text, never its HTML ([source HTML v1](source-html-v1.md)).

The [deliverable projection](../apps/api/app/services/cowork_brief.py) replays
system seed and candidate selection events into at most one artifact per slot
and one slot per artifact. Eligibility excludes artifacts held by other slots.
Replay ignores a selection of a file that another slot holds at that point in the
replay, and keeps the receiving slot's prior selection.
Seeding is idempotent and keeps later candidate choices. Seeded artifacts
must match their frozen slot lineage; unbound editable artifacts may fill any
slot. Read-only Sources and generated evidence are ineligible.

Submit:

- Submit resolves the current selections server-side, validates lineage, and freezes revision IDs and content hashes before session/scoring mutation. It accepts linked work regardless of content, including untouched drafts. It never trusts a client-assembled artifact body.
- It refuses an unlinked slot (`candidate_workspace_deliverable_unlinked`) and one file in two slots (`candidate_workspace_deliverable_duplicate`) with 409 before any mutation (L146).
- A session frozen on a retired protocol refuses submit, repeat submit, appeals and workspace writes with 409 `scoring_protocol_retired` before any freeze or write. The freeze, the sweep, the healer, run close and the autorevoke skip it, so it stays `active`. A snapshot without a `flow_config` mapping is malformed, not retired: it keeps its malformed-snapshot errors, and the freeze paths skip it too ([scoring lifecycle](scoring-lifecycle.md)).
- A repeat submit adds no event. On a submitted assessment session it adds a missing score job or participant `submitted_at` mirror, which an older build could leave missing, and returns the submit-owned job. A scored session without that job returns 409 `assessment_score_job_missing`.
- Deadline and run-close freeze use the same selection without the refusal: every linked eligible file is frozen as it stands, including untouched system-linked seeds, and an attempt with no linked file submits the empty-attempt marker.
- Every cowork session is `expired` at the deadline instant, and the next candidate read, progress poll, debrief read, or score-job read freezes it and submits the last saved state (L616, which amends L151). An empty slot stays empty.
- A selection write takes the session lock and rechecks mutable status and the deadline under it. It is refused with `candidate_workspace_mutation_closed` once the status is frozen, and with `candidate_session_time_expired` at or after the deadline. The frozen set is therefore fixed at the status commit.
- The interrupted-freeze healer repairs a session that an older build left `submitted` without its `session_submitted` event. It rebuilds the event from that same selection, with links, revision IDs, and content hashes. It labels the event `time_expired_freeze` or `run_closed_freeze` whatever the `submit_source`, also for a participant submit. Outside run close, an untimed session without the event has no healer.

`final_response` renders each frozen deliverable under `## Deliverable:` and
`### Artifact:` headings. A stored `document_v1` body keeps its Markdown projection, so the scorer,
coaching, and reviewers read the
memo text. A `deck_html_v1` body uses `deck_html_to_markdown`, and an
`output_html_v1` body uses `render_output_markdown`; each is the format's
`submission_markdown` projection. Submit, deadline freeze, and the
interrupted-freeze healer use the same projection. Sessions
submitted with the older indented block-JSON body keep it unchanged, because
evidence hashes and reviewer highlight offsets point into the stored text. The
employer report renders submitted documents from their stored blocks, and the
reviewer console shows such a body's block text and translates highlight
offsets back to the stored text.

[Timebox enforcement](../apps/api/app/services/session_timebox.py):

- The deadline derives from an immutable server anchor and frozen duration. Normally the anchor is `session_started`. Fresh Task 1 sessions defer it until server-observed tour termination, capped at three minutes after start, then persist `session_timebox_started`. Reload cannot restart the clock.
- At the deadline every candidate mutation, selection and submit included, is refused with `candidate_session_time_expired` (L616). Expiry finalizes eligible committed work on reads and through per-tenant `session_timebox_sweep` jobs.
- Workers enqueue sweeps every `session_timebox_sweep_interval_seconds` (default 60). One reusable job row per active organization bounds queue growth; each cycle keeps monotonic attempt numbers. The tenant worker principal scopes session reads, excluding previews and sessions without a deadline. The status CAS prevents duplicate submissions and scoring jobs.
- [`session_finalization.finalize_submission`](../apps/api/app/services/session_finalization.py) finalizes a submission in one tenant transaction under the session row lock. It writes the status transition after the selected-revision check, the defense child session and its `defense_session_created` event, `session_submitted` and `final_response_captured` (and `session_time_expired` for a deadline freeze), the submit-owned score job, and the participant `submitted_at` and `score_job_id` mirror. A failure at any write rolls back all of them. Manual submit, deadline freeze, run close and the worker sweep call it. The healer, a repeat submit and the debrief score heal call it in repair mode on a submitted row. A repeat submit on a row that turned `scored` after the read returns its submit-owned job and inserts nothing; one that turned `void` answers as a fresh request (410 for a revoked participant). A retry or a concurrent second submit adds no second event or job: the status CAS admits one writer, the job idempotency key allows one job, and the event types are unique. Lock order: the session row, then the job and participant rows. Both revoke paths (`revoke_assessment_participant` and the revoked-projection repair) take the same order on one connection: the session row, then the participant row. Every revoke writes the void and `session_voided` on that connection, in the transaction that revokes the participant, so a submit that waits on the session row answers 410 and writes nothing. The review item and the autorevoke audit row follow that commit, because they write on their own connections. No submit effect commits alone. The clock anchor `session_timebox_started` is not a submit effect: reads also write it, it is idempotent, and it can commit before a refused or failed finalization. The research segment classification job, analytics, the digest refresh and the audit row run after the commit. Manual submit and the freeze side effects enqueue the segment job; the repeat-submit repair and the debrief heal enqueue none. The enqueue returns without a job and without an error when a revoke voided the session after the commit. A crash between the commit and the enqueue loses that session's segment job.
- Sweeps revisit timebox and autorevoke assessment submissions without any score job, using the reconciler quiet period. Per-session failures produce sanitized warnings and result counts; session-list failures use normal job retries.
- `submit_source` records `participant`, `timebox`, `autorevoke`, or `run_close` with the winning submission. Older submitted or scored sessions default to `participant`; authoritative lifecycle events identify `timebox` and `run_close`. Historical timeout events cannot distinguish autorevoke from candidate reads.
- Mutation routes reject terminal sessions, with distinct revoked/void handling; read-only previews do not append closed-session telemetry. Endpoint checks alone do not eliminate every in-flight mutation race; each write path still needs its transaction boundary.
- [`session_writes.transition_session_status`](../apps/api/app/repositories/session_writes.py) owns the declared status edges: mutable to `submitted`, `submitted` to `scored`, and any status to `void`. It is a conditional UPDATE on the status the writer read, and it returns applied or the current status. Candidate submit and timebox freeze use it; a refused submit returns 409 `candidate_session_mutation_closed`, or the revoked 410 when the row is `void`. Submit merges its policy keys into the locked policy. A whole-snapshot `save_session` sends a status change through it and raises when it is refused. A void writes only `status` and `updated_at`, and nothing over a row that is already `void`, so a revoke cannot restore a `final_response` that scoring cleared. A staff mode change writes only `policy.assistant_mode`. A notice acknowledgement writes `notice_delivered_at` and `updated_at`, and only while `notice_delivered_at` is null. The raw-content purge writes only `final_response` and `updated_at`. None of these can overwrite a status committed after its read. Score finalization (`finalize_score_session_materialization`, already conditional under a row lock) and the preflight void still write status outside it.

[Assessment autorevoke](../apps/api/app/services/assessment_autorevoke.py) enforces L310:

- The journey clock is the Task 1 participant's `launched_at`; `ASSESSMENT_JOURNEY_TTL_HOURS = 24` applies to every run. After it, launch, candidate-session access, and Connect study entry return the revoked 410, and debrief provisioning creates no Task 2. Launch and study entry first refuse an open session frozen on a retired protocol with 409 `scoring_protocol_retired` ([scoring](scoring.md)).
- Rows whose session is `submitted`, `scored`, or `void`, rows whose open session the freeze skips (a retired protocol or a malformed snapshot), and never-launched Task 1 invitations, are not expired. The dry run counts by the same rule; an operator revoke is unchanged. An expired timebox freezes first, so a frozen session keeps its result.
- Each worker enqueues one `assessment_autorevoke` job per organization every `assessment_autorevoke_interval_seconds` (default 3600). The job id derives from the tenant id and UTC hour, so it deduplicates enqueue attempts across workers, retries, and restarts: each tenant has at most one autorevoke job per UTC hour, with the normal lease and retries. Organization ids are listed outside tenant scope; each job runs under the tenant's worker principal.
- The job revokes the participant through the manual revoke path, with actor `system:assessment_autorevoke` and reason `autorevoke_24h`. It voids the session only from a mutable status, and the void and the revoke commit in one transaction. Its audit row follows that commit and uses role `system`.
- `scripts/autorevoke_assessment_sessions.py` runs the same sweep by hand (`--dry-run` only counts).
- Open entry after 24 hours revokes the expired row and starts a new attempt. Connect re-entry after a revoke finds the participant by `launch_metadata.external_ref.participant_id` within the tenant and run, so the rotated token hash creates no new participant.

Run closure serializes against launch and participant creation. Revocation is
durable and retries heal interrupted session-void, audit, or queue projections.
Voided sessions leave candidate access and eligible operational/scoring counts;
historical analytics completion events stay historical telemetry.

## Telemetry and dictation

Client paste, visibility, and focus events use a closed payload schema, strict
nonnegative counts, and server-assigned `client_observed` trust. They contain no
clipboard text and are excluded from scoring projections and model prompts.
Collection follows the durable attempt clock, not a browser-invented start.
Derived hidden durations use ordered offsets and clamp at submission.

[Dictation](../apps/api/app/services/workspace_dictation.py) is a separate unsent
composer aid. The server resolves `off`, `internal_test`, or `participant`; a
client cannot upgrade the mode. Recording receipts lock the session before the
provider call. Raw bytes and exact transcript are retained only with opt-in and
without a session purge marker; otherwise only hashes and operational metadata
remain. Dictation never enters oral-response storage, derived exports, or
scoring evidence. A purge marker prevents in-flight transcription from restoring
cleared content. Oral uploads and workspace dictation run in the request thread
pool. Oral uploads use bounded reads before they enforce the 8 MiB dictation limit and reject larger audio with 413.
Both paths transcribe with `gemini/gemini-3.5-transcribe` (gateway alias
`nto.gemini-3.5-transcribe`, L387), not the assistant model.
