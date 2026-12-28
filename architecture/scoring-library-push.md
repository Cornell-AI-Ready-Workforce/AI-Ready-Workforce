# Library unit admission and push review

Status: canonical | Last verified: 2026-12-28

Code: `apps/api/app/services/scoring_unit_library.py`, `apps/api/scripts/build_library_unit.py`. Tests: `apps/api/tests/test_scoring_unit_library.py`, `apps/api/tests/test_scoring_unit_judged.py`, `apps/api/tests/test_scoring_unit_copy_preservation.py`, `apps/api/tests/test_scoring_unit_dimensions.py`, `packages/aiw-scoring/tests/test_unit_dimension_rules.py`.

## Local scenario folders

`scenarios pull` and `import` set the initial `local_digest` in
`.aiw-scenario.json` to the server revision digest. Pull checks the staged
bundle against the server digest before it replaces the folder. Push checks
the expected version and sends the original material bytes when the bundle
matches the server digest. An unchanged push leaves the record alone. A new
revision advances `local_digest` only if the server digest matches the
submission and pull would reproduce every bundle file byte for byte.

Pull refuses to replace a tracked folder unless its bundle matches both
digests and its files match the rendered bytes, including YAML formatting.
If the record lacks `local_digest` or the folder has local edits, pull into a
new folder and copy your edits there.
Bundle files and directories must stay inside the folder and cannot be symbolic links.

`scenarios pin` updates local overlay hashes and verifies installed overlays
against their package pins. A reserved Recovery Day label requires the same
compiled pins as the corresponding server unit. The command checks the proposed
YAML before writing and restores replaced files if a later replacement fails.

## Package rubric upgrades

The `aiw_scoring.library` commands `check`, `catalogue` and `export` default to snapshot `s3`.
Use `--snapshot s2` to replay the previous catalogue. The check and export also accept
`--snapshot s1`. Frozen units keep their snapshot pins.

`build_library_unit.py` reads registered package rubrics from the installed engine.
It writes the upgraded rubric to `scenario/library-rubric.json` in the output unit,
selects snapshot `s3` and updates the binding and manifest pins. The source bundle
and package files stay unchanged. A scenario-local rubric keeps its path in the copy.

## Dimension set (L760)

`scoring/unit.yaml` may name `dimensions: [<name>, ...]`, one or more of `description`, `delegation`, `discernment` and `diligence`, each once. A unit without the key scores all four, and the key is left out of its frozen form, so its `unit_sha256` does not change. The list is kept as written, so naming all four dimensions or reordering the list changes the `unit_sha256` and makes a new unit version. The `ScoringUnit` schema refuses an empty list, an unknown name and a repeat (422 `validation_error`). [The unit check](../apps/api/app/services/scoring_unit_dimensions.py) refuses a unit that names fewer than four dimensions and has a Task 2 (`scoring_dimensions_task2`), because such a unit has no overall score and so no Task 2 rise to report. It also refuses a named dimension with no scored step in the compiled rubric (`scoring_dimension_unscored:<dimension>`).

The engine's `compile_unit` takes the unit's declared set. The library rules that require items or gates hold only for the declared dimensions: the four-item minimum (`unit_dimension_items_minimum`), the level floor `des_1` (`unit_exclude_items_floor`), the required gates (`unit_gate_required:<gate>`) and the six fixed Discernment items (`unit_discernment_set_locked`). A unit with all four dimensions, or with no key, keeps every rule. A unit that names fewer dimensions carries no scored item or gate of another dimension by any path. The engine refuses such an item or gate in the library choice, in a unit without a library choice and in a judged item row, with `unit_item_dimension_undeclared:<item>`. The code names the first such item: in snapshot order for the library choice, else in the compiled rubric's item order and then its gate order. The push and check return `scoring_item_dimension_undeclared:<item>`. A unit without a library choice can remove only `block_level_5` gates, so a unit that names fewer dimensions is in practice a library unit. No item or gate of one dimension feeds the level of another: each dimension's level reads only its own item statuses, gates and floor. `build_library_unit.py` compiles its source as a four-dimension unit, keeps the key and carries only the library items and gates of the declared dimensions, so a source bundle that names fewer dimensions passes the check only after the build.
