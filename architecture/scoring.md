# Scoring and report integrity

Status: canonical | Last verified: 2027-01-02

[Input and serving reads](scoring-lifecycle.md) · [Live steps_v1 scoring](steps-scoring.md)

## Attempts and serving reads

[Attempts and serving reads](scoring-lifecycle.md#attempts-and-serving-reads).

## Binary-rubric scoring package

Draft 13 and the L630 engine keep revision `draft_13` and the same items, tiers, level rule and binding, so receipts tell them
apart by `rubric_sha256`.

A judge repair and the score use the same compiled rubric. The provider
schema and the Discernment row checks run first. The engine maps a row
error back to the judge's row. Both live scoring and batch reruns admit
the resulting evidence under the session's selected items. A missing
required marker still needs a judge response. Removing a scored step
can leave a prerequisite for another step, so the selected base includes
the prerequisites. Direct derivation checks saved evidence independently.

If a library unit keeps the source check (`dil_9`) and removes the specific
check (`dil_1`), the judge still reports named checks. A failed turn with
no prior AI file and no named check gives the source step the unknown
status of its prerequisite under the current rule. The engine requests no
label for the removed step. It leaves the reply, marker list and correction
record intact. A missing label for a selected step still fails validation.

The Draft 15 library scores six Discernment items. If an Assistant turn
fails before any AI file revision, the row converter supplies failed-turn
markers for unpassed legacy issue steps 8–10. A judge can also report
missing records. The engine checks those markers against the full base
rubric before it selects items. It keeps the original answer for replay.
The six-item report and checkpoint exclude the legacy steps. A duplicate,
an unknown reference or a marker on a passing step fails validation.

On both Draft 15 paths, the hand-edit step (`dis_14`) is `cannot_assess`
when there is no AI file revision. The step gives no coaching tip in that
case. A participant can still question an AI message or resolve an issue
without an AI-written file. In particular, an issue resolved by hand
cannot turn this step into `no`. Checking all the legacy steps before
selection previously allowed that change on the library path.

Once the Assistant revises a file, credit for a hand edit requires prior
AI work on the edited file. If an AI file revision precedes a failed turn,
the selected issue history still applies. A missing-record marker on a
legacy step alone cannot make the hand edit unassessable. This rule does
not recalculate stored scores. The rule is part of the scoring engine.
For an exact replay, use the engine commit recorded as `scorer_version`
along with the original unit and rubric. The rubric hash alone cannot
identify code-derived decisions. Missing evidence about the first AI
revision is a validation error. An explicit null means no AI file exists.

### Final file access

For access after the AI's last change to a file, the scorer excludes an
open or view that explicitly shows an earlier revision of that file,
including its starting revision. If the displayed revision is unknown,
the usual access rule applies. Edits and restores still count. The
Feedback assistant uses the same evidence for its final review.

### System-set fields

The card writer and [feedback chat](steps-feedback-chat.md) receive
`system_set_fields: ["from"]` for an output email whose sender name is
`[You]`. The editor shows this sender as “me” and locks the field.
The flag comes from the email header of the submitted revision. A named
sender stays editable. A matching line in the body sets no flag.
The editor supplies the date separately and the file text omits it.
The scorer and quote checks still read the original text.

### Advice on content

The card writer and [feedback chat](steps-feedback-chat.md) receive
`credit_conditions` on the two Description steps for specific content.
The compiled item's `before_file` filter determines whether the person
must give the direction before the AI first revises the target file.
Drafts 13 and 15 keep that filter even on a Description-only task.
Draft 16 removes it for these steps when the unit omits Discernment.
In that case a direction can also count after a draft.
Picking an AI option or deciding one of the task's open choices does
not earn either step. The list of excluded decisions comes from the
bound facts, even if the task omits Delegation. Only `des_3` requires
content beyond the brief. A requirement the brief gives can earn
`des_20`. One message can contain both a decision and a separate
content direction. Setting a length, a form or a style earns neither.
For new work from a draft (`del_11`), the person directs the AI to create
a new section or deliverable based on its draft. Editing existing text
does not qualify. Draft 15 requires a specific section, value or decision
as the basis. Draft 16 also accepts the draft as a whole. The generation
pin determines this rule independently of Description timing.
For a judgment (`dis_2`), the person assesses a specific part or feature
of the AI's work. A request for a change alone does not qualify. The
reasoned judgment (`dis_4`) also requires the person's reason. Asking the
AI to repair the person's own edit does not count.
These conditions do not change the scored answers.

The chat reply, example checker, recheck and repair use the same
message windows. Each timed person message lists the submitted files
the AI had already changed. These fields appear only in prompt inputs.
They supply no quotable text or score evidence.

### Card next step

Hand edits (`dis_13`, `dis_14` and `dil_8`) retain credit, praise and chat
explanations but cannot appear as next steps or chat suggestions.
Reassignment after an AI failure (`del_5`) retains credit and praise but
cannot appear as a next step, because the person cannot start it.
After privacy warnings and other level-limiting faults,
prefer the next missed step in a started chain. Next, Delegation and
Discernment take the first missed step in a fixed order. A tier sets the
score, not how readily a person takes a step up. The order follows the
steps that people with feedback took up most often on the second task of
Study 1. Delegation: decides an open choice (`del_6`), hands an open
choice to the AI with a basis (`del_9`), directs new work on a draft
(`del_11`), acts on an AI finding (`del_10`). Discernment: questions a
claim (`dis_1`), directs a content change (`dis_12`), reasoned judgment
(`dis_4`), form or style fix (`dis_3`), judges a named part (`dis_2`).
Otherwise take the easiest missed step. Rubric order breaks ties, with one exception. In units that accept
Description directions at any time, rank missed medium Description steps
by condition or limit (`des_16`) first, then specific requirement (`des_20`),
form or style (`des_6`) and content beyond the brief (`des_3`).
If no selected step qualifies, the card has no next step.
Only final reads (`dil_6` and `dil_7`) carry final review evidence.

### Card praise

The writer and its retry checkpoint use the acts that support each
credited step. Raising an issue (`dis_8`) cites the act that raised it.
Following an issue to a fix (`dis_9`) cites only acts from closed issues.
One message can raise both an open issue and a closed one. An improving
edit (`dil_8`) cites only edits marked as improvements. Other edits can
still show file access. The full score keeps its original citations.

An edit quote must occur in the added words and in one continuous
addition. The validator rejects a quote that lies wholly inside a
retained phrase in the same replacement. It keeps a new statement
intact when only part of it matches. A value in an unchanged line
elsewhere does not disqualify a new use. The comparison can miss a
reordered phrase or omit words the editor typed again.
Inline quotes and conflict citations cannot join separate changes or
fields. When the packet reports a missing parent revision, the writer
receives the file text without attributing it to the editor.

Each card lists up to three credited steps, hardest tier first and in
rubric order within a tier. The second step is stronger in the pairs
`dis_9` and `dis_10`, `dil_6` and `dil_7`, `dil_1` and `dil_9`.
Combine a pair only when both steps have credit and each cites the same
single person action. Use the actions visible to the writer after the
disclosure limits below. Ignore AI and other non-person references.
Count repeated references to one action once. Keep the
steps separate if either cites no action or several actions, even when
both cite the same set. For a combined pair, keep the stronger step in
place of the weaker one even if it ranked below third. Fill any vacancy
with the next eligible step and list the selected steps in the usual
order. This affects only praise.
Scores and top tip selection stay the same.

### Reviewing the cards

Each writer may omit praise when the cited acts support only a wrong
choice. It can credit a sound action in the same message. A mark alone
cannot establish that the submitted result was correct.

The engine checks the shape, step order, eligible acts, quotes, protected
values and evidence spans for each line. A malformed answer or a missing
or invalid required tip gets one rewrite. When no tip is required, the
writer retries once if every submitted praise line fails. One valid
praise line is enough to skip that rewrite. The first valid line for
each step wins. The engine fills gaps
from the rewrite in the original step order. It logs omitted praise by
dimension and step ID only. A well-formed empty answer with no required
tip is valid. When the report has no written lines, the receipt records
`card_check_failed` if any skill failed and `no_written_lines` otherwise.

Each skill keeps its level. The optional `card_check.failed_dimensions`
lists requested skills whose calls or checks left no usable answer.
It defaults to an empty list. If every requested skill fails, the report
records `failed`. Otherwise it records `rewritten` if a writer used its
rewrite and `ok` if none did. The engine selects
the top tip from the surviving tips. Disclosure warnings take priority.
There is no cross-card factual or repetition check.

### Confidentiality feedback

A confirmed disclosure to the AI (`dil_10`) takes priority over protected
content in a final file (`dil_5`). Both precede other faults. A confirmed
final-file leak adds one missed step even when the level did not fall.
An unknown leak retains its unassessable step only if it capped the level.
Neither an omitted nor an inapplicable gate adds a warning. Both warnings
leave the quote and example message fields empty. The card writer and chat
receive the names of final files whose revisions the scorer cited for `dil_5`,
in file order, when those revisions match submitted files.
Describe the kind of information and the rule that limits sharing without repeating protected words.

The card checks apply the task's protected-value matching rule to each
line, quote, reason and example, including replacements. The checks
report only the error code and affected field.

On a full first task, either warning makes Diligence the top tip at any
level. Next prefer a supported correction that would change a decision
or prevent use of the work. Otherwise choose the lowest level with a
next step. Break ties by fault, then page order. Subset and second-task
reports have no top tip.

When a task scores Diligence and its sharing gate (`dil_10`) confirms
that the person sent protected content to the AI, the Diligence card
selects that disclosure as its next step. This also applies when the
level was already below 5. The card cites the gate's evidence once.
The line says what to keep out of the chat. The reason says what the
person shared and which label or rule limits it. Typed, pasted or
selected words appear only as a kind of information, never as a quote.
An omitted gate, an unknown result or a request from the AI alone
cannot trigger this step. The score calculation and the separate rule
for protected content in final work stay unchanged.

Once the sharing gate confirms a disclosure, praise for a named check
(`dil_1`), a general check (`dil_2`) or a source check (`dil_9`) needs
an independent person message, answer or edit before the disclosure.
A message and its attachments count as one turn. The writer can cite
only earlier evidence for those checks. The single-action rule uses
those same eligible actions. The card fills vacant lines
from the remaining eligible steps. The trace cannot establish which
files the AI used for every later check, so this can omit a legitimate
check from praise. It changes no mark, level or correction.

The card writer and feedback chat use the task's bound source list.
They receive a `must_not_share_with_ai` flag on each file whose full
attachment counts as sharing. The flag describes the file policy.
It adds no scored item. The workspace assistant and attachment controls
do not receive this feedback metadata.

### Old-hash table

Owner decision L720 removed unpublished Study 1 results from four package files. Stored scoring
units pin three of them by sha256, directly or through a base chain:
`schemas/rubrics/study1-draft11.json`, `schemas/rubrics/study1-draft11-l630.json` and
`schemas/steps_v6/description-d13.derive.txt`. The two rubrics lost the measured share in
`calibration.removal`. With it, `steps_v6/draft11_tiers.provenance.json` lost its session list,
per-item counts and share, so its hash and the rubrics' pin of it changed. The derive text lost
one measured count.

- Only `_pin` (`aiw_scoring.rubric`) reads the old-hash table in [pin_hashes.py](../packages/aiw-scoring/src/aiw_scoring/pin_hashes.py). A new entry needs an owner decision.

## Rubric library

Snapshot `s4` uses Draft 16. Feedback reads the `dis_4` question from the frozen
snapshot. A reason may name a problem in the output itself. A request to shorten
text without identifying a problem gives no reason. Delegation uses separate
Draft 16 files. A reasoned change to a stated value can count for `del_10`.
A new section or deliverable that uses a whole draft can count for `del_11`.
A named check on a thing that matters can use `request_email` for `dil_9`,
even if the source binding excluded it.

Draft 16 accepts Description directions before and after the AI writes
a file, including directions on reply style. This applies with or without
Discernment. Feedback uses the same timing rule. It checks the bound
rubric before optional steps are removed. If no Description item has the
`before_file` filter, cards, chat, tip checks and repairs use the any-time
policy. An older unit keeps its early policy even if it omits Description.

The shared report phrases for `del_10` and `del_11` cover decisions on draft
content and use of a whole draft. They apply across snapshots.

With protected facts and the removal step selected, the Description replacement
keeps the separate protected-content rule. When the unit omits the removal step,
`s4` Discernment treats a request to remove protected content as an ordinary cut.

Every `s4` Diligence selection includes both leak gates. The optional removal
step `dil_4` alone requests the removal list. Code checks protected markers in
final files for `dil_5` (maximum level 3) and person chat acts before submission
for `dil_10` (blocks level 5). Snapshot `s3` still couples both gates to `dil_4`.
The builder and CLI default to `s3`.

`del_5` is `held` (L627): rubric selection for a scenario does not offer a held entry. No code enforces this.

[Judged unit items](scoring-judged-item.md).

## Scenario scoring units

[The Recovery Day builder](../apps/api/scripts/build_recovery_day_unit.py) defaults to
`recovery_day_v3` (Draft 15). It writes a new scoring folder and updates a registered
`study1` reference in the manifest. It refuses an existing scoring folder.
The public examples use the six Discernment items in Draft 15.
Scores from before and after this change are not comparable.

A library push advances new Task 1 launches on `follow_latest` assignments, including
unused entry links. Task 2 keeps the family copy that supplied Task 1. Pinned assignments
keep that copy for new starts too. A direct update to an existing family has different
risks, described below.

[Library push checks](scoring-library-push.md) own the admission codes, wording review and assigned-copy preservation (L618).

- A unit may name the subset of the four dimensions it scores (L760); see [Library push checks](scoring-library-push.md#dimension-set-l760) and [live steps scoring](steps-scoring.md).
- The family stores the unit in `task_families.scoring_config`; `{}` means no unit. No family read carries it. Review, publication, activation and the assigned copy keep it. Launch freezes it with its `unit_sha256` in the instrument snapshot ([instruments and evidence](instruments-and-evidence.md)).
- The Recovery Day one-shots hold production ids, so they are not in the public tree. A maintainer checkout adds them to `deploy/aws/one-shots/` as git-ignored files. The one-shot `recovery-day-unit.sql` writes the Recovery Day unit into the production Recovery Day family after the switch. `build_recovery_day_unit.py --version-label recovery_day_v1` reproduces it from the package bytes of draft 13, the `study1` binding and its facts sheets, so its label and 6 pins equal the package path. A test validates the unit on the v3 form of the family. The unit one-shot has no revert one-shot: a family without a unit refuses every new session.
- `recovery_day_v2` (L630) is the Recovery Day unit on the L630 engine. `build_recovery_day_unit.py --version-label recovery_day_v2` builds it; its label and 6 pins equal `recovery_day_v2_pins()`. The one-shot `recovery-day-unit-v2.sql` swaps the family from the exact generated v1 unit to v2. It is one generated file. `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-unit-v2 <sha>` runs it, and the data-pack validate call follows.
- A session scores on the unit frozen at its launch, so only sessions launched after a unit swap get the L630 check. Sessions launched before keep their unit and their scores. A Task 2 launched on `recovery_day_v2` whose Task 1 scored on `recovery_day_v1` launches and runs, but its score job refuses `steps_task1_rubric_mismatch`, so that participant gets no Task 2 score. The family swap therefore follows a read-only count of open Task 1 to Task 2 pairs. Acme HR has the check since `acme_hr_v8`, its library unit on `s2`.
- `recovery_day_v3` (L672, L679) is the Recovery Day unit on the draft 15 engine. The one-shot `recovery-day-unit-v3.sql` swaps the family from the exact generated v1 unit to v3. The v3 unit has its own binding file, and `check_binding` requires the family's `flow_config.scoring_binding` to name the unit's binding. So the same UPDATE writes the v3 reference; only its `binding_sha256` changes. Guards after the write refuse any change of `scoring_config` or `flow_config` other than the unit and the binding reference. A later activation of the family must send the v3 reference; the earlier one refuses `scoring_binding_reference_mismatch`. A session launched before the swap scores on its own snapshot. `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-unit-v3 <sha>` runs it, after the read-only count of open pairs, and the data-pack validate call follows. The count file prints the family's unit state and binding reference state.

### Protected evidence and item selection

AI-revision scope still uses submitted file titles.
If final files share a title, an AI revision cannot identify its slot; `dil_4` can apply across those slots.

The unit rubric and binding hashes change when unit options change.
Repin the overlay, effective facts, binding reference and unit hash after protected facts change.
`steps_v1`, steps version 6 and `SCORER_VERSION` stay unchanged: live steps results identify the engine SHA and unit pins.

## Score versions

`record_score_version` in [score runs](../apps/api/app/services/score_run.py) writes each
version under the session row lock. It adds a completed `lab_import` run with
`is_current` false and a `steps_v1` result with no model traces and the steps constants.
Under `recovery_day_v3` the run takes `created_at` of the session's served run and the result takes
`scored_at` of its result; under `recovery_day_v1` both are the import time.
Its scores are `steps_scores` of the record: each dimension level / 5, and the mean of the
4 levels / 5 as `overall_score`; a record with fewer than 4 dimensions (L760) has no `overall_score`. `scorer_version` holds the short engine sha.
It inserts both rows itself and never uses `finalize_score_attempt`. The evaluator conformance
scan (SLO probe) leaves out non-current `lab_import` rows, retired-protocol score rows and
their reports before its row limit. `assert_evaluator_conformance` runs `check_score_record`.
It never calls `complete_score_run`, so serving reads, reports, dashboards, the CSV, the
bonus, and served feedback do not change.
