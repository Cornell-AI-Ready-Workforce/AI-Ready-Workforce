# Product specification

Status: canonical | Last verified: 2027-01-01

## Product scope

AI-Ready Workforce assesses how people work with AI through realistic tasks,
recorded work, and evidence-linked feedback. The current use is upskilling,
training, and assessment research. Reports support human judgment; they do not
make employment decisions or certify a person's general ability.

One engine serves multiple task families. A new assessment supplies a brief,
frozen source pack, deliverable templates, reviewer key, rubric, and task flow.
It does not introduce a separate runtime. Current assessments use synthetic
source packs and short, noncoding knowledge-work tasks. Live scraping and access
to a participant's real workplace data are outside this contract.

The scored framework covers AI Fluency, including cross-task Adaptive
Flexibility. Relational Skills remain a research direction. Physical,
licensure-gated, and high-stakes clinical work are outside the assessment scope.

System implementation belongs in [architecture.md](architecture.md), and visual
and interaction rules belong in [DESIGN.md](DESIGN.md).

## Organization portal

Password organizations receive only the Dashboard and Team features; these are the only employer browser surfaces. Disabled features return 404 on direct routes and APIs. The legacy console, SSO browser routes, and development impersonation UI do not exist, and their routes return 404. SSO organizations have no employer browser surface; their accounts and stored data stay unchanged.

Platform operators can create organizations, manage staff, and enter an audited read-only view on the platform host. They can also change an organization's name, allowed email domain, and status. A rename never changes the slug or the host. An organization is Active, Suspended, or Archived. Suspended refuses staff sign-in, staff account setup, and new employee-link starts; people who already started their session continue. Archived does the same and removes the organization from the default operator list.

Each employee CSV selects one currently assigned scenario. The first successful
upload owns an email across the organization; duplicate and other-domain rows
are skipped. Repeated downloads return the same 14-day personal links. Opening
a link validates it without starting a session; Start requires its organization
host. Expired, revoked, closed-run, and wrong-host links are invalid.

An operator or the organization's admin can check or reset an employee's first
task by email until the employee accepts the start page. The tour already
counts as started. A reset gives the same personal link
14 days from the reset. It keeps the participant and any session. It can undo
the automatic 24-hour closure, but cannot undo a staff revocation or reopen
a closed run. The next launch or acceptance of the start page in an open tab
starts a new 24-hour window, whichever happens first. Staff can reset
an eligible task more than once. Each reset records the staff principal, time,
organization, participant and optional reason (`link_expired`, `could_not_start`
or `other`). A check returns the proposed expiry or refusal without a reset.

On the shared app host, `/tryout` shows the scenario library without creating a participant or session. Each visit to a configured `/tryout/<key>` link starts a new attempt on that scenario. On an organization host, each visit to `/tryout` starts a new attempt on the organization's open-entry scenario. Neither entry path resumes an earlier attempt (L737).

Dashboards include only eligible employee-link invitations and require all assigned attempts for completion. Study and tryout participants are excluded. Current completed scores appear in the completion cohort. Dashboard outcomes show Task 1, Task 2, and the average within-person change among people with both tasks scored. A one-task scenario filter shows Task 1 only (L570). Means use one decimal. Adaptive Flexibility is nonnumeric. Scenario filters separate library scenarios, and one filter covers every assigned version (L581); all-employee views spanning scenarios show scenario names instead of combined score, dimension, or weekly-score numbers. Counts, batch splits, time, and status remain available.

## People and visibility

| Role | Access and responsibility |
| --- | --- |
| Candidate | Reads the task and sources, works with the AI Assistant, submits work, and receives candidate-safe feedback. |
| Authoring staff | Configures task families, source packs, rubrics, and assessment runs. |
| Reviewer | Inspects evidence, records ratings, and can override a score with a rationale. |
| Employer staff | Uses authorized reports and cohort summaries as decision-support evidence. |
| Platform operator | Uses separately authorized operational and research tools. Operator identity does not grant an ordinary tenant staff role. |

Candidates can see their brief, source pack, conversation, and deliverable
templates. Planted traps, rubrics, answer keys, internal evaluation lanes, and
research decision records stay outside candidate surfaces.

