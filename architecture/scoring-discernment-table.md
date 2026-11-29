# Discernment from a candidates table

Status: canonical | Last verified: 2026-11-27 (the family swap one-shot is not in the public tree; L664-L672: third engine rubric `study1-draft15.json`, six Discernment items, `dis_14`, `recovery_day_v3` unit tool, library snapshot `s3`, `dis_14` card wording; L679: the family swap writes the v3 binding reference)

The third engine rubric, `study1-draft15.json` (revision `draft_15`), scores Discernment from a
table that code builds, and derives six items. Description, Delegation and Diligence equal
draft 13: their judge requests are byte-equal. Draft 13 and the L630 engine stay in the package
with their bytes, pins and levels.

## Candidates table

The rubric carries a `candidates_contract` for Discernment: builder `discernment_table`, the
template `template-candidates-d15.txt`, the row wire `discernment-d15-rows.schema.json`, the prose
`discernment-d15.txt` and `discernment-d15-output.txt`, and the generation plan
`study1-draft15-generation.json`. Each file is pinned by sha256 in the rubric.

`candidates_final.build_table` reads the session trace and lists one row per person act: each
person message after the first AI output, and each saved edit or restore. A row prints the titles
of the AI revisions that came before it. The judge answers one `dis_rows` entry for each row and
no entry for any other act.

| Row field | Row kind | Meaning |
|---|---|---|
| `dis_questions_claim` | message | asks whether an AI claim is true or where it comes from |
| `dis_judges_part` | message | names written output and states a judgement of it |
| `dis_fixes_form` | message | asks for a change of form, length, tone or style |
| `dis_reasoned` | message | gives a reason of the person's own |
| `dis_content_changes` | message | asks the AI to add, cut or change content |
| `dis_things` | message | facts-sheet ids on which the row raises an issue (evidence only) |
| `dis_hand_edit` | saved edit | the person changed content by hand |
| `dis_unreasoned_edits` | saved edit or restore | facts-sheet ids whose value the edit sets |

`dis_final` holds one entry for each id in `dis_things` or `dis_unreasoned_edits`: the state of
that id in the submitted deliverables (`right`, `wrong` or `absent`) and, for `right` and `wrong`, the final
revision that shows it. An `absent` entry carries no act (`final_act_state_mismatch`).

`row_errors` refuses an answer before derivation. Codes include `unknown_candidate_row`,
`duplicate_candidate_row`, `missing_candidate_row`, `field_on_edit_row`, `things_on_edit_row`,
`things_without_act`, `hand_edit_not_edit` and `missing_final_entry`. The engine sends the located errors back in the repair round, as for every
other dimension. The final-state transform then writes the row answer onto the existing field
wire, and the draft 13 validation, correction and evidence rules run on it. Three steps differ on
this engine: the closer correction skips an issue that a present final revision closes; evidence
admission checks the code-built `dis_hand_edits` list (each act is a packet `person_edit`,
`invalid_hand_edit_evidence`); and `dis_14` reads that list in place of the `hand_fix` selection.

## Items and level

| Item | Tier | Yes when |
|---|---|---|
| `dis_1` | hard | a row has `dis_questions_claim` |
| `dis_2` | medium | a row has `dis_judges_part` |
| `dis_3` | medium | a row has `dis_fixes_form` |
| `dis_4` | medium | a row has `dis_reasoned` |
| `dis_12` | medium | a row has `dis_content_changes` |
| `dis_14` | hard | a qualifying hand edit stands (L668, L670) |

`study1-draft15-tiers.json` owns the tiers. The level rule is L521, unchanged.

`dis_14` uses the `hand_fix` reducer on code evidence from qualifying edit rows. An edit row
qualifies when `dis_hand_edit` is true, the row is a saved edit and not a restore, and an AI
revision of the same deliverable came before it. A `wrong` final state on an id of the row vetoes that
row. Another clean edit row on the same deliverable can still earn the item.

`dis_8`, `dis_9`, `dis_10` and gate `dis_11` do not score on this engine. The issue evidence
(`dis_things`, `dis_final`) stays in the answer. `dis_13` keeps its draft 13 meaning, rule and
wording for every session scored on draft 13 or L630; `dis_14` is a separate id so that stored
cards and one export key never mix two meanings. The prompt text calls the hand-edit field
"item 13"; that label is prompt text.

## Unit rules

`compile_unit` selects this engine when the unit rubric carries `candidates_contract`. It refuses:

- `unit_discernment_set_locked`: the scored Discernment items differ from the six. A unit cannot
  drop one of the six or add `dis_8`, `dis_9` or `dis_10`.
- `unit_rubric_locked`: a draft 13 or L630 unit that carries the candidates contract, or that
  claims an owner lock from L664 to L671.

