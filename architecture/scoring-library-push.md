# Library unit admission and push review

Status: canonical | Last verified: 2026-11-12 (L630 ruling 4: the builder always pins the L630 engine and `s2`; L618, D17 and D18: judged question/heading equality; library push checks, wording review, assigned-copy preservation and the library bundle builder)

`check_scoring_unit` calls
[`scoring_unit_library.py`](../apps/api/app/services/scoring_unit_library.py)
at push, import, validate, publication and activation.
The snapshot check returns for a rubric without `library`.
Judged-wording checks run for every scoring unit.
The check compares the snapshot pin with the installed package's snapshot bytes.
The engine owns selection validation. The API maps its refusals:

| Engine code | Push code |
| --- | --- |
| `unit_library_snapshot_unknown` | `scoring_library_snapshot_unknown` |
| Snapshot bytes differ from the unit pin | `scoring_library_snapshot_pin_mismatch` |
| `unit_item_hash_mismatch` | `scoring_item_hash_mismatch` |
| `unit_item_tier_mismatch` | `scoring_item_tier_mismatch` |
| `unit_gate_parent_missing` | `scoring_gate_parent_missing` |
| `unit_gate_required` | `scoring_gate_required` |
| `unit_library_exclude_conflict` | `scoring_library_exclude_conflict` |
| `unit_library_plan_mismatch` | `scoring_library_plan_mismatch` |
| `unit_exclude_items_floor` | `scoring_unit_invalid:unit_exclude_items_floor` |
| `unit_dimension_items_minimum` | `scoring_unit_invalid:unit_dimension_items_minimum` |

Item refusals retain the item id. Snapshot refusals name the package path or
`library.snapshot`. Other engine refusals keep the existing unit-check mapping.

After the existing required-row, form and size checks, `check_judged_wording`
compares each judged item's wording question with its judge heading title.
`engine_api.judged_item_titles` supplies the authenticated, engine-parsed title.
The comparison preserves every character. A difference refuses with
`scoring_judged_question_mismatch:<item id>`.

`aiw_ops scenarios check` and push plans and results list unit-added wording
under `wording`: `id`, `question`, `phrase`, `nested_in`, and `judge` (text-file path).
An item without its own judge text has `judge: null`.
Units without added wording keep the existing report fields.
Labels reuse unit fields. The list supports the L537 operator review.

A rubric-changing push preserves the assigned copy and its `rubric_sha256`; Task 2 uses the Task 1 copy in both assignment modes (`apps/api/tests/test_scoring_unit_copy_preservation.py::test_rubric_push_keeps_task2_on_task1_copy`, D14).

[`build_library_unit.py`](../apps/api/scripts/build_library_unit.py) copies a source bundle with a new library unit and version label, runs the existing offline bundle check before it writes the output folder, and preserves every file outside `scoring/`, including `.aiw-scenario.json`, byte for byte (D18). It re-pins the base and generation plan from the L630 engine rubric `study1-draft13-l630.json` and selects the snapshot that pins that engine (`s2`) with its item hashes, so every new library unit gets the L630 check (L630 ruling 4). The builder has no engine option; a missing snapshot for that engine refuses `build_library_engine_snapshot_missing`.