Candidate guidance stays at policy level: use the built-in AI Assistant, cite
sources, verify claims, flag uncertainty, and follow the task's outside-tool
policy. Do not add detailed recipes that teach the scoring key. Source conflicts
may be deliberate assessment material; do not silently reconcile them for the
candidate or add requirements absent from the brief and sources.

## Assessment protocol

### Entry and task sequence

The two-task protocol is:

1. The candidate reads the simulation introduction and selects **Begin the
   simulation**. Study consent is handled in Qualtrics. The launch page collects
   no role-context intake or consent acknowledgement.
2. **Task 1** establishes a baseline. The candidate reads the brief and sources,
   works with the AI Assistant, and submits the selected deliverables.
3. The candidate completes the between-task activity assigned to the run.
4. **Task 2** presents a near-transfer task through the same workspace.
5. The candidate receives the final report and records the required feedback
   usefulness response before receiving the completion code, when configured.

The data model calls these attempts 1 and 2; candidate and employer copy uses
Task 1 and Task 2. A candidate who stops after Task 1 retains its directly
observed results. Missing Task 2 is not scored as zero.

A one-task scenario runs Task 1 alone as a single sitting (`attempt_role`
`single`). After it the person rates their work, reads the report, answers the
usefulness question, and sees the end screen (L568). A single sitting has no
between-task reflection, and its report header names no task. The last task of
a run gets the configured study exit: Task 2, or the single sitting of a
one-task scenario (L567). A Task-1-only run of a two-task scenario keeps the
minted code. The task count is the one the session froze at launch; a later
activation does not change it. A two-task scenario runs Task 1 alone only when its flow
sets `allow_single_attempt: true`. An activation request, an intake draft or a
bundle manifest that omits the key sets it to false; a stored family keeps its
meaning (L572).

Entry records the generic preflight acknowledgement and completion events. Task 2 inherits acknowledgement from its validated Task 1 session. New sessions do not populate `policy.role_context`; export columns and cohort breakdowns keep their contract and receive empty role values.

After each task, the person rates their own work before the report opens (L308). The rating is a required whole number from 1 to 5; a comment of up to 2,500 characters is optional. The step applies to both tasks, every arm, every family and the open-entry path, with no flag. Until the rating is saved, the server keeps the report closed and the control arm's Task 1 overall score hidden. Each task's rating is saved once and never reaches scoring or a model input. A report opened before L308 stays open without a rating.

### Between-task conditions

The feedback condition and `improvement_bonus` flag are frozen at launch and
inherited by Task 2. Later run-policy changes affect later launches only.

| Condition | Between-task material |
| --- | --- |
| `ai_feedback` | Standardized category feedback with evidence-grounded strengths and safe coaching, followed by reflection. A single sitting has no reflection (L568). |
| `self_reflection` | Reflection without the Task 1 dimension scores, bands, or coaching. The withheld Task 1 report is never shown later. |
| `ai_feedback_chat` | The `ai_feedback` material plus a chat with the **Feedback assistant** about the served Task 1 report or the report of a single sitting (L574). The chat window is open when the report loads, and the person can minimize it to a button and open it again (L787). The chat offers three fixed prompts (**What can I try to score better next time?**, **Why did I lose points on [dimension]?**, **Help me understand this feedback**), and each dimension card has a button that sends **Let’s talk about my feedback for [dimension]**. On a single sitting the first prompt is **What can I do better next time I work with AI?** (L576). The chat closes when Task 2 begins; on a single sitting it closes when the person submits the usefulness answer. The Feedback assistant explains the served scores in the person's own words, never changes or disputes a score, never writes the reflection, and never helps with a later task: such a question gets one fixed sentence (L90, L206). When the person contests a move label, or a source contradicts a fact, the chat flags the case to the research team; no score changes. A failed reply shows a retry; a closed chat says so. The person can send 40 messages; then the chat says so and takes no more. |

When the person asks how sure the feedback is, the Feedback assistant says in one sentence that the feedback gives no certainty rating, then answers the rest (L276). It states the order of events only from the scorer's facts: what the person did with each final document after the AI's last change, and which messages came before the AI's first output (L283).

All arms use two reflection boxes: **What you did well** and **What to improve
next**. Each requires 100–2,500 characters after trimming. Both then ask **How
useful was the feedback and reflection activity on this page?** with the ordered
choices **Not at all**, **Slightly**, **Moderately**, **Very**, and **Extremely**.
There is no additional free-text reaction. A single sitting has no reflection
boxes; its report is a terminal report.