The engine accepts the same judge efforts as draft 13. `version_pins` adds the template and row
wire hashes to the prompt pins of a unit on this engine; the pins of draft 13 and L630 units do
not change.

## Readers

- `step_items_v6.rules` and `step_markers_v6` add the `dis_8`, `dis_9` and `dis_10` rows and their
  failed-turn markers only when the answer has `dis_issues`. A library unit that drops the three
  items has no such field, so a session whose AI turn failed (case 1 and case 2) scores without an
  invalid answer. On this engine a case 1 session scores the six items. Draft 13 and L630 answers
  carry `dis_issues` and keep their rows.
- `judge_checkpoint` keeps a focus step only when the session rubric scores it, for this engine
  and for library units. `cards_b_data.focus_ref` returns no focus when the answer has no issue
  record.

## Library snapshot s3

Snapshot `s3` pins the draft 15 engine, its generation plan and the layout `s3-layout.json`. It
holds 33 entries: the 36 of `s2` without `dis_8`, `dis_9`, `dis_10` and `dis_13`, plus `dis_14`.
`s1` and `s2` keep their files, layouts, hash inputs and item hashes.

- The snapshot names `entry_body: draft_15` and `fixed_dimensions: [discernment]`.
  `library_bodies.resolve_body` gives each entry the body that the snapshot selects. The five
  shared ids (`dis_1`, `dis_2`, `dis_3`, `dis_4`, `dis_12`) keep their legacy body and carry a
  `draft_15` body under `bodies`. `dis_14` has `engine: draft_15` and no legacy body, so `s1` and
  `s2` do not load it. A shared entry without the selected body refuses
  `library_entry_body_missing:<id>`.
- Discernment is a fixed dimension: no item owns a span of its prompt or row schema, and no item
  choice in any dimension changes the Discernment request bytes. Assembly gives Discernment the
  session facts even when the unit drops a Diligence item. A choice whose Discernment items
  differ from the six refuses `unit_discernment_set_locked`.
- A library unit on `s3` with every other item chosen sends requests equal to the draft 15 unit
  without a library. `library_assembly.assemble` and `schemas` build every request.
- `build_library_unit.py` pins every new library unit to draft 15 and `s3` (L672). It reads a
  source bundle with or without a library (`s1` or `s2`), keeps its choices in the other three
  dimensions, replaces the engine fields and the Discernment choice, and writes a new unit
  after full admission. A source revision that names an engine rubric becomes the draft 15
  revision in the rubric, the binding and the tier source; a scenario revision stays. A
  Recovery Day source gets the binding id `recovery_day` with its facts under `scenario/`; the
  reserved `study1` binding stays for `recovery_day_v1`, `recovery_day_v2` and `recovery_day_v3`.
- `catalogue --snapshot s3 --write` generates the pages under
  [`docs/library/s3/`](../packages/aiw-scoring/docs/library/s3/index.md). The shared Discernment
  judge text and row wire render once, in `discernment.md` and its continuation pages; each of
  the six entry pages links to it. `check`, `export` and `catalogue` still default to `s2`.
  `catalogue` accepts `s2` and `s3`; any other snapshot refuses
  `library_catalogue_snapshot_unsupported` before a page is read or written.

## Card wording

`dis_14` has the question "Changes the content of the AI's output by hand" and the phrase
"changed the content of the AI's work by hand" (L672) in `step_questions.json`, `AF_PHRASES` and
its library entry; the parity tests hold the three copies equal. A session on this engine shows
the six items on the participant card, the Adaptive Flexibility line, the feedback chat data and
the session record. The wording rows of `dis_8`, `dis_9`, `dis_10` and `dis_13` stay for stored
sessions.

## Recovery Day unit

`build_recovery_day_unit.py --version-label recovery_day_v3` builds the Recovery Day unit on this
engine from package bytes (`recovery_day_v3.py`): the rubric, the binding `study1-binding-d15.json`
and the two facts sheets. `scoring_unit_checks` admits the label only with
`recovery_day_v3_pins()`. A Task 2 on this unit after a Task 1 on `recovery_day_v1` or
`recovery_day_v2` refuses with `steps_task1_rubric_mismatch`, as for every rubric change between
tasks. `check_binding` admits the reserved `study1`
binding id for a unit with the shipped `recovery_day_v1` and `recovery_day_v2` pins, as before, and
with the exact binding and facts pins of `recovery_day_v3`; the reserved id with any other pins
refuses `scoring_binding_id_reserved`.

The family swap (the one-shot `recovery-day-unit-v3.sql`, L679) writes the unit and
the v3 reference to `flow_config.scoring_binding` in one UPDATE. The reference keeps the id `study1`
and its `facts_sha256`; only `binding_sha256` changes. See [scoring](scoring.md).
