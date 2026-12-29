# Candidate artifacts

Status: canonical | Last verified: 2026-12-29

## Artifacts and submission

The Assistant compares participant saves to the request in session event order.
A save that arrives after the initial snapshot counts as later. The first
conflict blocks further changes in that turn, including on worker resume.
The turn preserves the participant’s edit and asks which change to keep.
The final atomic write checks the base revision again. If a save races
with that check, the entire change rolls back. The Assistant receives
the same stale-revision result as during compilation. It can read the new
revision and retry. The overlap check still applies to that retry.

The experimental `generic_v3` Assistant distinguishes a change already made,
an independent edit it can apply, and a conflict that needs a choice.
Every persona can receive `user_diff` on a stale save or an overlap.
On a stale save, the Assistant must preserve the participant's changes,
including removals, when it retries. On an overlap, the Assistant must
describe the alternatives and ask which change to keep. The prompt pack
version covers all personas.

In the diff, minus marks removed text, plus marks added text and `@@`
separates changes. The diff omits positions. The result can shorten long
text with an explicit byte notice. A diff gives no read credit. A proposal
that succeeds on the first try produces no diff.

For stale saves, the server checks the affected outputs in the current
session. A path must resolve to one writable file and the given base must
belong to that file. The diff appears only in the next model request.
For an overlap, the tool stores the first conflict with its diff and
saved context. Retries and worker resumes repeat that result. The session
event log contains neither the diff nor the saved text.

For a stale edit or write to one output, the experimental Assistant can
include the current file in the next model request. This requires a complete
read of the specified base in the same turn, a matching file and path in
the session, a writable output, and a complete new body within the tool
result limit. Otherwise the error still requests an explicit read. The
stored stale error and the event log omit the extra text. The replay record
retains the exact request that included the file, as for an explicit read.
Each resumed request checks visibility and the current revision again.
This creates no new read action or scoring event.

The guard compares the request-time file with the current save, then
compares that save with the proposal. Both comparisons use positions in
the saved file. A unit is a plain-text line, a complete HTML text element
with its inline content, or a separate structural tag such as `</tr>`.
An edit the participant undid leaves no range to protect.

A successful write ends its turn. A retry of an earlier failed request
can span a write from another turn. For comparison only, the guard applies
that write to the earlier baseline if it is separate from the participant's
edits. This keeps surviving participant corrections protected and excludes
the Assistant's own changes from the diff. If the write overlaps those
edits, the guard keeps the earlier baseline. The diff can then contain
both authors' changes and the retry can still stop on an Assistant edit.

An overlap blocks the whole proposal across all files. A replacement
or deletion overlaps if it changes a saved unit or crosses a gap left
by a deletion. An insertion overlaps inside a changed range or at a
deletion point. An edit that adds more units than it replaces conflicts
if either edge touches a deletion point or only separators lie between
that edge and the point. The three separators are a blank line, `</tr>`
and `</section>`. For a removal, `saved_text` shows the nearest unit
that carries text on each side of the gap, where one exists.

Rewriting only the neighbor of a deleted paragraph, row or slide is
allowed. If the Assistant also adds one there, it must ask the participant
which change to keep, even when the addition contains new text.

The Assistant can add a paragraph, row or slide immediately before or
after one the participant added. A shared separator can belong to either
neighbor. The guard aligns it at the saved boundary.
Slide numbers follow document order. Renumbering alone leaves the slide
unchanged.

The guard checks positions only. Deleted wording or an element ID can
reappear elsewhere. Inserting the old value immediately before an in-place
correction is allowed. Moving a section that contains the correction can
conflict even if the text survives. Two identical lines can leave the
deleted copy's position unknown. The guard treats the ambiguous span
as changed and can miss an insertion at its edge. Adding a heading and
rewriting the line beside a deletion can look like one expanding edit
and trigger a conflict. Deleting the last line makes an append at that
gap conflict.

A selection in History binds the element to its saved revision. The
current element can already have changed before the request.

For each existing file, a whole-file write must supply the current
`base_revision_id`. The compiler rejects a missing or stale revision before
applying any file in that change. A new or staged file has no base revision.
The schema is shared with new files, so the compiler enforces this condition
after resolving the path. This applies to every Assistant persona.

The generic Assistant can replace an existing file only after it receives
the full text of that revision. The server checks current reads in the
prompt and tool results from this turn, including resumed steps. A grouped
read counts for each file it returned. Pages can arrive in any order.
A complete file returned with a stale revision error counts only for
the request that includes it. A restarted worker cannot assume the
model saw that temporary copy.
If a byte range is missing, the whole change waits for a new write. The
tool returns the path and first unread byte offset. An exact edit can
still replace a small passage. This check adds no model call to a write
that already has the file.

The validated deck renderer and the HTML deck v1 contract are in [HTML deck v1](deck-html-v1.md).

Two formats carry HTML deliverables and sources:

- An `output_html_v1` Output is a document, email, or deck profile. The candidate types on the rendered page, and the AI Assistant edits the same HTML by element ID. Both paths run one validator ([output HTML v1](output-html-v1.md)).

Submit:

