# Steps feedback chat

Status: canonical | Last verified: 2026-11-29 (L730: the feedback chat defaults to gemini-4-hydrogen and codesign to gemini-4-neon; earlier 2026-11-24: the Study 1 research snapshot is named only as kept outside this repository; L704: the workspace assistant defaults to gemini-4-hydrogen; L574, L576: feedback chat on a single sitting, its first prompt and close; L547: any number and kind of deliverables per task, any role ids with one primary, per-task labels checked at publication for every steps_v1 family with deliverable roles, and list tokens; L537, L538: deck-smoke checked and scored on its scoring unit; L539: moves scorer code removed, readers and writers; stored moves_v1 reads return 409; steps_v1 feedback chat; two platform starter texts, L346)

L539 removed all `moves_v1` scorer code, readers and writers included. Stored
`moves_v1` score rows, reports and moves content (`moves_content_v1` to
`moves_content_v3` in `sessions.feedback_instance_content`) stay in the
database unchanged. A surface that reads a stored `moves_v1` score returns 409
with `scoring_protocol_retired:moves_v1` ([scoring](scoring.md)). List and
export rows keep their other columns, empty their score columns and set
`score_status` to `scoring_protocol_retired`. A research export sends a stored
moves content entry as its `version` and `score_status` only
([retention and exports](retention-and-exports.md)). A score job of a
`moves_v1` session fails before any model call. Study 1 analysis reads the
stored rows and a research data snapshot kept outside this repository.

`session_evidence.py` keeps the evidence helpers that `steps_v1` scoring, the
feedback chat and data-pack validation share: `document_text`, `evidence_text`,
`bounded_evidence`, `later_prompt_ids` and `catalog_quote_miss`.

Deliverable roles:

- A task may have any number of deliverables of any output kind (L547). The bundle sets each kind in the output material; no code infers a kind from a role, so a deck may be the primary. `flow_config.deliverable_labels` names each slot.
- `flow_config.deliverable_roles` maps each slot key to a role id (`^[a-z][a-z0-9_]*$`). The role `primary` is the task's main deliverable and must be present; `primary_source` is refused, since its label key would name the request source. Slots of different tasks that are the same deliverable share a role, such as one email slot per attempt. A refused map returns `flow_config_deliverable_roles_invalid:` with `slot_blank`, `role_id:<slot>:<role>` and the pattern, `primary_source:<slot>` or `primary_missing`.
- The authoring API and manifest loader validate those roles before generation. Data-pack validation requires, per attempt, every candidate-visible deliverable slot mapped (`flow_config_deliverable_roles_mismatch:<attempt>:unmapped:<slot>`), exactly one `primary` slot (`...:primary_count:<n>`) and no role twice (`...:role_repeated:<role>`); a mapped slot that an attempt does not use is allowed. Bundle import and push, and data-pack validation, run this check before the scoring-unit check, whose refusal names no authored slot (L535). The flow schema keeps the mapping through family storage and instrument freezing.
- `steps_v1` scoring reads the frozen roles. A submitted deliverable without a role fails with `steps_evidence_role_missing`.
- The public `deck-smoke` family maps `workforce_plan` to `primary` and `decision_email` to `email`. It selects `steps_v1` and binds its own scoring unit in `scoring/`. Publication, import and push check the family against that unit, and the live scorer scores its sessions on it ([scoring](scoring.md#scenario-scoring-units)).

Question answers (L181):

- In the feedback chat input, question option labels and optional descriptions stay in `options`. A linked answer carries `answers` with the question's message ID, and `answer_kind`: `clicked_option` for a click recorded with its option id, otherwise `typed_answer`. Message text stays unchanged.
- The chat and tip-check definitions credit a clicked option as the person's choice, not the person's wording.

A candidate message with `interaction_type: starting_suggestion` is the
platform's starter prompt (L207). The server accepts that flag only for an
exact platform starter text as the session's first candidate message. The
texts are the current starter and the Study 1 starter. The feedback chat input
leaves it out.

Hedged calls ([hedged_call.py](../apps/api/app/providers/hedged_call.py)):

- The feedback chat's tip-example check and repair run through `call_structured`. Each call starts one identical second request after `CARD_HEDGE_AFTER_SECONDS = 90` seconds, and schema-valid JSON is required to win (L222). The primary keeps running; the caller does not wait for the loser.
- Hedges use a separate executor with `worker_concurrency * 5` slots. Primaries run on daemon threads; losing calls cannot block pool shutdown.
- Prompts, schemas, and request fingerprints do not change. Returned traces include only attempts finished before return; late losers keep call accounting.
- Both completed responses keep their request fingerprint, cost, and gateway metadata in `llm_call_records`. Nullable `hedge_role` identifies `primary` or `hedge`; nullable `winner` identifies the accepted answer; older rows hold null. Recording and `llm_call_completed` logging follow validation, so each carries the final winner status. A late loser records `winner = false`; a loser that has not returned before the job ends can have no record.
- A primary failure before hedge submission returns immediately. After submission, a primary without a valid answer waits for a running hedge, and a valid hedge answer wins. If both attempts fail, the caller returns the primary's error and neither attempt wins. A queued hedge is cancelled when the primary wins or fails, and leaves no call record. Hedge logs record submission-to-start wait and cancellation before start.
- A validated winner stops new provider attempts in both branches, including a hedge that has not started and a retry waiting in backoff. Running requests still finish. Calls outside a hedge keep their full retry budget.
- `hedged_call` returns a BaseException raised in any attempt to the caller instead of waiting on an empty result queue.

Feedback labels:

- Labels come from frozen `flow_config.deliverable_labels`, keyed by the slots in `deliverable_roles`, and `flow_config.primary_source_label`. Each task labels its own deliverables, so a role, `primary` included, may have another label in another task. No served text compares two tasks under one label: the chat reads one task, and cards and tips read the session's own task. Two slots of one task with one role and different labels return `feedback_label_conflict:<role>`; two deliverables of one task with one label return `feedback_label_repeated:<attempt>:<label>`.
- Label keys match `^[a-z][a-z0-9_]*_label$`; another key returns `feedback_label_key_invalid:<key>`, and in card writer B `cards_feedback_labels_invalid:<key>`. A final file whose role has no label returns `cards_feedback_labels_invalid:<role>_label`.
- A session's labels cover the roles of its task's candidate-visible slots: `primary_label`, one `<role>_label` per other role in `deliverable_roles` order, then `primary_source_label`. Recovery Day keeps `primary_label`, `email_label` and `primary_source_label`.
- Activation and launch reject a `generic_v3` family when a required label is absent or blank. Publication applies the same label checks to every `steps_v1` family that maps deliverable roles, with or without a persona or scoring unit. Labels must start with a lowercase character; an uppercase first letter returns `feedback_label_case:<key>`. A label that contains `{` or `}` returns `feedback_label_braces:<key>`.
- New snapshots use version `1.1`, which requires authored labels.
- `steps_v1` scoring reads the labels from the frozen snapshot. The card writer, chat, tip checks, tip repairs, and response-schema descriptions replace the label tokens per call without changing shared templates.
- Three list tokens name every deliverable, main deliverable first: `{deliverables_or}` ("your plan or your email"), `{deliverables_and}` ("plan and email") and `{quoted_names}` ('"the AI", "your plan" and "your email"'). `{both_or_all}` counts them: "both" for two deliverables, "all" otherwise; the chat's final_review example says "{both_or_all} final documents". For Recovery Day labels the rendered prompts are byte-identical to the two-token texts they replace.

Self-assessment (L308):

- Unopened candidate reports require a `self_assessment_submitted` event before the server records report access or issues the next-task link.
- The event stores `rating` and optional `comment` through the unique event append path. Its retention classification matches reflection free text; audit records exclude both values.
- Research exports carry these responses as `self_assessment_responses` (see [Retention and exports](retention-and-exports.md#retention-and-exports)). A single-task run stores no attempt index; its self-assessment uses attempt 1. The run CSV contract does not change.

Tip check:

- The tip check (`feedback_assistant_tip_check`, low effort) and one batched repair (`feedback_assistant_tip_repair`, low effort; L152) with a recheck check the chat's example message. Code sets the kind from the step. The check and the repair have their own prompts and read the bundle without judges, scores, and events.
- A tip that fails a local check goes to the repair without a checker call. A tip whose only failure is the checker's own misquote is checked again at medium effort instead of repaired, after the first check and after the repair. A tip the checker fails on `gap_exists` is dropped.
- The repair receives the checker's phrases and evidence references for each failed tip. A tip that still fails, or for which the checker returned no valid check after the recheck, is dropped.
- A malformed tip-checker answer (a tip not in the request, a missed tip, or a schema failure) gets one recheck at medium effort before any tip is dropped; a second malformed answer drops the tip, with no third call (L235).

Models:

- The feedback chat uses `AIW_MODEL_FEEDBACK_CHAT`, default `gemini/gemini-4-hydrogen`, through gateway alias `nto.gemini-4-hydrogen` (L730). Replies, repairs, and tip checks share this chat provider. Replies and reply repairs use medium effort.
- Codesign and the workspace assistant keep their separate settings. Codesign defaults to `gemini/gemini-4-neon`, through gateway alias `nto.gemini-4-neon` (L730); the workspace assistant defaults to `gemini/gemini-4-hydrogen`, through gateway alias `nto.gemini-4-hydrogen` (L704).

Feedback chat (`feedback_assistant_chat`, medium effort):

- It answers from the stored `steps_v1` record of the score run named on the served feedback instance (`score_run_id`), the served cards, and the chat history. A served instance without a run id, or whose content is gone, is an explicit 409, never the latest report (L161). A served run of a retired protocol returns 409 `scoring_protocol_retired:<protocol>`.
- The chat serves Task 1 or a single sitting (`attempt_role` `single`); any other task returns `feedback_chat_not_task_1` (L574). On a single sitting the first prompt chip is "What can I do better next time I work with AI?" (L576), and the first usefulness reaction closes the chat in its transaction.
- The chat input holds the card steps the person saw, each with its plain question as its rule ([steps chat](../apps/api/app/services/steps_chat.py), S11 owner picks). `final_review` sits on `dil_6` and `dil_7` and lists the opened, viewed and saved acts on each file the AI changed, from the scorer's final file access facts. Each person message carries a `setup` or `later` window. The bundle keeps no plan items, judges or prompt labels in the model input. A tip on `dil_6` or `dil_7` is an action.
- The prompt is a steps copy of the chat prompt. It takes the order of events from `final_review`, the message windows or a quoted text (L283).
- The prompt carries spreadsheet sources (.xlsx, .xls, .csv, .tsv) as their title only; quote verification keeps the full sheet text (L180). When the reason for a failed plan item may be in such a source, the chat names the source and states no rule, value, or name from it (L248).
- When the person asks how sure the feedback is, the chat says in one sentence that the feedback gives no certainty rating, then answers the rest (L276).
- Every source carries a plain title: the title without a known file extension, with underscores and hyphens read as spaces. After every check passes, code replaces a source's file name with its plain title outside double-quoted spans in the chat answer and its example; quotes and fact reference spans stay exact (L263).
- The prompt asks for a short first line, at most two hyphen bullets on their own lines, and one closing line, in about 80 words of the reply's own text (L142). Code logs an overrun and does not rewrite it.

Chat delivery:

- A message over 8,000 characters is refused before any model call. The POST stores the question, a pending reply, and one `feedback_chat_reply` job in one transaction and returns 202. The worker fills the reply, and the GET returns the pending row until the reply is `delivered` or `failed`. The drawer polls while a reply is pending.
- Each chat model attempt has a 240-second limit. A reply makes at most two HTTP attempts; the example path makes at most four tip calls. The quick retry spends the second reply call, so a second failure cannot make a third call.
- A reply that fails a check gets one repair call that names the failed check and, for a quote check, the failed quote. The repair is the second of the two reply calls, so a reply that already used the L241 retry gets no repair, and a failed repair fails the reply (L245).
- A timed-out reply does not retry and returns `timeout`; exhausted transport retries return `provider_error`.
- The durable reply job keeps one attempt and its pending-row and lease guards. Repeated job execution cannot deliver another reply or append another terminal reply event.
- A pending reply fails with `job_failed` when its job ends without a reply, with `timeout` after 1,455 seconds, and with `closed` when the chat closes.
- A record read that fails in the reply job fails the reply with `feedback_chat_bundle_unavailable` before any model call, as the open path does, and logs `feedback_chat_record_unavailable` with the read code. A served run of a retired protocol fails the reply job before any model call, with `scoring_protocol_retired:<protocol>` in its error.

Chat checks:

- Code replaces a `later_task` or `off_topic` reply with the fixed scope sentence (L119).
- No code gate reads the question or the reply for a later task, because the chat input holds no later-task content (L206). No prose word filter runs on the reply (L176), and the assistant governor does not run on feedback chat (L177).
- Code serves a reply only when every quote is an exact span of a message, a revision, a source, a final document, a served card or tip line, a plan-item citation checked against a final document, or the person's chat messages, and has an evidence reference; the text outside the fact-text quotes holds a letter or a digit; and the reply does not repeat a served card line as its whole answer. Otherwise the turn ends with an explicit failure code and no reply text.
- A card reference covers the card line, its observation, and its reason. A judge's reason is never quotable. A reference to card, tip, judge, or AI text that the answer does not quote is removed.
- A flag (`move_label` or `source_fact`) must name one valid move or plan item. A `steps_v1` bundle has no plan items, so its flag names a step. A `source_fact` flag quotes the source span it rests on; a `move_label` flag quotes admissible task evidence from the person. Code drops invalid flags and ids without a review kind, logs `invalid_reference`, and delivers the answer without a flag acknowledgement (L224). The flag-drop log includes the original review kind and reply id, without message text. For a valid flag, code stores `feedback_chat_label_flagged` before the reply, and no score changes.
- An example message is selected by the model and passes the same tip check (L224). Code logs disagreements with the request regex in either direction; the regex does not remove examples. When the example fails or times out, the answer is delivered without it and the reply event records `example_omitted`.
- Reply check failures log `feedback_chat_check_failed` with the failure code, distinct check name, and reply ID. The line contains no message, quote, source text, or PII.

The smoke provider answers every `feedback_assistant_*` purpose with
deterministic output.