One **Begin Task 2** action records the reflection and usefulness answer, then launches Task 2. It requires valid answers and a selected option. Treatment receives its scored report first; control waits for the Task 1 score only when the bonus flag is enabled. Reloads reuse recorded answers; score readiness never launches the next task automatically. The bonus flag defaults off. With the flag enabled, both arms show the approved reminder and control shows its rounded overall score. On a `steps_v1` family, control shows its rounded overall score with the flag on or off; the wait for the score applies only with the flag on.

By default all arms receive Task 2 cards, followed by the Adaptive Flexibility line when available. Task 2 feedback uses only Task 2 evidence and has no top tip. Comparison headings say **Change after feedback** for treatment and **Change between tasks** for control. Terminal reports ask **How useful was the feedback on this page?** using the same five choices and their own Submit action.

Panel runs with `transfer_study_project_id` require two tasks, randomized assignment and the improvement bonus. The policy is fixed at creation. Entry requires the matching Connect project and a configured HTTPS survey return. Each participant has an equal chance of `self_reflection` or `ai_feedback_chat`. Both groups see their Task 1 overall score and reflect. The worker publishes the Task 2 score for both groups before a separate job writes private feedback for retained work. After participants save the self-assessment, both groups see only the rounded Task 2 overall score out of five. Reloading keeps the score on screen. **Continue to survey** returns the three stored Connect identifiers and the final session ID to the survey. A permanent scoring failure or the polling time limit allows survey completion without a score. Neither group receives Task 2 dimension scores, change details, cards, chat or a usefulness question.

Implementation: [reflection form](apps/app/components/candidate/self-reflection-form.tsx),
[reflection view](apps/app/components/candidate/session-reflection-view.tsx),
[feedback view](apps/app/components/candidate/session-feedback-view.tsx), and
[assessment runs](apps/api/app/services/assessment_runs.py).

### Time and submission

Submission is terminal, explicitly confirmed, and idempotent. The journey moves
forward after submission; reopening the workspace routes to the next applicable
step. Conversation and file history remain available for authorized read-only
inspection.

Each named deliverable is a slot. Seeded drafts arrive linked, and later
candidate selections survive reload. A seeded artifact belongs only to its
frozen slot; an unbound eligible Output can fill any slot. One artifact fills at
most one slot; the linking dialog shows a file that another slot holds as
unavailable, with the reason. A slot opens the linking dialog at any time before
submission. A plain-text Output linked to an email slot is submitted as written,
without recipient or subject fields. Read-only Sources and generated evidence
cannot be selected as deliverables.

**Content does not gate submission; a missing link does.** Explicit submit
needs one linked eligible Output in every slot and includes each as it stands,
including an untouched draft. The API refuses a submit with an unlinked slot or
with one file in two slots, and the refusal changes nothing. The UI opens the
linking dialog for each unlinked slot first; otherwise its confirmation lists
the selected files. Deadline and run-close finalization
never refuse: they freeze every linked eligible Output as it stands, including
an untouched seeded draft. A link cannot change once the session is frozen.

Candidates can pause any running workspace timer across all scenarios and
organizations. The timer limits neither the number nor the length of pauses.
Resume keeps the remaining time. An active assistant turn blocks pause.
A paused workspace rejects candidate writes, including submission.
Run close and the 24-hour journey limit submit the saved work even during a pause.
Staff and employer views omit pauses.

Implementation: [deliverable projection](apps/api/app/services/cowork_brief.py),
[timebox](apps/api/app/services/session_timebox.py), and
[submission tests](apps/api/tests/test_candidate_workspace_submission.py).

## Candidate Workspace contract

| Term | Meaning |
| --- | --- |
| AI Assistant | The candidate-facing collaborator. Do not call it a coach or use an internal model name. |
| Source | Frozen, read-only task material. |
| Candidate-Owned Artifact / Output | A working artifact eligible for candidate editing or submission according to the frozen instrument. |
| Staged Output | A generated file that has not been promoted into live workspace state. |
| Change Set | One coherent, assistant-authored batch of operations across one or more artifacts, applied in the turn that produced it. It stays as the audit record of the change. |
| Restore | A candidate action in History that appends a new revision with the content of an earlier one. It deletes nothing. |

