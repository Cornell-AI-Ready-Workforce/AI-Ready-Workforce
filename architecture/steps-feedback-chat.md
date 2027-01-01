# Steps feedback chat

Status: canonical | Last verified: 2027-01-01

The feedback reader and reply worker each use one repeatable-read snapshot
for the first served feedback, its exact score and the evidence packet.
The reply worker also reads the message history in that snapshot. It holds
the session lock against content purge until it has read those inputs and
releases the connection before calling the model.

Deliverable roles:

- `steps_v1` scoring reads the frozen roles. A submitted deliverable without a role fails with `steps_evidence_role_missing`.

Question answers (L181):

- An option the person selects counts as a request for the content it names (L194). Chat and tip checks describe it as a choice (L181). An option the AI offered alone cannot establish a requirement.

Tip check:

- Chat accepts the Steps record for the served score run. The writer receives the served cards, messages, sources, files, events and shown scores. The tip checker and repair receive the relevant steps, messages, sources and files.
- The model schemas exclude plan items and their IDs. An unexpected response field fails validation. The saved feedback and event contracts keep their existing nullable fields.
- The chat, tip checker and repair see the same [content conditions](scoring.md#advice-on-content) as the card writer on each relevant move. Only the new-content step (`des_3`) requires an addition beyond the task brief. An unrequested source detail can count. Selecting an open choice cannot count as that addition.
- The checker and repair can cite earlier revisions. Text in a revision can establish what a file said then. An edit can support a move review only when the quote occurs in the revision and in the added words. Chat applies the [card writer's comparison](scoring.md#card-praise) to the visible document. A retained phrase alone cannot establish authorship. Local checks keep the surrounding new statement available and send no list of matches to the readers. A restore supplies no new words.
- A claim that a file omits or misstates a requirement needs a final file and an exact quote from a message or source body. A title alone, a prior draft or a task heading cannot supply that citation. For a misstatement the checker must also quote the incorrect final text. A missing or invalid requirement reference gets one recheck only when it is the sole failure.
- For a positive gap verdict, each gap citation must quote a nonblank span from a participant message, a source body or a submitted file. A valid requirement cannot make an earlier revision evidence of a current gap. The verdict has no field that distinguishes omissions from misstatements, so only the checker can tell when a final quote is required.
- A negative gap verdict drops that tip immediately. Its citations stay out of any other tip's repair. For each repairable tip, the repair receives the checker's phrases and valid evidence references. A tip that still fails, or for which the checker returned no valid check after the recheck, is dropped.
- A blank message or action fails before the checker, including after repair. A citation must contain a nonblank span.
- A malformed tip-checker answer (a tip not in the request, a missed tip, or a schema failure) gets one recheck at medium effort before any tip is dropped; a second malformed answer drops the tip, with no third call (L235).

Feedback chat (`feedback_assistant_chat`, medium effort):

- The prompt is a steps copy of the chat prompt. It takes the order of events from `final_review`, the message windows or a quoted text (L283).
- `moves` holds only the steps on the person's cards. The prompt says that a skill has more steps than its card shows, so the chat calls them the steps on the card and states a count only as a count of card steps.
- Advice gives a check or decision the person can repeat with other facts. Keep any example specific to this task. A claim about the result needs support from the source and the submitted file. An explicit question about a missed step still gets its condition. The [card review](scoring.md#reviewing-the-cards) adds no chat call. Its verdicts and citations stay out of the chat record.
- The first AI file revision separates setup messages from later messages. A chat answer, a participant edit, a failed turn or an empty change does not move this boundary.
- Each participant message before submission lists the submitted files that the AI had already changed (`ai_changed_files`). Chat uses the event stream order and matches each applied revision by artifact ID. A change to an unsubmitted file starts the later window but leaves the list empty if the AI has changed no submitted file. Messages without a place in the stream carry no timing claim. These fields appear only in the chat request.
- The chat sees titles for .xlsx, .xls, .csv and .tsv sources. Quote verification and the checker can use source bodies. The chat identifies a title-only source when the visible record leaves a reason unresolved.
- The server checks each chat answer and example against the task's protected values before serving it. The check also covers repaired text and plain file titles. The readers never receive the matching rules. A match filters the answer or withholds only the example that contains it. A protected-value failure triggers no repair.
- The chat, tip checker and repair receive the same [protected file flags](scoring.md#confidentiality-feedback) as the card writer, including for title-only sources. Only steps on the served cards enter the chat as moves.
- The same readers see [system-set fields](scoring.md#system-set-fields) on submitted files and on each earlier revision. The sender flag follows that revision's email header even when the record refers to another copy of its text.
- For a question about what to do better, the chat explains the benefit to the work. It explains what earns a step only when the person asks why a step was missed, disputes a result or asks how a score came about.
- The chat evidence holds no attachment events. The chat says what the person shared, and when, only from their message or the card's reason.
- When the person asks how sure the feedback is, the chat says in one sentence that the feedback gives no certainty rating, then answers the rest (L276).
- Every source carries a plain title: the title without a known file extension, with underscores and hyphens read as spaces. After every check passes, code replaces a source's file name with its plain title outside double-quoted spans in the chat answer and its example; quotes and fact reference spans stay exact (L263).
- The prompt asks for a short first line, at most two hyphen bullets on their own lines, and one closing line, in about 80 words of the reply's own text (L142). Code logs an overrun and does not rewrite it.

Chat checks:

- Questions about this task's facts, evidence or next steps stay in scope.
  Requests about another assignment and mixed requests for unrelated work
  use the single `off_topic` response. Code supplies the existing fixed reply.

- No code gate reads the question or the reply for a later task, because the chat input holds no later-task content (L206). No prose word filter runs on the reply (L176), and the assistant governor does not run on feedback chat (L177).
- A card reference covers the card line, its observation, and its reason. The writer cannot cite a judge's reason. It can quote a served card or example by its line ID.
- A source conflict flag requires a quoted, nonblank span from the source body. A title can identify a source but cannot establish a conflict on its own.

The smoke provider answers every `feedback_assistant_*` purpose with
deterministic output.

## Example outcomes

After a feedback reply commits, the worker emits one `feedback_chat_example_outcome`
line with the final reply status, first check, repair attempt flag, final
example result and elapsed milliseconds for validation and repair. A stale
worker that skips a reply emits no line. This diagnostic adds no stored
event fields, identifiers, message text, reasons or model output.
A crash after commit can leave a missing observation.

- Limit delivery rates to `reply=delivered`. Count suggestions where `first`
  differs from `none`. Delivery means the reply was saved. It cannot show
  that someone read it.
- The first check distinguishes a local rejection, model acceptance or
  rejection, an invalid verdict requiring another check, and an interrupted
  attempt with no complete record. A retry of an invalid check is a recheck.
  Only a call to rewrite the example sets `repair=1`.
- A delivered original can follow a successful recheck. A delivered rewrite
  is `unchanged` if its displayed wording matches the original after source
  titles are replaced. Otherwise it is a `replacement`. An omitted suggestion
  is `withheld` after a negative decision or `unavailable` after a technical
  failure. An example with no completed decision stays out of the checker
  rejection rate.
- A different sentence or a passing check cannot establish improvement.
  A quality estimate requires independent review of both texts.
