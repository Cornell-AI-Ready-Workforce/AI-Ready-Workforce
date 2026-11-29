# Product specification

Status: canonical | Last verified: 2026-11-24 (the Study 1 research snapshot is named only as kept outside this repository; one named scoring protocol: any stored protocol other than steps_v1, or none, is retired; L616: at the deadline the next read submits the last saved state, no 120-second grace; L599/L600/L604: assignment modes, adoption, library provenance and organization-routed tryout; L567-L576: one-task scenario: single sitting, study exit by the scenario task count frozen at launch, arms by run task count and on run updates, dashboard, bonus_status not_applicable, allow_single_attempt default false, chat on a single sitting; L581: reassignment at a new library version; L541: the study entry resume refuses an open retired session; L539: the blind submission read refuses a retired session; a Task 2 report over a retired Task 1 score answers; L541: the reviewer profile counts retired sessions apart; L539: the dry-run sessions CSV has no model confidence column; a new Task 2 on a retired Task 1 refuses at launch; scoring_unit_required: a family or fresh snapshot without a scoring unit gets no publication, activation, library write, assignment, participant link, regenerated link, invite or new session; L541: fairness smoke runs count retired sessions apart; candidate pages and re-entry refuse an unscored or open retired session; L550: a single-attempt session is assigned ai_feedback; L541: a new flow config accepts steps_v1 only; L537: publication checks a family's scoring unit, unit sessions score under the unit label; L539: dashboard cohort no longer names rescoring; L539: dashboard Adaptive Flexibility no longer named for the moves scorer; L539: stored score copies return 409 or score_status, pre-L539 research archives return 410; L541: aggregates use steps_v1 only and count retired sessions, job results that hold a score and score-completion averages leave out retired scores, chat arm needs two tasks, retired feedback is final, "Old score hidden", launch refuses a retired family; L540: student Practice area and AI Use Mirror removed; L539: moves and legacy scorer code removed, stored rows return 409 or score_status, POST /score removed; publish and activation need steps_v1 and a binding the live scorer scores; L536 names: AI Fluency Scorer, rubric version `recovery_day_v1`; steps_v1 feedback chat; live steps_v1 scoring: levels, card writer B, L497-L508 report rules, L505/L533/L534 steps, previews)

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

Organizations can use membership-scoped passwords with exact allowed-email domains. Org admins manage staff; staff read Dashboard and Team. Setup links last seven days and appear only when created. Disable takes effect on the next request.

Password organizations receive only the Dashboard and Team features; these are the only employer browser surfaces. Disabled features return 404 on direct routes and APIs. The legacy console, SSO browser routes, and development impersonation UI do not exist, and their routes return 404. SSO organizations have no employer browser surface; their accounts and stored data stay unchanged.

Platform operators can create organizations, manage staff, and enter an audited read-only view on the platform host. They can also change an organization's name, allowed email domain, and status. A rename never changes the slug or the host. An organization is Active, Suspended, or Archived. Suspended refuses staff sign-in, staff account setup, and new employee-link starts; people who already started their session continue. Archived does the same and removes the organization from the default operator list.

The operator-managed global scenario library is available to every organization; a customized scenario can be restricted to one organization. Publishing a library scenario is the `make publish-family` script step; the operator portal has no Publish control. Assignment creates an independent published copy and one assessment run with the arm the operator picks (Fixed · AI feedback by default, another fixed arm, or Randomized) and no improvement bonus. A one-task scenario takes only AI feedback or AI feedback + chat; Randomized and Self-reflection need two tasks (L569, L574). The arm cannot change after assignment. Research settings remain separate. Library edits leave existing copy families unchanged. Follow-latest assignments move their stable run to a new copy; pinned assignments stay on their chosen revision (L599). Later tasks use the Task 1 session revision. Reassignment after a removal reuses that copy and run when the library version is unchanged. For pinned mode, at a new library version it makes a new copy and run with the requested arm; the old copy, run, sessions and links do not change, and the operator re-points the open entry to the new run (L581). Removing an assignment hides it from uploads while existing links keep working. Retiring a library scenario removes it from the Add scenario list; organizations that have it keep the assignment, uploads and issued links.

Each employee CSV selects one currently assigned scenario. The first successful
upload owns an email across the organization; duplicate and other-domain rows
are skipped. Repeated downloads return the same 14-day personal links. Opening
a link validates it without starting a session; Start requires its organization
host. Expired, revoked, closed-run, and wrong-host links are invalid.

Dashboards include only eligible employee-link invitations and require all assigned attempts for completion. Study and tryout participants are excluded. Current completed scores appear in the completion cohort. Dashboard outcomes show Task 1, Task 2, and the average within-person change among people with both tasks scored. A one-task scenario filter shows Task 1 only (L570). Means use one decimal. Adaptive Flexibility is nonnumeric. Scenario filters separate library scenarios, and one filter covers every assigned version (L581); all-employee views spanning scenarios show scenario names instead of combined score, dimension, or weekly-score numbers. Counts, batch splits, time, and status remain available.

Counts below five suppress values independently for each task, dimension, paired change, and week; weekly paired changes have their own five-person threshold. Visible window statistics require hidden weeks to cover at least five eligible people combined; additional weeks or the window statistic are suppressed when necessary.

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

Unfinished tasks end 24 hours after the Task 1 session starts (L310). The platform then revokes each task in that journey that is not submitted or scored, including a Task 2 that never started. Submitted and scored tasks keep their results. A task past its time limit is first frozen and scored by the timebox rule, so it is not revoked. A Task 1 invitation that was never opened keeps its 14-day link. A Connect participant with a revoked task cannot enter again and sees the link-unavailable page. Open entry (`/tryout`) starts a new attempt.

Entry records the generic preflight acknowledgement and completion events. Task 2 inherits acknowledgement from its validated Task 1 session. New sessions do not populate `policy.role_context`; export columns and cohort breakdowns keep their contract and receive empty role values.

### Between-task conditions

After each task, the person rates their own work before the report opens (L308). The rating is a required whole number from 1 to 5; a comment of up to 2,500 characters is optional. The step applies to both tasks, every arm, every family and the open-entry path, with no flag. Until the rating is saved, the server keeps the report closed and the control arm's Task 1 overall score hidden. Each task's rating is saved once and never reaches scoring or a model input. A report opened before L308 stays open without a rating.

The feedback condition and `improvement_bonus` flag are frozen at launch and
inherited by Task 2. Later run-policy changes affect later launches only.

| Condition | Between-task material |
| --- | --- |
| `ai_feedback` | Standardized category feedback with evidence-grounded strengths and safe coaching, followed by reflection. A single sitting has no reflection (L568). |
| `self_reflection` | Reflection without the Task 1 dimension scores, bands, or coaching. The withheld Task 1 report is never shown later. |
| `ai_feedback_chat` | The `ai_feedback` material plus a chat with the **Feedback assistant** about the served Task 1 report or the report of a single sitting (L574). The chat panel is open when the report loads, and the person cannot hide it. The chat offers three fixed prompts (**What can I try to score better next time?**, **Why did I lose points on [dimension]?**, **Help me understand this feedback**), and each dimension card has a button that sends **Let’s talk about my feedback for [dimension]**. On a single sitting the first prompt is **What can I do better next time I work with AI?** (L576). The chat closes when Task 2 begins; on a single sitting it closes when the person submits the usefulness answer. The Feedback assistant explains the served scores in the person's own words, never changes or disputes a score, never writes the reflection, and never helps with a later task: such a question gets one fixed sentence (L90, L206). When the person contests a move label, or a source contradicts a fact, the chat flags the case to the research team; no score changes. A failed reply shows a retry; a closed chat says so. The person can send 40 messages; then the chat says so and takes no more. |

When the person asks how sure the feedback is, the Feedback assistant says in one sentence that the feedback gives no certainty rating, then answers the rest (L276). It states the order of events only from the scorer's facts: what the person did with each final document after the AI's last change, and which messages came before the AI's first output (L283).

The `ai_feedback_chat` condition needs a `steps_v1` family. Randomized runs
draw the three arms 1:1:1 on runs with two tasks. A run with one task, of a
one-task scenario or a Task-1-only run of a two-task scenario, takes only
`ai_feedback` or `ai_feedback_chat` (L569, L574). Assignment, run creation, and
a run update that sets the arm refuse `self_reflection` and randomized with 409
`feedback_arm_requires_two_tasks` before any write. An update that does not set
the arm is never refused. A run created with no policy is randomized, so it
needs two tasks. A single-attempt launch keeps `ai_feedback_chat` and freezes
`ai_feedback` for any other arm (L550). The operator scenario dialog lists
Randomized and Self-reflection as disabled, with **Needs a two-task
scenario**, for a one-task scenario (L576).
When the API refuses an assessment start
link's launch with 409, the person sees **This assessment can’t start yet** and
**Contact your facilitator.**

All arms use two reflection boxes: **What you did well** and **What to improve
next**. Each requires 100–2,500 characters after trimming. Both then ask **How
useful was the feedback and reflection activity on this page?** with the ordered
choices **Not at all**, **Slightly**, **Moderately**, **Very**, and **Extremely**.
There is no additional free-text reaction. A single sitting has no reflection
boxes; its report is a terminal report.

One **Begin Task 2** action records the reflection and usefulness answer, then launches Task 2. It requires valid answers and a selected option. Treatment receives its scored report first; control waits for the Task 1 score only when the bonus flag is enabled. Reloads reuse recorded answers; score readiness never launches the next task automatically. The bonus flag defaults off. With the flag enabled, both arms show the approved reminder and control shows its rounded overall score. On a `steps_v1` family, control shows its rounded overall score with the flag on or off; the wait for the score applies only with the flag on.

All arms receive Task 2 cards, followed by the Adaptive Flexibility line when available. Task 2 feedback uses only Task 2 evidence and has no top tip. Comparison headings say **Change after feedback** for treatment and **Change between tasks** for control. Terminal reports ask **How useful was the feedback on this page?** using the same five choices and their own Submit action.

Implementation: [reflection form](apps/app/components/candidate/self-reflection-form.tsx),
[reflection view](apps/app/components/candidate/session-reflection-view.tsx),
[feedback view](apps/app/components/candidate/session-feedback-view.tsx), and
[assessment runs](apps/api/app/services/assessment_runs.py).

### Time and submission

Timed task duration comes from the frozen instrument. The server-owned clock starts with the committed `session_started` event. A fresh Task 1 instead starts it when the server records tour completion, Skip, or Esc, at most three minutes after session start; Task 2 keeps the normal start. Reload never restarts the clock. The workspace shows one live `MM:SS` countdown. At the deadline, work stops: the server refuses every working change, deliverable selection and submission included. The next read freezes the session, submits the last saved state, and starts its scoring. An empty deliverable slot stays empty (L616, which amends L151).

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

When an instrument requires an oral defense, submission must satisfy that
policy. Oral defense is disabled by default and is separate from dictation.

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

- A surface that reads a stored score of any protocol other than `steps_v1`, or of none, returns 409 with error code `scoring_protocol_retired` and detail `scoring_protocol_retired:<protocol>` (`unset` when the stored copy names no protocol). This covers reports, debriefs, self-assessment and reflection, feedback chat, human review, employer reports, export downloads, job results that hold a score, fairness smoke runs, evidence packets and session digests ([scoring](architecture/scoring.md)). A research archive built before this rule returns 410 `research_export_expired`. The report of a Task 2 whose Task 1 score is retired answers. The blind submission read refuses a retired session, because its rating refuses.
- The cohort report, the organization dashboards, the employer case and report statistics, the employer reviewer dimension bias and the operator score-completion summary compute score numbers from `steps_v1` scores only (L541). A session with a retired score stays in the other counts, and each response returns `retired_score_excluded_count`. A new fairness smoke run leaves out sessions with a retired score, and its summary counts them in `retired_score_excluded_count`. The organization dashboard shows "Old score hidden: {n} sessions." ("Old score hidden: 1 session." when n is 1; wording L543) next to its score, not next to the participation counts, when the count is above zero.
- The participant debrief of a retired-score session shows "Feedback for this session is no longer available." as a final state (L541). The debrief, self-assessment and self-reflection also refuse a session frozen on a retired protocol that holds no score, because its score job fails before it stores one. The Task 1 debrief of the control arm refuses before it withholds feedback. Staff and operator lists label such a session "Old score hidden".
- Launch, staff session creation and scenario assignment refuse a family on a retired protocol with `scoring_protocol_retired:<protocol>` before they create anything (L541). Re-entry, including a study entry resume, refuses an open session frozen on a retired protocol before an expired journey freezes it. A session submitted before the request re-enters. A new Task 2 whose Task 1 session is frozen on a retired protocol refuses at launch with 409 `scoring_protocol_retired:<protocol>` before any write.
- List and CSV rows of such a session keep their other columns, leave their score columns empty and set `score_status` to `scoring_protocol_retired`. Other rows leave `score_status` empty. The run CSV and the dry-run sessions CSV end with a `score_status` column. The dry-run sessions CSV has no model confidence column. A retired row sets its group's `bonus_status` to `scoring_protocol_retired`. On a one-task run with the improvement bonus on, every row's `bonus_status` is `not_applicable` (L571).
- A score job for a session frozen on any protocol other than `steps_v1` fails before any model call with `validation_error` and a detail that starts with `scoring_protocol_retired:<protocol>`. The job does not retry.
- `POST /v1/sessions/{session_id}/score` and its fixture, replay and rescore modes are removed. Session submit starts the only score job.
- A family publishes or activates only with `scoring_protocol: steps_v1`, a scenario scoring unit, and a `scoring_binding` that the live scorer scores. Publication and the data-pack validate endpoint refuse a stored flow config of any other protocol with `scoring_protocol_retired:<protocol>`. Publication, activation, the data-pack validate endpoint, and a scenario bundle import or push refuse a family without a scoring unit with `scoring_unit_required`, then a `steps_v1` flow config with no binding with `flow_config_scoring_binding_required`. The family is then checked against its unit only, and a unit the live scorer cannot score refuses with a `scoring_*` code (L537, [scoring units](architecture/scoring.md#scenario-scoring-units)). Scenario assignment, participant link issuance (run participants, the employee upload, study and open entry), link regeneration, invite sends, launch, preview and staff session creation refuse a family or a fresh snapshot without a unit with 409 `scoring_unit_required` before any write. Issuance, regeneration, invite sends and preview refuse a retired family first, as launch does. Open entry refuses before it revokes a returning visitor's expired attempt for a new link. The package binding scores only sessions frozen without a unit.
- A new flow config accepts only `steps_v1` (L541), and one that names no protocol is `steps_v1`: an activation request, an intake draft, a bundle manifest, and a case-generated family. An activation request or an intake draft that names any other protocol returns 422 `scoring_protocol_retired:<value>`, and a bundle import or push fails with `bundle_invalid`. A case-generated family has no binding, so it cannot publish. A stored family or snapshot without the key reads as `unset`, a retired protocol.

### Steps protocol (`scoring_protocol: steps_v1`)

Families that freeze `flow_config.scoring_protocol: steps_v1` and a `scoring_binding` are scored by the AI Fluency Scorer, the binary-rubric engine (L484, L525, L536). The score job of a live session runs the engine judge for Delegation, Description, Discernment and Diligence. It stores a `steps_v1` record of levels and step statuses, with no free text and no model certainty. The rubric version is the unit label `<scenario>_v<N>` for a session with a scenario scoring unit, and `recovery_day_v1` otherwise (L537).

- Each dimension shows its level as N/5 (L502). The overall N/5 is the mean of the 4 levels, with halves rounded up (L508).
- Card writer B writes one card per dimension. The served feedback instance pins the cards the person saw to the score run. A failed card call is retried until the last attempt of the job. A failed card check, or a failed call on the last attempt, serves the levels with no cards.
- Task 1 keeps the bonus reminder (L507). Task 2 shows no bonus line (L506). Task 2 shows an Adaptive Flexibility card with one change line (L505): "Your level rose in N of 4 dimensions since Task 1.", "Your levels did not rise since Task 1." or "You kept every dimension at level 5." Code picks up to 2 steps that were no in Task 1 and yes in Task 2. It ranks them hardest first by rubric tier (hard, medium, easy), and rubric order breaks ties. Gates are not steps here. When two new steps nest (dis_9 in dis_10, dil_6 in dil_7, dil_1 in dil_9), code lists only the stronger step, and the next new step fills the second slot (L534). No card names both steps of a pair. After the change line and its arrows, under each of the three lines, code writes one sentence that names the steps in the person's voice (L533): "In this task you X and Y. In Task 1 you did neither." with two steps, "In this task you X. In Task 1 you did not." with one, and no sentence with none. X and Y are fixed past-tense phrases, one for each step. A Task 1 record of another rubric refuses the Task 2 score job (`steps_task1_rubric_mismatch`). So does a Task 1 of the attempt group that is not the session's `source_session_id` (`steps_task1_session_mismatch`).
- A binding with a Task 1 facts sheet only has no Adaptive Flexibility and no bonus (L500).
- The bonus is earned when the mean of the 4 levels rises, or when both tasks have every level at 5 (L497).
- The run CSV keeps `task1_overall_shown` and `task2_overall_shown` empty for `steps_v1`. It adds `scoring_protocol` and one level column for each task and dimension (L498).
- The Task 2 judge masks the Task 1 card text that the person repeats. A Task 2 score job that runs before its Task 1 is served fails with `steps_task1_report_missing` and is retried. A self_reflection Task 1 serves no feedback, so its Task 2 mask holds no report text.
- A staff preview gets the full score and cards. It stays out of research exports and is never the Task 1 of a Task 2 mask.
- The Feedback assistant of the chat arm explains the card steps the person saw, each with its plain question (S11, L504). Its final review covers each file the AI changed: opened, viewed or saved after the AI's last change and before submitting. A source that contradicts a card line is flagged against the step the line is about.

## Reports and coaching

All user-visible scores are whole numbers out of 5. Direct judges use the same
integer 1–5 scale as human raters. Normalized 0–1 values are internal only.

Every observed primary dimension has equal weight. Frozen rubric weights do not change that rule. Missing dimensions are omitted from the mean; no observed primary dimensions means no overall score. Developing begins at 3/5 and Strong at 4/5. **Never display model confidence to any user.**

### Human review

Reviewers can inspect evidence and record a reasoned override. Assisted review
and blind calibration are different modes. Blind ratings hide identity, model
scores, telemetry, and other ratings; they begin unrated and create immutable
receipts tied to the session, reviewer, instrument, and rubric. Adjudication
requires two blind ratings before revealing them, and reveals pooled model
output only afterward. Human ratings are not silently replaced by AI output.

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

The platform `/tryout` uses the open entry of the shared organization named by `AIW_OPEN_ENTRY_ORG_SLUG` (L604).
The confirmed organization is Tryout (`tryout`). Operators select its follow-latest scenario through `aiw_ops tryout set`.
Later library revisions reach new Task 1 sessions without changing the run or deployment settings.
Missing organization or entry returns the existing unavailable outcome. Study entry remains separate.