A deck deliverable is one HTML file under the [HTML deck v1 contract](architecture/deck-html-v1.md). Preview is the editor. Candidates edit text and font family, size, and weight in place. A text selection on a slide exposes **Add to chat**. The AI Assistant edits by element ID and changes only that element; the save transaction refuses a change outside it.

The conversation is the entry point for requests, clarifying questions, replies,
and changes. No current assistant tool performs an external or irreversible
action. Adding one requires a separate explicit permission gate.

**An assistant-authored change goes into the document in the turn that produced it.** There is no Apply or Discard step. The Change Set applies atomically across its files: a stale base revision or a race rolls back every file, and the turn fails with a retry. A turn that ends after submission or after the time limit writes nothing. The conversation shows the summary and the changed files, and each file name opens the document. The candidate reverses a change with Restore in History or with an edit of their own. Change Sets recorded under the former Apply / Discard gate keep their stored states and render read-only.

A candidate's **Save** is a separate, candidate-attributed path for eligible
text and semantic document formats under the frozen direct-edit capability.
It uses revision conflict checks, preserves an unsaved draft on conflict, and
never silently merges. Restore uses the same conflict check and is refused for
purged content and for content equal to the latest revision; it does not need
the direct-edit capability. Sources remain read-only. Terminal sessions reject
changes.

The assistant must ground factual changes in the current turn's source reads. A previous assistant statement is not a source. It can draft a whole deliverable, one deliverable per turn; small edits may span files. The assistant does not ask before a draft; a candidate who wants an outline, a plan, or a question first asks for it (L178, L179). It answers the question that was asked and does not settle other open decisions in the task unless the candidate asks (L182).

Semantic replay records committed work and decisions. A separately consented
full-edit recording profile may retain edit operations, including unsaved or
discarded work; it is not a requirement to capture pointer movements, hover,
video, raw coordinates, or scrolling. Capture availability must be stated
truthfully in evidence.

## Evaluation framework

Five dimensions use only the current task. Adaptive Flexibility compares the
two task records. Self-report, token count, and outside-tool telemetry are not
direct fluency scores.

| Dimension | Evidence it measures |
| --- | --- |
| Delegation | What work the candidate assigns to AI and what they retain. |
| Description | Goals, context, constraints, and success criteria supplied to AI. |
| Discernment | Recorded judgments about AI output against evidence or task purpose. |
| Diligence | Source consultation, coverage, revisions, and follow-up responsibility for the final work. |
| Adaptive Flexibility | Change in recorded working behavior across tasks against the dimension standards. |
| Deliverable Quality | The submitted artifact against the candidate-visible sources and reviewer key. |

Definitions and bands: [fluency framework](apps/api/app/services/fluency_framework.py).
Evaluation: [steps scoring](apps/api/app/services/steps_scoring.py).

