# Candidate runtime

Status: canonical | Last verified: 2026-11-23 (L714: configurable assistant turn-thread limit; L708: assistant Stop signal through Valkey; L704 `shell_command_invalid` is a recoverable tool result; L702 top-level `base_revision_id` on `write`; L699 carry-forward of Assistant changes; L700 `todo` tool retired)

## Conversation and permissioned writes

[Candidate Workspace](../apps/api/app/services/candidate_workspace.py) is selected
by the frozen `workspace_runtime="candidate_workspace"` policy. Retired
simulator types cannot regain access through stale policy, and assessment type
or workspace mode does not provide a fallback runtime.

The [assistant turn service](../apps/api/app/services/candidate_workspace_assistant_turn.py)
owns turn preparation, claims, cancellation checks, deadlines, and error recovery.
The [turn package](../apps/api/app/services/candidate_workspace_turn/) separates lifecycle,
events, replay validation, prompt inputs, tool execution, mutations, and reply persistence.
Its `loop.py` owns continuation through session-scoped read, glob, grep, question,
model-profiled mutation, and isolated shell tools. Initial immutable source
context uses the same caps as explicit reads. The file manifest lists revisions
and omits their bodies.
The shell has no network, bounded resources, a read-only source snapshot, and an
ephemeral working directory. It never falls back to host execution. Generated
files are validated and staged, not written into live artifacts.
An empty, NUL-holding or over-16,384-character shell command returns the tool
result `shell_command_invalid` to the model, and the turn goes on (L704).
Every other shell error ends the turn.

Carried source reads retain the latest current-revision result at each byte offset.
Other artifacts retain only their latest read.
A source preload removes only carried ranges that it fully covers.
A file whose current revision came from an applied Assistant change in an earlier
turn also carries the default `read` result, built from the turn-start workspace
snapshot, unless a carried or preloaded read already covers that content from byte zero.
A carried page that lies inside the default result is dropped.
The prompt serializes preloaded reads, carried reads and the visible workspace as a live tool
result does: non-ASCII characters stay as characters, so an `edit` can quote them.

Stop cancels model socket waits before and after headers. The stream reads the turn's Stop key in Valkey every 0.5 seconds
and checks the stored state in PostgreSQL every 5 seconds.
A running system DNS lookup can outlive Stop, with no stream, client, turn slot, or pump; its result cannot start a connection.

A turn terminates with a reply, a typed clarification, or one coherent Change
Set. Tool receipts and events commit with staged files or compiled mutations;
replay verifies identity and hashes instead of re-executing effects. Session
locking and unique sequence keys prevent duplicate conversation ordering.

Transactions and locks:

- A workspace message and its `workspace_message_appended` event commit in one transaction. Tool invocation requests, completions, failures, and compile-error receipts also commit with their events in one transaction.
- The repository holds the session row lock while it allocates stream positions. Tool close-out locks the session before invocation rows. Failure batches lock invocations by step index, then invocation ID.
- When a turn fails, the same transaction closes every `requested` tool invocation of that turn with `assistant_workspace_tool_failed` before `assistant_turn_failed`. If that write fails, orphan recovery retries it on a later conversation read or turn request. Event payload values and stored key order do not change.

Orphaned turns:

- Conversation reads terminalize unfinished turns when their start age reaches `ASSISTANT_TURN_ORPHAN_TTL` (15 minutes). The read, start guard, retry lookup, and conversation ETag share the expiry helper, which derives expiry from the start event's timezone-aware `occurred_at`.
- Expiry records `assistant_turn_failed` and closes requested tool invocations in the same transaction. Mutable sessions use `assistant_turn_orphaned`; closed sessions use `candidate_workspace_mutation_closed`. A streamed model call finds either stored failure at its next PostgreSQL check, within 5 seconds, and ends with that failure.
- The session row lock prevents duplicate terminals across polls, Stop, and completion. A completion that wins keeps its reply; an expiry that wins prevents late tool requests and replies. Tool requests recheck the terminal under the session lock before they write an invocation or event.
- The read rebuilds the conversation and returns the failure receipt, which offers one retry. On a closed session, the workspace mutation guard refuses the retry request. Retrying the original message creates one fresh turn through the failed-turn retry path and start guard, without duplicating the candidate message. Stop records `assistant_turn_cancelled` even without a live thread.
- Before expiry, conversation polls stay read-only. Active-turn ETags include expiry in both the hash and a readable suffix; unchanged polls return 304 only before expiry. Expired validators and changed versions rebuild the conversation. The terminal write changes the stream version. A body assembled across any write receives a non-reusable validator. Settled conversations keep their validators.
- The assistant-turn POST waits up to 60 seconds, then returns 202 `{kind: "running", turn_id}` only after the start claim commits (L607). Pre-claim waits and errors stay synchronous. Conversation polling delivers the outcome. A disconnect or ALB 504 does not terminalize a turn. The client hides the transport-failure card while the conversation's `active_turn` is the same request, and Retry posts nothing while any turn is active.