- A session frozen on a retired protocol refuses submit, repeat submit, appeals and workspace writes with 409 `scoring_protocol_retired` before any freeze or write. The freeze, the sweep, the healer, run close and the autorevoke skip it, so it stays `active`. A snapshot without a `flow_config` mapping is malformed, not retired: it keeps its malformed-snapshot errors, and the freeze paths skip it too ([scoring lifecycle](scoring-lifecycle.md)).

[Timebox enforcement](../apps/api/app/services/session_timebox.py):

- The server records each pause and resume as a session lifecycle event. It pairs events in stream order. A negative interval counts as zero.
- An open pause stops the clock. The session has no deadline until it resumes. Each closed pause extends the deadline by its duration.
- The session lock orders pauses, assistant starts and saves. An active turn blocks pause. A pause blocks candidate writes and assistant starts. Submit returns `candidate_session_submit_paused`. Other writes return `candidate_session_paused`. Both return HTTP 409.
- The timebox sweep checks expiry again under the session lock. Run close submits started work. At the 24-hour journey limit, the server submits every attempt whose timer started, even if the timer is paused. It sets `submit_source` to `autorevoke`. Only attempts whose timer never started can be voided at that limit.
- An artifact open event can land just after a pause starts, so first-action readers ignore events timestamped during a pause.
- Scoring subtracts pauses before the first action. Staff and employer views omit pause events. Each pause moves the deadline staff see after the candidate resumes.
- Mutation routes reject terminal sessions, with distinct revoked/void handling; read-only previews do not append closed-session telemetry. Endpoint checks alone do not eliminate every in-flight mutation race; each write path still needs its transaction boundary.

[Assessment autorevoke](../apps/api/app/services/assessment_autorevoke.py) enforces L310:

- Rows whose session is `submitted`, `scored`, or `void`, rows whose open session the freeze skips (a retired protocol or a malformed snapshot), and never-launched Task 1 invitations, are not expired. The dry run counts by the same rule.
- The sweep, request path and study entry recheck the current participant's journey deadline under the session lock before submitting work at that deadline. An expired task timer can still trigger submission before the journey ends.
- An operator or organization admin can [reset an employee's first task](../apps/api/app/services/employee_reset.py) after automatic closure. A trusted `session_started` blocks reset even during the 180-second tour window. The start append checks the locked session and refuses a void or finished session.
- A reset keeps the session and personal link. While `employee_reset_pending` is set and `launched_at` is null, the journey expires at the link end, 14 days after reset. The first relaunch or start in an open tab sets `launched_at` and clears the marker in the same transaction. The 24 hours run from that time. Later clicks leave this time unchanged.
- An expired launch checks the stored link end under the participant lock before adding `expired_at` to the current metadata. Automatic closure keeps the employee link digest in an inactive form in `launch_token_hash`. Reset refuses a mismatch. Older closures discarded the digest, so reset can only derive the link again with the current secret.
- Each automatic closure commits `revoked_at`, its `revoke` audit record and, for a linked session, its `session_voided` event in one transaction. If staff reset the task before the second transaction, that transaction leaves the reopened task unchanged.
- The sweep retries open review items on automatically closed sessions and repairs older closures with a missing audit. Repair counts only records created at or after the current `revoked_at`. Reset and staff revocation make the same repair before changing the closure. A staff revocation replaces the automatic actor and reason, keeps both audit records and blocks reset.

Run closure serializes against launch and participant creation. Revocation is
durable and retries heal interrupted session-void, audit, or queue projections.
Voided sessions leave candidate access and eligible operational/scoring counts;
historical analytics completion events stay historical telemetry.

## Telemetry and dictation

Code: `apps/api/app/services/workspace_dictation.py`, `apps/api/app/events/envelope.py`.

## Assistant persona

The `generic_v3` instruction blocks ([assistant_generic_v3.py](../apps/api/app/services/assistant_generic_v3.py)):

- They name no deliverable type, except the rule that a plain text file linked to an email slot is submitted as written: the Files and slots block refers to "the file the user will submit for each slot" (L179).
- The workspace-actions block offers the question card for any decision the person has to make. It does not tell the assistant when to act or when to ask, with one exception: a document changes only on the person's request for a change. A decision or an answer in chat, including one that answers the assistant's question, gets a one-sentence confirmation and no file change.

The generic Assistant takes one file list for the first model request after
claiming a turn. The open file, revision IDs, attached source contents and
carried reads use that list. Submission slots use the metadata and lineage
checks from the progress poll. Conversation history validates the message
and change events without building display labels for tools. Each later
tool read fetches current revisions again.

The `generic_v3` [read tool](../apps/api/app/services/candidate_workspace_read_tool.py) can read two to four distinct paths in one invocation. It uses one workspace snapshot and checks visibility and source attachment for each path. The result lists each file or error in request order. All entries share the 64,000-byte limit, including the JSON envelope. A truncated file continues with a single-file read at the indicated byte offset. Later turns carry only successful reads of current revisions that remain visible and authorized. A smaller partial result never replaces a more complete read at the same offset.

The generic Assistant supplies the change note in the required `note` field of
`write`, `edit` and `patch`. The turn shows one note after a successful change. These
schemas accept only inline file content. They omit staged outputs and the
option to supersede pending changes.
The smoke provider follows the same schema.
