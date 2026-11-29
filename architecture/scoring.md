# Scoring and report integrity

Status: canonical | Last verified: 2026-11-28 (L720: old-hash table for three pins whose files lost Study 1 results, no `share` in `calibration.removal`; the Recovery Day one-shots hold production ids and are not in the public tree; no production family id; no partner or private repository name: the package's origin is a private research repository, and the HR units are `acme_hr_v7` and `acme_hr_v8`; L679: `recovery_day_v3` family swap one-shot; L673: score-version import accepts `recovery_day_v3`, original dates; L672: library snapshot `s3`, new library units on draft 15; L664-L672: third engine rubric `study1-draft15.json`, [Discernment from a candidates table](scoring-discernment-table.md); L630 ruling 4: new library units, `check`, `export` and `catalogue` on `s2`; L630: second engine rubric with the narrowed Discernment item 11 check, snapshot s2, `recovery_day_v2` and its one-shot; L627: library status held; L618 Track 4b: judged unit items; L618: library push admission and assigned-copy preservation; L618: one library assembly path, pinned selection, data triggers and frozen-unit parity; L618: build-time rubric library, core usage records, resolved hashes and flow export pieces; W4 item 16: typed engine refusals; W4 item 14: one source-title rule, `source_title`; repair round 3: strict protected-field validation; repair round 2: ordinal suffixes and quote sharing without packet changes; repair round 1: sent quotes, protected-source identity, bounded markers and located refusals; L554/L562/L563: per-unit item exclusion, normalized protected-content matching, source attachments and welcome-email leak scope; L553: a steps_v1 packet reads an output_html_v1 or source_html_v1 revision as its scoring text over the apps/api parsers, and its Add to chat entry shows the checked quoted text of the context item; L541: the study entry resume refuses before the expiry freeze; L539: every submission read mode refuses a retired session; a Task 2 report detail over a retired Task 1 score answers; L541: the reviewer profile counts retired sessions apart from its dimension bias; L539: the dry-run sessions CSV has no model confidence column; the Recovery Day unit revert one-shot removed; a new Task 2 on a retired Task 1 refuses at launch; scoring_unit_required: publication, activation, validate, bundle import, push and offline check, assignment, participant link issuance, link regeneration, invite sends, open-entry autorevoke, launch, preview and staff session creation refuse a family or fresh snapshot without a unit, and the package binding scores only sessions frozen without one; seeds carry their folder's unit and refuse a folder without scoring/; `AIW_MODEL_PROVIDER=smoke`: steps_v1 judge and cards on the fixed-reply smoke transport, no network call, refused in production; L541: a retired request protocol keeps its named code; re-entry refuses before the expiry freeze; a control-arm debrief refuses before feedback_withheld; a new flow config accepts steps_v1 only; the defense session build and re-entry of an open session refuse a retired frozen protocol, reassignment checks the reused copy; the Recovery Day switch revert one-shot removed; a fairness smoke run counts retired sessions apart; the candidate debrief, self-assessment and self-reflection refuse an unscored session frozen on a retired protocol; L538: a single-attempt session scores as a Task 1 of its own; L536-L538: scenario scoring units: bundle section, unit checks, family and snapshot storage, live scoring and wording from the session unit, Recovery Day unit one-shot; L537: lab import Recovery Day only; L542: Recovery Day family on steps_v1; L538: seeds through library bundles, deck_smoke binding out of the package; L537: score-completion averages count unit labels; L539: stored score copies in fairness runs, evidence packets, session digests and memory entries return 409 or score_status; L541: aggregates count retired sessions apart, score-completion averages and job results that hold a score leave out retired scores, launch refuses a retired family, candidate final state, "Old score hidden" label; L539: moves and legacy scorer code removed, retired rows return 409 or score_status, score job failure, POST /score removed, seed writes no scores; refusal codes, publish and activation need steps_v1 and a binding the live scorer scores; L536 names: AI Fluency Scorer, version label `recovery_day_v1`; steps_v1 feedback chat inputs; live steps_v1 score job: records, transport, served cards, serve fence, resume, previews, L505/L533/L534 Adaptive Flexibility steps; operator score-version import; aiw-scoring workspace package)


[Input and serving reads](scoring-lifecycle.md) · [Live steps_v1 scoring](steps-scoring.md)

