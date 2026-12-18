# Candidate artifacts

Status: canonical | Last verified: 2026-12-18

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
Other personas keep their existing recovery instructions. The prompt pack
version identifies the complete set of instructions across personas.

For a stale edit or write to one output, the experimental Assistant can
include the current file in the next model request. This requires a complete
read of the specified base in the same turn, a matching file and path in
the session, a writable output, and a complete new body within the tool
result limit. Otherwise the error still requests an explicit read. The
stored error and the event log omit the extra text. The replay record
retains the exact request that included the file, as for an explicit read.
Each resumed request checks visibility and the current revision again.
This creates no new read action or scoring event.

The comparison follows the participant's saved insertions, corrections,
deletions and changes of order. It aligns unchanged lines and HTML elements
in sequence, even when the files have the same line count. A line that
shifts because the participant added or moved a line above it stays editable.
Changing or dropping a saved edit, or undoing a move, blocks the whole
proposal across all files. The conflict identifies the saved edit or the
current neighbors of the deletion.

Inserting into a gap the participant left, filling a blank left by a
deletion, or reusing a deleted element ID restores a removal. If the last
copy of a nonblank line or HTML text element disappeared, inserting that
content elsewhere also restores it, even under a new ID. A substitution
in a separate passage can use the same words. A replacement element with
its own ID occupies its position, so a new sibling with a fresh ID can
repeat the former wording. If other copies remain, the Assistant can add
another copy away from the deletion or correction. For example, a new
agenda item can use the same placeholder as other items while the corrected
date stays intact.

The Assistant may move a new line the participant saved if the exact text
occurs once in each version. A blank or repeated line can move with both
neighbors when the three lines form a unique new block. Moving a correction
and restoring the value it replaced at its old position is a conflict.
When repeated lines hide the location of a change, the Assistant protects
every possible position. A selection in History binds the element, so a
participant can ask to restore older wording. The selected quote belongs to
its saved revision. The current element can already have changed before the
request.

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

- Rows whose session is `submitted`, `scored`, or `void`, rows whose open session the freeze skips (a retired protocol or a malformed snapshot), and never-launched Task 1 invitations, are not expired. The dry run counts by the same rule; an operator revoke is unchanged. An expired timebox freezes first, so a frozen session keeps its result.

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
`write`, `edit` and `patch`. The turn shows one note after a successful change. Without
a shell, the Assistant receives only inline file operations. Staged outputs
and the option to supersede pending changes are omitted from those schemas.
The smoke provider follows the same schema.