Turn progress (L530):

- The conversation read builds each turn's steps in [progress_view.py](../apps/api/app/services/candidate_workspace_turn/progress_view.py). A `model` step has a `heading` and a `tool` step has a `label`. Steps sort by step index, then start time.
- A finished model call comes from its `llm_call_records` row: `started_at` is `created_at` minus `latency_ms`, and `ended_at` is `created_at`. The stream slice selects the identity, step, latency, and heading columns only.
- The model call in flight comes from the live progress store ([model calls](model-calls-and-telemetry.md)) with `ended_at` null. It shows only after every durable step, and a durable row of the same step replaces it. So only the last live step can be open. An unreachable store logs `turn_progress_read_failed`, and the read returns the durable steps.
- Each `candidate_workspace_tool_invocations` row gives one tool step. A running tool in the live turn shows its active label. Every other tool step shows its finished label: the file it read or the files it changed ("Read a.md", "Proposed changes to a.md, b.md"), or else the past tense of its active label ("Planned work", "Asked a question", "Read a file", "Drafted changes"). A label that contains score, rubric, confidence, or reviewer, or that fails the output policy, falls back the same way. The read takes the whole `arguments` column and no results, because a jsonb cast fails on a NUL escape (#420).
- `active_turn.progress.steps` shows the running turn. Each ended turn adds one `assistant_turn` item at its start event's stream position, with `outcome` `completed`, `stopped`, or `failed`. Old turns get the item without a backfill. A stop before the turn started adds a `stopped` item at the stop event's position, with no steps and `started_at` and `ended_at` both at `cancelled_at`.
- An ended turn reads no live entry. A step that ran at the end of a stopped or failed turn keeps `ended_at` null; the client marks it stopped.
  - A model record created after the terminal event's `occurred_at` keeps its heading. It keeps `ended_at` null only when it is the last step; a later step means the call had returned before that step began. The record stays for accounting.
  - A stopped turn compares stream positions, because Stop takes its `occurred_at` before the session lock. A tool call whose finish event sits above the stop event, or that is still requested, was interrupted.
  - A failed turn compares times, because the failure close-out stamps `completed_at` at or after the failure's `occurred_at`. A tool call still requested, or finished at or after that time, was interrupted.
  - An interrupted tool step shows its finished label.
  - When no step exists, or the last step is a finished tool call, a model call ran at the end without a record yet. One model step with a null heading starts at the last step's end, or at the turn start. Its record, when it lands, takes the same place in the list, so the step count stays the same. A provider failure writes no record, so its step keeps the null heading.
  - No such step follows a failed tool call, which fails its turn, or the tool step limit, which fails the turn without another call. No such step follows a model step either: a turn that ends after a call returned (a refused tool, an output-policy violation, a repeated tool call, or a Stop before the reply is stored) writes no later record.
- Each read filters every heading with the candidate output sanitizer and policy check, for every persona. A rejected heading becomes null.
- The active-turn ETag also hashes the live entry, because a heading change writes no database row. A revalidation reads the newest started turn ID that has no terminal event from the event stream, and only then the live entry. A finished turn reads no live entry.
- `active_turn.activity` and the `assistant_activity` and `assistant_stopped` items are removed. The `assistant_turn` item replaces them.

Attached sources (L346, L531):

- A participant message can carry `attached_artifact_ids`: at most 50 source files of the session. The server stores the ids in the message metadata under that key and refuses a client `metadata` that sets it. An id that is not a source of this session, or an id sent twice, returns 422 `workspace_attachment_not_source`. An id attached to an earlier message is accepted again.
- Each attached id records `workspace_source_attached` with `artifact_id`, `message_id`, and `reattached` (true when an earlier message attached the same source). The message and its events commit in one transaction. The event is not scoring evidence. A replayed question answer records no second event.
- A turn uses the sources attached to the participant's messages up to and including the request message ([workspace_source_attachments.py](../apps/api/app/services/workspace_source_attachments.py)). The source preload holds only those sources, and the visible workspace JSON marks each source `attached: true` or `false`. A carried read of a source that is not attached is dropped.
- `read` of a source that is not attached returns the tool error `source_not_attached` with its path. `grep` and the shell skip those sources; `glob` still lists them. A `read`, `grep` or shell call without the attached set fails with `attached_source_ids_required`. The open-file line names a source only when it is attached. Outputs are read and written as before. One code path serves every scenario and organization.

Each API process uses a dedicated AnyIO limiter for synchronous assistant turns.
Set `AIW_ASSISTANT_TURN_THREAD_LIMIT` (`assistant_turn_thread_limit`) to control
its capacity. The default is 64 threads. The minimum is one.
A turn thread holds no database connection while it waits for the provider.
Its other work shares the API database pool, so raise the pool with the limit.
The default AnyIO pool has 40 tokens for other work. A retained task holds its
slot until the thread ends, including after a 202 response (L607). Detached failures log the turn ID
and exception class. The API lifespan drains retained turns before telemetry
providers shut down (L607). The container stop timeout still bounds this wait.
Database sessions close before each
provider call. The turn deadline starts when the endpoint receives the request,
before the limiter wait. Database pool timeouts and SQLSTATE 57014 or 55P03 run
the failure path, then reach the database error handler. Other database errors
return 503 `assistant_turn_provider_unavailable`. Cancelled or existing outcomes
returned during recovery take precedence over database errors. A failed recovery
write logs its exception class and SQLSTATE without SQL, parameters, driver
text, or traceback.

The mutation tool applies its Change Set in the transaction that completes the
invocation and turn. Under the session row lock it checks status, deadline,
paths, limits, collisions, base revisions, and hashes. The transaction commits
revisions, new artifacts, promoted outputs, the applied audit row, and one
system-produced `changeset_applied` event. `applied_at` is set; `decided_at`
stays null. A stale base or any write failure rolls back the whole batch and
produces a failed-turn receipt. Replay creates no second revision. There are no
active, Apply, or Discard Change Set routes; stored Change Set states and events
stay readable and rescorable. Model-facing instructions and tool descriptions
name no Apply step.

Compile errors use approved repair text for `write_file_no_op`,
`stale_base_revision`, and `base_revision_id_invalid`. All other codes keep the generic message.

Candidate Save requires the frozen direct-edit capability and an eligible
artifact (L148):

- A plain-string Save is eligible for the text formats by path extension (csv, html, htm, json, markdown, md, txt) and for any Output whose name ends in no known file extension and whose content is a string. The AI Assistant's new files are stored that way.
- The text after the last dot is an extension only when it is in the known list. The backend and the frontend keep the same list, and a test on each side pins it.
- `document_v1` is read only. Save and restore return HTTP 409 `format_retired`.
  Requests with the removed `document_transaction` field return 422.
- `output_html_v1` content saves only through an `output_transaction_v1` body. A `source_html_v1` source accepts no Save body (`artifact_read_only`).
- Save locks session before artifact, checks the latest revision, and appends candidate provenance. A conflict keeps the draft and exposes the latest version; there is no automatic merge or stale-on-save Change Set update. Save and submit serialize through the session lock.

Restore uses the same base revision/hash guard and `client_save_id` replay
boundary as Save. It copies an earlier revision's content into revision N+1,
keeps history, and records candidate attribution with reason `candidate_restore`
and event `artifact_revision_restored`. Only the event holds the source revision
ID. A missing source revision, including one in another artifact, returns 404;
Save keeps 409 for a missing current revision. Restore does not require direct edit.
Closed sessions, read-only artifacts, purged bodies, and unchanged content are
refused. Both revision CHECK constraints admit `candidate_restore` (migration
`20261004_0001_workspace_restore`; production one-shot
`deploy/aws/one-shots/workspace-restore.sql`, which guards `20261001_0001_job_trace`
and advances the Alembic version).

Conversation Change Sets include `changed_artifacts` from applied revisions in
the same session-scoped stream snapshot. Each read loads the artifact list once.
Deliverable progress includes matching files held by other slots in
`linked_elsewhere`; those files stay ineligible for selection. The proxy
keeps the ineligible-file error code. Artifact detail reads record an open
trigger: `assistant_update` for automatic refresh, otherwise `candidate`.

Exact-selection replacement requires matching text at the supplied UTF-16 span
or one unambiguous anchor relocation. Missing or ambiguous anchors fail with a
sanitized diagnostic instead of editing a guessed location.

The Assistant `edit` tool takes `old_text`, `new_text` and an optional
`replace_all`. It applies exact-text replacements to writable string formats.
`patch` takes exact-text hunks or a staged output. `write` replaces complete
text. A `write` call may carry `base_revision_id` at its top level, next to `files`
(L702). A file entry for an existing file that has no id of its own takes it. An
entry with a different id is refused (`changeset_arguments_invalid`). An entry
that creates a file or promotes a staged output ignores it. `edit` and `patch`
refuse a top-level id.
No tool compiles document operations or Markdown into `document_v1`.
A resolved `document_v1` artifact returns `format_retired`, including a
stored change set or a shell write. A refused entry refuses the whole call.
Entries on one path apply in order and produce one `update_artifact` operation.


Limits: stage B refuses each document whose view does not compile back to the
stored blocks. Examples are a paragraph whose text reads as Markdown structure
in the view (it starts with `# ` or `- `, or holds text between two `**`, as
in the plain text `a **b** c`), an empty
paragraph, a list item with a level above 0, and an email with a header block
after a body block. A `write` of inline code or a code fence can store such a
paragraph. On such a document, a text-mode entry applies only when stage A
decides it and accepts `new_text`: the view has no occurrence of `old_text`,
or the trial run shows that the two views name the same places. A block-text
match alone is not sufficient. Otherwise, the assistant can replace the file
with a `write`. When the trial run is refused for size (`document_invalid`),
stage B decides the entry, also when the real `new_text` fits. Then a plain
edit gets block IDs as a `write` gives them, or stage B refuses it.

Stage A limits: the literal-safe check reads `new_text` alone. The text around
a match can combine with `new_text` into Markdown that a later `write` of the
projection parses differently, for example a lone `*` next to an existing `*`.
A stage A call that changes text and then changes it back can drop a mark that
straddles the match, and the call still applies.
An empty `new_text` that replaces all text of a heading or a list item leaves
an empty block, and a later `write` of the projection stores its marker as a
literal paragraph.

Cancellation and completion compete through a locked terminal boundary. A
successful stop leaves a durable stopped receipt, no orphan reply or Change Set,
and no retry for that cancelled turn. A later new message starts a new turn.
Failures produce a sanitized receipt with one retry of the original request;
retry uses the same transaction guards and never duplicates the candidate message.

Invalid question arguments return an error result to the model. The `todo` tool is
retired (L700): the Assistant does not get it, and a `todo` call fails the turn as any
call to a tool that is not offered does. Stored `todo` calls stay readable: an ended turn
keeps its step label, and a resumed turn replays a completed call.
Fatal errors still end the turn, and the 24-step cap bounds retries.

Quick retries in a turn:

- They repeat only the current model request at every step, including text continuations and resumed turns. Earlier tools stay completed; a quick retry never restarts the turn or repeats a tool.
- The retry budget is `assistant_turn_request_timeout_seconds` (480 seconds by default, L607), counted from the turn deadline start. Limiter queue time, setup, model calls, and retry waits consume that budget. The budget limits retries; first attempts keep the configured turn timeout.
- The stale window is the greater of 90 seconds or turn timeout plus executor timeout plus 15 seconds (currently 515 seconds, L607). A retry therefore ends at least the executor timeout plus 15 seconds (currently 35 seconds) before a re-posted turn can claim a resume.
- A retry's request timeout is the smaller of the call's normal timeout and the turn's remaining budget, measured again after the wait. At least five seconds must remain, matching the provider's minimum request timeout. A turn the person stops sends no retry.
- The turn buffers model text until completion, including text continuations.

## Assistant persona

See [Candidate artifacts](candidate-artifacts.md#assistant-persona).

## Artifacts and submission

See [Candidate artifacts](candidate-artifacts.md#artifacts-and-submission).

## Telemetry and dictation

See [Candidate artifacts](candidate-artifacts.md#telemetry-and-dictation).