## Attempts and serving reads

[Attempts and serving reads](scoring-lifecycle.md#attempts-and-serving-reads).

## Replay and calibration

Evaluator replay retired with the legacy scorer. Retained call records keep their
fingerprints and `winner` flags; no score job reads them.

Assisted review permits reasoned overrides. Blind calibration hides candidate
identity, model output, telemetry, and other raters, initializes ratings as
unrated, and stores immutable instrument-bound receipts. Adjudication requires
two blind ratings and reveals them before pooled model output. Implementation:
[calibration records](../apps/api/app/services/calibration_records.py),
[submission reviews](../apps/api/app/services/submission_reviews.py) and
[blind review](../apps/api/app/services/blind_review.py).

## Binary-rubric scoring package

The AI Fluency Scorer (L536), the binary-rubric engine, is the uv workspace package
[aiw-scoring](../packages/aiw-scoring) (import name `aiw_scoring`), moved from an
engine branch in a private research repository outside this one (L484, L496, L525, L526). It holds the engine modules, the
saved-run tools in `scripts/`, and synthetic tests.
Rubrics, bindings, schemas, prompts, and rating facts sheets ship as package data.
`resolve_binding` serves the shipped binding `study1`, the binding live scoring pins (`version_pins`).
`compile_unit` builds the binding of a scenario scoring unit from its files ([Scenario scoring units](scoring.md#scenario-scoring-units)).
The `deck_smoke` binding left the package; the deck-smoke bundle carries it in its unit (L538).
`load_rubric` and `load_package_rubric` in `aiw_scoring.rubric` read them through
the package root and check each pinned block by sha256. Pins keep their
`src/aiw_research/...` and `rating/...` paths; the package root maps them to package files
and refuses every other pin.
Three engine rubrics ship. `study1-draft15.json` scores Discernment from a code-built candidates table and
derives six items ([Discernment from a candidates table](scoring-discernment-table.md), L664-L672); its other
three dimensions equal draft 13. `study1-draft13.json` is draft 13. `study1-draft13-l630.json` is draft 13
with the L630 Discernment text: the judge checks final facts only for the ids in its `dis_unreasoned_edits`
list (item 11). One class scores differently from the full check: a submitted deliverable is missing, at least
one wrong fact still stands, and every such fact lies outside the unreasoned edits. The narrowed list is then empty, so the answer
needs the item 11 cannot-assess marker, and item 13 is "cannot assess". The pilot data had no session with a
missing deliverable. Its base `study1-draft11-l630.json` pins `steps_v6/discernment-l630.txt` and
`discernment-l630.schema.json`; its generation plan moves only the end of the last Discernment range.
Draft 13 and the L630 engine keep revision `draft_13` and the same items, tiers, level rule and binding, so receipts tell them
apart by `rubric_sha256`. The draft 13 files stay byte-equal, so `version_pins()` and the frozen
`recovery_day_v1` and `acme_hr_v7` units keep their bytes. `recovery_day_v2_pins()` gives the 6 pins of the
`study1` binding on the L630 engine; only the rubric and prompt pins differ from `version_pins()`.
The API image installs the package. The scoring unit checks, the score-version import and the live `steps_v1`
score job (all below) call it. The `backend-checks` CI job runs ruff and pytest on
`packages/aiw-scoring`.

### Old-hash table

Owner decision L720 removed unpublished Study 1 results from four package files. Stored scoring
units pin three of them by sha256, directly or through a base chain:
`schemas/rubrics/study1-draft11.json`, `schemas/rubrics/study1-draft11-l630.json` and
`schemas/steps_v6/description-d13.derive.txt`. The two rubrics lost the measured share in
`calibration.removal`. With it, `steps_v6/draft11_tiers.provenance.json` lost its session list,
per-item counts and share, so its hash and the rubrics' pin of it changed. The derive text lost
one measured count.

- [pin_hashes.py](../packages/aiw-scoring/src/aiw_scoring/pin_hashes.py) holds a table with one entry for each of the three pin paths: the old sha256 and the new sha256.
- `_pin` in `aiw_scoring.rubric` accepts a declared hash that equals the hash of the current bytes. For a path in the table, it also accepts the entry's old hash when the block is the whole document and the current bytes have the entry's new hash. Any other byte change still refuses `reference_hash_mismatch`. The receipt records the declared hash.
- The engine rubrics `study1-draft13.json`, `study1-draft13-l630.json` and `study1-draft15.json` keep their bytes and their old pins. So every stored unit, the library snapshots `s1` to `s3`, `version_pins()`, `recovery_day_v2_pins()` and every unit hash keep their values. No stored unit and no production data changed.
- `calibration.removal` keeps `item`, `threshold` and `removed`, and they stay pinned. `share` left `calibration.removal` in `rubric.schema.json` and `rubric-candidates.schema.json`, so a rubric with a share refuses at the schema. The contract check `removal_decision` (the share against the threshold) left `rubric_checks._check_tiers`, and `require_final_tiers` no longer reads a share.
- Only `_pin` reads the table. A new entry needs an owner decision.

## Rubric library

The rubric library build (L618) stores 30 scored steps and 6 gates in
[`schemas/library/entries/`](../packages/aiw-scoring/src/aiw_scoring/schemas/library/entries).
Each entry copies its draft 13 item or step row, policy, tiers and card wording.
35 entries have status `core`; `del_5` is `held` (L627): the flow's selection stage does not offer a held entry. Usage records name each live unit and its owner lock.
Judge text stays in the existing pinned files. Snapshot `s1` holds source-owned
byte ranges, schema ownership, unit-item insert points and item hashes.
`aiw_scoring.library_layout` derives source-owned cuts; `library_assembly` joins every engine request.
Library units use the pinned snapshot layout and refuse a different generation plan.
Snapshot `s2` (L630) pins the L630 engine rubric, its generation plan and the layout `s2-layout.json`.
The entries do not change. Only the item hash of `dis_13`, which owns the item 11 block, differs from `s1`.
Snapshot `s3` (L672) pins the draft 15 engine with Discernment as a fixed dimension
([Discernment from a candidates table](scoring-discernment-table.md#library-snapshot-s3)).
`build_library_unit.py` pins every new library unit to draft 15 and `s3` (L672; before that the L630 engine and `s2`, L630 ruling 4).
`check`, `export` and `catalogue` default to `s2`. The internal `load_snapshot` keeps `s1` as its default.
`library_choice_for` gives `s3` for a rubric with a candidates contract and `s1` for every other rubric; the builder uses that choice.

`uv run python -m aiw_scoring.library check [--snapshot s1]` checks a snapshot (default `s2`) against the
engine rubric it pins, and the promotion rule.
Status `library` requires at least two distinct scenarios and a unit/lock pass record for each.
The rule excludes `core` and `held` entries. Item hashes cover resolved scoring bodies;
status, card wording and card selection metadata remain outside the item hash.
`catalogue --write` generates the [catalogue](../packages/aiw-scoring/docs/library/index.md) from `s2`;
`catalogue --check` detects drift. `export [--snapshot s1]` (default `s2`) exports flow fields and owned
text pieces with activation values, plus the snapshot id, layout pin and item hashes,
as JSON. These commands are build tools.
The scoring path continues to use its existing pins.

[Judged unit items](scoring-judged-item.md).

## Scenario scoring units

[Library push checks](scoring-library-push.md) own the admission codes, wording review and assigned-copy preservation (L618).

A scenario bundle carries its rubric as a scoring unit in its `scoring` section (L536, L537;
[ScoringUnit](../apps/api/app/schemas/scoring_units.py)): `version_label`, `rubric`, `binding`,
optional `tiers` and `wording`, and `files`, the text of each unit file by path. aiw_ops keeps
the unit as `scoring/unit.yaml` and the files under `scoring/`, byte for byte.

- `compile_unit` (`aiw_scoring.unit`) builds the binding, rubric and facts sheets from the unit files. The rubric is an engine rubric (draft 15 when it carries `candidates_contract`; else draft 13, or the L630 engine when its `base` pin names the L630 base), or a derivation of it that changes only `items`, `tiers`, `scenario_id`, `revision`, `owner_locks`, `protected_match`, `exclude_items` and `library`; its items start with that engine's items, unchanged and in order. A draft 13 rubric that names L630 in `owner_locks` refuses `unit_rubric_locked`. `unit_sha256` hashes the canonical unit JSON.
- `check_scoring_unit` ([scoring unit checks](../apps/api/app/services/scoring_unit_checks.py)) runs at publication, activation, the validate endpoint, a bundle import or push, and `aiw_ops scenarios check`. It checks file paths and sizes, tiers, engine pins, items, the binding (one facts sheet for each task 1 to N), the facts sources against the candidate-visible materials, deliverable roles, the primary source label and the wording. Each refusal has a fixed `scoring_*` code. Its detail names only unit file paths, item ids, attempt keys and field paths. A package pin whose bytes differ from the running scorer refuses with `scoring_engine_pin_mismatch:<path>` (L539). A `recovery_day_v1` unit needs `version_pins()`, a `recovery_day_v2` unit needs `recovery_day_v2_pins()` and a `recovery_day_v3` unit needs `recovery_day_v3_pins()` (`scoring_version_label_invalid`); only these 3 labels may hold `rating/` files. The engine raises `RubricError` with a `code` and an engine-built `location`; the check maps the code and passes safe locations; library item codes extract only an id checked against the item-id pattern from the message. An unmapped code refuses as `scoring_unit_invalid:<code>`, or `scoring_unit_invalid:engine` when the code is not a plain engine code.
- A bundle import or push refuses a version label that the library already stores with other unit bytes (`scoring_version_label_reused`).
- The family stores the unit in `task_families.scoring_config`; `{}` means no unit. No family read carries it. Review, publication, activation and the assigned copy keep it. Launch freezes it with its `unit_sha256` in the instrument snapshot ([instruments and evidence](instruments-and-evidence.md)).
- A family or a fresh snapshot without a unit gets no new session, assignment or library write. A bundle import, dry run, push, revert of a stored revision or `aiw_ops scenarios check` without a `scoring` section refuses with 422 `scoring_unit_required`. Scenario assignment, re-assignment of a reused copy, participant link issuance, link regeneration, invite sends, launch, preview and staff session creation refuse with 409 `scoring_unit_required` before any write. Issuance covers run participants, the employee upload, study and open entry (`assessment_participant_payload` in [run lifecycle](../apps/api/app/services/assessment_runs_lifecycle.py)). Regeneration and a single invite check the family of a participant without a session; the run invite batch checks the run family once. The employee upload checks before it adds the batch, and open entry before it revokes a returning visitor's expired attempt or releases the entry token. Open entry runs the due freeze first, so a session that the freeze submits still resumes. Each refuses a retired family first, as launch does (`require_launchable_family`, `require_scoring_unit` and `insert_launch_session` in [launch insert](../apps/api/app/services/assessment_launch_insert.py)). A draft may stay without a unit. A defense session copies its source snapshot, so it keeps the source session's scoring path.
- A session with a frozen unit scores on that unit and never on the package registry (L538, [Live steps_v1 scoring](steps-scoring.md#live-steps_v1-scoring)). The public examples generator-smoke, deck-smoke and html-formats-demo carry their own unit in `scoring/`.
- The Recovery Day one-shots hold production ids, so they are not in the public tree. A maintainer checkout adds them to `deploy/aws/one-shots/` as git-ignored files. The one-shot `recovery-day-unit.sql` writes the Recovery Day unit into the production Recovery Day family after the switch. [build_recovery_day_unit.py](../apps/api/scripts/build_recovery_day_unit.py) builds it from the package bytes of draft 13, the `study1` binding and its facts sheets, so its label and 6 pins equal the package path. A test validates the unit on the v3 form of the family. The unit one-shot has no revert one-shot: a family without a unit refuses every new session.
- `recovery_day_v2` (L630) is the Recovery Day unit on the L630 engine. `build_recovery_day_unit.py --version-label recovery_day_v2` builds it; its label and 6 pins equal `recovery_day_v2_pins()`. The one-shot `recovery-day-unit-v2.sql` swaps the family from the exact generated v1 unit to v2. It is one generated file. `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-unit-v2 <sha>` runs it, and the data-pack validate call follows.
- A session scores on the unit frozen at its launch, so only sessions launched after a unit swap get the L630 check. Sessions launched before keep their unit and their scores. A Task 2 launched on `recovery_day_v2` whose Task 1 scored on `recovery_day_v1` launches and runs, but its score job refuses `steps_task1_rubric_mismatch`, so that participant gets no Task 2 score. The family swap therefore follows a read-only count of open Task 1 to Task 2 pairs. Every library unit that `build_library_unit.py` builds pins `s2` and gets the L630 check; a stored unit keeps the snapshot it pins. Acme HR has the check since `acme_hr_v8`, its library unit on `s2`.
- `recovery_day_v3` (L672, L679) is the Recovery Day unit on the draft 15 engine. The one-shot `recovery-day-unit-v3.sql` swaps the family from the exact generated v1 unit to v3. The v3 unit has its own binding file, and `check_binding` requires the family's `flow_config.scoring_binding` to name the unit's binding. So the same UPDATE writes the v3 reference; only its `binding_sha256` changes. Guards after the write refuse any change of `scoring_config` or `flow_config` other than the unit and the binding reference. A later activation of the family must send the v3 reference; the earlier one refuses `scoring_binding_reference_mismatch`. A session launched before the swap scores on its own snapshot. `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-unit-v3 <sha>` runs it, after the read-only count of open pairs, and the data-pack validate call follows. The count file prints the family's unit state and binding reference state.

### Protected evidence and item selection

The unit rubric can set `protected_match` to `normalized_string`. Omission keeps `exact_string`.
The shared policies, derivation schema, prompts and Recovery Day receipts retain their original bytes.
`unit-options.schema.json` validates the opt-in fields separately.
Normalization folds letter case, whitespace runs, non-breaking spaces, dash variants and curly quotes.
Each normalized match requires that the adjacent characters are neither letters nor digits.
A marker ending in a digit also accepts `st`, `nd`, `rd` or `th` followed by a boundary or text end.
Known miss: `Dec 9` does not match `Dec 9am`; a time suffix is not an ordinal.
A slash is a boundary, so `12/9` matches `12/9/2026`; `9 Dec` does not match `29 Dec`.
Sharing, final leaks and `dil_4` applicability use the same match function.

Each `must_not_share` entry is an object with only `id`, `text`, `markers`, `source_ids` and `deliverables` keys.
Its `markers` value must be a non-empty list of non-blank strings.
Invalid rows, unknown keys and invalid markers refuse with the task and entry index.
Each entry can name `source_ids` and `deliverables`.
Source ids must belong to that task's facts sources. Deliverables must name slots of that attempt's visible materials.
An empty `deliverables` list is refused; an absent key applies the rule to every deliverable.
An empty `source_ids` list is refused; an absent key adds no sharing checks by source identity.
Scoped AI revisions resolve through the submitted files and the frozen brief labels.
Missing role mappings fail explicitly.

A unit includes candidate `workspace_source_attached` events before submission only for sources named in `source_ids`.
Each event becomes an F act using the existing Add to chat label and the artifact's stored source title.
Source titles resolve to facts source ids after removing one leading `sources/` prefix on each side.
`aiw_scoring.protected_content.source_title` owns this rule; `engine_api` exports it, and every package and `apps/api` comparison calls it.
Each protected source must match exactly one visible workspace source at the bundle check.
Refusals locate the attempt, protected entry and source reference.
Quotes also resolve through their revision's artifact title.
A missing source title supplies no guessed source identity; quoted text can still match a marker.
Quotes count only when their context item names a consuming candidate request sent before submission and has no removal timestamp.
Quote add and removal entries remain in the packet as on main.
Only sharing acts exclude unsent quotes; other attached sources remain absent from person-act timing facts.
Sent quote bodies are now matched for every unit with `must_not_share`, including under `exact_string`.
The substring rule stays unchanged; the expanded act set can change protected units' results under a new engine SHA.
Recovery Day is unaffected because `must_not_share` is empty for both tasks.
Person messages and person answers use the same selected match policy.
A sharing act cites the attach, quote or message itself in `dil_10` and blocks level 5.
Recovery Day has no protected source ids, so attachment events remain absent from its packets.

`exclude_items` names shared item ids omitted from scored item answers, status maps and card steps.
The Description floor remains required. Each dimension retains at least four items.
The remaining items keep their tiers. The level rule does not rescale thresholds:
levels 1 through 5 require `(yes, medium_or_hard, hard)` of
`(0,0,0)`, `(1,0,0)`, `(2,1,0)`, `(3,2,0)` and `(4,2,1)` in every dimension.
Blocking faults still limit level 5; the leak cap still applies.
Judge evidence shared with retained rules remains available for those rules.
Without `library`, excluded items still reach the judge, and their raw answers and correction records remain stored.
A unit with both `library` and `exclude_items` refuses with `unit_library_exclude_conflict`.
With `library`, unchosen items leave prompt pieces,
Output fragments, schema properties, required fields and item enums. Shared sources stay when an owner stays.
The floor, minimum, tiers and gate-parent rules are checked at unit compilation.
Choosing every snapshot item preserves legacy request bytes, levels, statuses and cards.
An inactive `dil_5` keeps its stored `no`; `dil_10` keeps its code-fault activation behavior.
Library metadata and base projections are cached; validator keys use content and trigger values.
`trigger_on` resolves activation data; `judge_sources` supplies the selected active answer fields.
A new nonempty trigger selects existing evidence kinds without Python changes; a new evidence kind needs its own rules.

AI-revision scope still uses submitted file titles.
If final files share a title, an AI revision cannot identify its slot; `dil_4` can apply across those slots.

The unit rubric and binding hashes change when unit options change.
Repin the overlay, effective facts, binding reference and unit hash after protected facts change.
`steps_v1`, steps version 6 and `SCORER_VERSION` stay unchanged: live steps results identify the engine SHA and unit pins.

## Score versions

An operator imports lab score versions with
`POST /v1/operator/organizations/{organization_id}/score-versions/import`
([import](../apps/api/app/services/score_version_import.py)). One request holds one
chunk of at most 2 MB: format `aiw-score-versions/1`, version label `recovery_day_v1` or
`recovery_day_v3` (L673), source `lab_import`. The import makes no model call. Any other label, `draft_13` included, is
`score_version_label_unknown`. The import never serves a version; a separate operator step does
([Serving a stored score version](score-switch.md)). `draft_13` is the lab revision of the rubric file; lab
receipts, run configs and saved cells carry it (L536).

- The 6 sha256 pins (rubric, prompt, levels table, binding, tier source, facts) must equal the deployed pins of the label: `version_pins()` for `recovery_day_v1`, `recovery_day_v3_pins()` for `recovery_day_v3`. Each mismatch has its own `score_version_<pin>_pin_mismatch` code. `engine_sha`, `model_route` and `reasoning_effort` are recorded.
- Each session must exist in the target organization, must not be a preview, and must belong to a family in `family_ids`. Its version label, read as the scorer reads it, must be `recovery_day_v1` (`score_version_scenario_unsupported`, L537); a frozen unit that the scorer cannot read refuses with the scorer's code. Its `attempt_index` must equal the entry task, and it must have a served completed `moves_v1` run.
- The server recomputes `entry_sha256` over the entry. An entry with a non-finite number is `score_version_entry_invalid`. The stored `StepsSessionRecord` leaves out `session_id`, `task`, and the free-text `ref` and `note` of each `cannot_assess` row.
- A session that holds a version with the same label and `entry_sha256` is `unchanged`. A different `entry_sha256` is `score_version_conflict`. A stored version is never overwritten.
- A dry run writes nothing. A real run writes nothing when a session is refused or conflicts (409 `score_version_import_refused`).

`record_score_version` in [score runs](../apps/api/app/services/score_run.py) writes each
version under the session row lock. It adds a completed `lab_import` run with
`is_current` false and a `steps_v1` result with no model traces and the steps constants.
Under `recovery_day_v3` the run takes `created_at` of the session's served run and the result takes
`scored_at` of its result; under `recovery_day_v1` both are the import time.
Its scores are `steps_scores` of the record: each dimension level / 5, and the mean of the
4 levels / 5 as `overall_score`. `scorer_version` holds the short engine sha.
It inserts both rows itself and never uses `finalize_score_attempt`. The evaluator conformance
scan (SLO probe) leaves out non-current `lab_import` rows, retired-protocol score rows and
their reports before its row limit. `assert_evaluator_conformance` runs `check_score_record`.
It never calls `complete_score_run`, so serving reads, reports, dashboards, the CSV, the
bonus, and served feedback do not change.
