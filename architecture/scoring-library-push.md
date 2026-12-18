# Library unit admission and push review

Status: canonical | Last verified: 2026-12-17

Code: `apps/api/app/services/scoring_unit_library.py`, `apps/api/scripts/build_library_unit.py`. Tests: `apps/api/tests/test_scoring_unit_library.py`, `apps/api/tests/test_scoring_unit_judged.py`, `apps/api/tests/test_scoring_unit_copy_preservation.py`, `apps/api/tests/test_scoring_unit_dimensions.py`, `packages/aiw-scoring/tests/test_unit_dimension_rules.py`.

## Dimension set (L760)

`scoring/unit.yaml` may name `dimensions: [<name>, ...]`, one or more of `description`, `delegation`, `discernment` and `diligence`, each once. A unit without the key scores all four, and the key is left out of its frozen form, so its `unit_sha256` does not change. The `ScoringUnit` schema refuses an empty list, an unknown name and a repeat (422 `validation_error`). [The unit check](../apps/api/app/services/scoring_unit_dimensions.py) refuses a unit that names fewer than four dimensions and has a Task 2 (`scoring_dimensions_task2`), because such a unit has no overall score and so no Task 2 rise to report. It also refuses a named dimension with no scored step in the compiled rubric (`scoring_dimension_unscored:<dimension>`).

The engine's `compile_unit` takes the unit's declared set. The library rules that require items or gates hold only for the declared dimensions: the four-item minimum (`unit_dimension_items_minimum`), the level floor `des_1` (`unit_exclude_items_floor`), the required gates (`unit_gate_required:<gate>`) and the six fixed Discernment items (`unit_discernment_set_locked`). A unit with all four dimensions, or with no key, keeps every rule. A unit that names fewer dimensions carries only the library items and gates of those dimensions: the engine refuses any other with `unit_item_dimension_undeclared:<item>`, which names the first such item in snapshot order, and the push and check return `scoring_item_dimension_undeclared:<item>`. No item or gate of one dimension feeds the level of another: each dimension's level reads only its own item statuses, gates and floor. `build_library_unit.py` keeps the key and carries only the library items and gates of the declared dimensions.
