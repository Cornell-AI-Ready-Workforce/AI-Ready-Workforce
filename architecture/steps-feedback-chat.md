# Steps feedback chat

Status: canonical | Last verified: 2026-12-17

Deliverable roles:

- `steps_v1` scoring reads the frozen roles. A submitted deliverable without a role fails with `steps_evidence_role_missing`.

Question answers (L181):

- The chat and tip-check definitions credit a clicked option as the person's choice, not the person's wording.

Tip check:

- The repair receives the checker's phrases and evidence references for each failed tip. A tip that still fails, or for which the checker returned no valid check after the recheck, is dropped.
- A malformed tip-checker answer (a tip not in the request, a missed tip, or a schema failure) gets one recheck at medium effort before any tip is dropped; a second malformed answer drops the tip, with no third call (L235).

Feedback chat (`feedback_assistant_chat`, medium effort):

- The prompt is a steps copy of the chat prompt. It takes the order of events from `final_review`, the message windows or a quoted text (L283).
- The first AI file revision separates setup messages from later messages. A chat answer, a participant edit, a failed turn or an empty change does not move this boundary. Message order comes from the event stream through submission.
- The prompt carries spreadsheet sources (.xlsx, .xls, .csv, .tsv) as their title only; quote verification keeps the full sheet text (L180). When the reason for a failed plan item may be in such a source, the chat names the source and states no rule, value, or name from it (L248).
- When the person asks how sure the feedback is, the chat says in one sentence that the feedback gives no certainty rating, then answers the rest (L276).
- Every source carries a plain title: the title without a known file extension, with underscores and hyphens read as spaces. After every check passes, code replaces a source's file name with its plain title outside double-quoted spans in the chat answer and its example; quotes and fact reference spans stay exact (L263).
- The prompt asks for a short first line, at most two hyphen bullets on their own lines, and one closing line, in about 80 words of the reply's own text (L142). Code logs an overrun and does not rewrite it.

Chat checks:

- Questions about this task's facts, evidence or next steps stay in scope.
  Requests about another assignment and mixed requests for unrelated work
  use the single `off_topic` response. Code supplies the existing fixed reply.

- No code gate reads the question or the reply for a later task, because the chat input holds no later-task content (L206). No prose word filter runs on the reply (L176), and the assistant governor does not run on feedback chat (L177).
- A card reference covers the card line, its observation, and its reason. A judge's reason is never quotable. A reference to card, tip, judge, or AI text that the answer does not quote is removed.

The smoke provider answers every `feedback_assistant_*` purpose with
deterministic output.