Live scoring is `steps_v1` only ([Steps protocol](#steps-protocol-scoring_protocol-steps_v1)).
It scores Delegation, Description, Discernment and Diligence; no live scorer scores Deliverable Quality.
L539 removed all code of the legacy scorer and the moves scorer (`moves_v1`), readers and writers.
Their stored score rows, reports and moves content stay in the database unchanged.
Study 1 analysis reads the stored rows and a research data snapshot kept outside this repository.

- `POST /v1/sessions/{session_id}/score` and its fixture, replay and rescore modes are removed. Session submit starts the only score job.
- A new flow config accepts only `steps_v1` (L541), and one that names no protocol is `steps_v1`: an activation request, an intake draft, a bundle manifest, and a case-generated family. An activation request or an intake draft that names any other protocol returns 422 `scoring_protocol_retired:<value>`, and a bundle import or push fails with `bundle_invalid`. A case-generated family has no binding, so it cannot publish. A stored family or snapshot without the key reads as `unset`, a retired protocol.

### Steps protocol (`scoring_protocol: steps_v1`)

Families that freeze `flow_config.scoring_protocol: steps_v1` and a `scoring_binding` are scored by the AI Fluency Scorer, the binary-rubric engine (L484, L525, L536). The score job of a live session runs the engine judge for Delegation, Description, Discernment and Diligence, or for the subset its scoring unit names (L760). It stores a `steps_v1` record of levels and step statuses, with no free text and no model certainty. The rubric version is the unit label `<scenario>_v<N>` for a session with a scenario scoring unit, and `recovery_day_v1` otherwise (L537).

- A binding with a Task 1 facts sheet only has no Adaptive Flexibility and no bonus (L500).
- A practice scenario scores one skill (L760): its unit names that dimension in `dimensions`. A unit that names fewer than four dimensions has Task 1 only. Its record holds only those dimensions and no overall score. The person sees one card per named dimension and no overall score and no top tip, in the report, the receipt and the feedback chat.
- The bonus is earned when the mean of the 4 levels rises, or when both tasks have every level at 5 (L497).
- The run CSV keeps `task1_overall_shown` and `task2_overall_shown` empty for `steps_v1`. It adds `scoring_protocol` and one level column for each task and dimension (L498).
- A staff preview gets the full score and cards. It stays out of research exports and is never the Task 1 of a Task 2 mask.
- The Feedback assistant of the chat arm explains the card steps the person saw, each with its plain question (S11, L504). Its final review covers each file the AI changed: opened, viewed or saved after the AI's last change and before submitting. The [final file access rule](architecture/scoring.md#final-file-access) excludes opens and views that explicitly show an older revision of that file. A source that contradicts a card line is flagged against the step the line is about.

## Reports and coaching

All user-visible scores are whole numbers out of 5. Direct judges use the same
integer 1–5 scale as human raters. Normalized 0–1 values are internal only.

Every observed primary dimension has equal weight. Frozen rubric weights do not change that rule. Missing dimensions are omitted from the mean; no observed primary dimensions means no overall score. Developing begins at 3/5 and Strong at 4/5. **Never display model confidence to any user.**

## Privacy

Derived scoring telemetry is the default. Raw transcripts and recordings need
opt-in and a defined retention policy. Consent and AI-use-policy text are
verbatim-immutable. Retention and export mechanics are specified in
[Retention and exports](architecture/retention-and-exports.md).

Candidate request events can retain at most 2,000 characters with raw-content
opt-in, including unanswered requests. Completed replies link by message ID to
avoid duplicating the ask. Embedded event bodies are append-only; this is not a
claim of full-text capture or a change to consent.

Timed, running workspaces record paste target and character/line counts, document visibility, and focus transitions. They never record clipboard text. These observations cannot establish outside help and never affect scores or enter model prompts. Collection stops with work, coalesces duplicate paste and focus events within 500 ms, and never blocks the UI. Raw exports retain the events; derived session context adds paste totals/maxima, hidden counts/duration, and blur counts. Hidden intervals close on visibility or submission, not on an unfinished session's still-open interval. Run CSV columns do not include these observations.

Inline dictation only drafts an unsent message. Recording and transcription do
not send it or create scoring evidence. The candidate can edit or cancel it;
retention follows the separate governed dictation store and opt-in policy.

### Practice (retired)

L540 removed the student Practice area: catalog, launch, debrief and AI Use Mirror.
Stored practice sessions stay in the database.

## Quality requirements and future use

- **Generalization:** task families vary through data; the runtime and evidence
  model remain shared. Measures must distinguish task completion from judgment
  across subtasks.
- **Validity:** generated tasks must produce stable, discriminative, and
  interpretable performance data. Realistic-looking content, browser simulation,
  and evaluator-only replay are separate checks; none alone validates an
  employment interpretation.
- **Hiring-adjacent use:** requires a validity gate before a template is
  published for that use. Current upskilling work does not establish hiring
  validity. Final employment decisions stay with people.
- **Gaming and bias:** observed behavior and artifacts support scores.
  Self-narration, language fluency, and lower token use must not inflate them.
  Evaluation must examine accessibility and population differences.
- **Auditability:** scores link to evidence, preserve review and rescore history,
  and support independent audit and continued monitoring. Claims of predictive
  validity require human ratings and participant evidence.
- **Program expansion:** employer co-design and generator benchmarking remain
  requirements. Training-provider templates, curriculum guides, instructor
  resources, and learner practice must be supported. Cross-sector advisory work
  and occupation-transfer claims require explicit, verifiable evidence of skill
  adjacencies and mobility; they are not delivered scoring capabilities.

The six dimensions above are canonical. Do not reintroduce the historical 6P
framework as a score, candidate AI-use disclosure as evidence, a single demo
family as the product, or badges as the primary output.

