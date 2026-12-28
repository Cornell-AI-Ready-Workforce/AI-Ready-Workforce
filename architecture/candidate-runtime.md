# Candidate runtime

Status: canonical | Last verified: 2026-12-26

## Conversation and permissioned writes

A turn terminates with a reply, a typed clarification, or one coherent Change
Set. Tool receipts and events commit with staged files or compiled mutations;
replay verifies identity and hashes instead of re-executing effects. Session
locking and unique sequence keys prevent duplicate conversation ordering.

A recoverable change refusal commits its preparation request, failure and
completed tool receipt together. If a duplicate reads newer receipts than the
active turn's events, it reads both again once before validating the turn.
If the event count has advanced but still trails the receipts, the duplicate
reports that work continues. A stationary stream still undergoes validation.
An expired turn can use its single retry after an interrupted preparation
only when the unfinished request matches the last mutation and precedes
expiry. A completed refusal still requires both preparation events.

Orphaned turns:

A turn can expire after 15 minutes and one full window without progress.
The window covers a model call, a tool call and a 15-second margin, with
a 90-second minimum. Each tool request, tool outcome, change preparation
or resume claim for this turn and request restarts the inactivity window.
Polling, a new user message and other turns cannot extend it. The
conversation validator expires at the later deadline. Settlement checks
the same events again under the session lock. A resume claim also checks
for newer work, completion or cancellation before it starts a second worker.

Turn lease:

The API process that runs a turn renews a Valkey key for it every 10 seconds.
The first renewal precedes the start event. When the last renewal is 45 seconds
old, the process counts as gone: the next conversation read or turn start settles
the turn as `assistant_turn_orphaned`, with the normal single retry. The key's own
countdown gives its age, so host clocks do not matter. The conversation
validator expires at the earlier of this deadline and the 15-minute deadline.
A resume claim is refused while the lease is fresh.

A missing key or an unreachable store proves nothing, and the 15-minute rule
stands; the validator then lasts at most 45 seconds, so that a key that appears
later is seen. A process that cannot renew for 20 seconds records `turn_lease_lost` in
the session events and stops renewing. That turn also keeps the 15-minute rule.
Settlement reads the event and the key again under the session lock. One case
remains: a live process that for 45 seconds is suspended, or reaches neither
Valkey nor PostgreSQL, can lose its turn. The terminal check then rejects its
late reply, so the conversation never gets two.

On an ordered stop the API finishes its running turns for up to 120 seconds,
the ECS `stopTimeout`. A turn that needs longer ends with the process and is
settled 45 seconds after the last renewal.

- The session row lock prevents duplicate terminals across polls, Stop, and completion. A completion that wins keeps its reply; an expiry that wins prevents late tool requests and replies. Tool requests recheck the terminal under the session lock before they write an invocation or event.

Turn progress (L530):

- `active_turn.activity` and the `assistant_activity` and `assistant_stopped` items are removed. The `assistant_turn` item replaces them.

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

Quick retries in a turn:

- They repeat only the current model request at every step, including text continuations and resumed turns. Earlier tools stay completed; a quick retry never restarts the turn or repeats a tool.

- The turn buffers model text until completion, including text continuations.

## Artifacts and submission

See [Candidate artifacts](candidate-artifacts.md#artifacts-and-submission).

## Telemetry and dictation

See [Candidate artifacts](candidate-artifacts.md#telemetry-and-dictation).
