# Library unit admission and push review

Status: canonical | Last verified: 2026-12-31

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

## Build a scenario offline

`aiw_ops scenarios build SOURCE OUT` reads an authored library folder and
checks a temporary copy with `scenarios check`. It needs no credentials or
server. Structural and scoring errors stop the build. The command renames
the checked copy to OUT only after success. OUT must be new and outside
SOURCE. Build leaves SOURCE alone. Import and push remain separate actions.
A SIGTERM during the build can leave a temporary `.aiw-build-*` directory beside OUT.
Build copies unrecognized top-level entries and reports each one as a warning.

SOURCE uses the pull layout. An up-to-date pull keeps its bytes, including
`.aiw-scenario.json`. A pulled draft stays a draft. For new content, use
`manifest.yaml`, `materials/attempt_1/` (and `attempt_2/` for two tasks),
`scoring/unit.yaml` and the scoring files it names. The manifest names the
materials directory and publish file. Keep the authored attempts, hints,
artifact references, labels, roles, unit version and library selection.
Build fills a missing five-dimension `authored_content.rubric` and a missing
`publish.yaml` on a new scenario. The policy takes its duration from
`constraints.timebox_minutes`. The builder stores fixed rubric text for
scenarios whose scores come from the scoring unit. The generated governance
text matches the library scenarios. Build calls `scenarios pin` for
local overlay, approved and effective facts hashes and the manifest binding.
The author can omit these generated values.

Each material has a sibling `FILE.metadata.yaml` with `id`, `path`,
`artifact_type`, `candidate_visible` and `deliverable`. Use null for a
non-deliverable. A draft needs its deliverable key, `deliverable_label` and
`ai_draft: true`. Mark the primary source with `primary_source: true` and
`primary_source_label`. Filenames stay fixed through conversion.

* A visible `.md` document uses `artifact_type: md`. Use Markdown tables
  with a header, separator and equal-width rows. Optional `meta` adds a
  line below the first level-one heading. Build warns about a possible
  missing separator, an empty source or a leading byte-order mark.
  A wrong cell count in a parsed table stops conversion.
  In a pull, build keeps plain Markdown with no `presentation_type` or
  `meta` and warns for each visible Markdown file it leaves unconverted,
  except consent and the AI-use policy. This includes Markdown with
  `content_mode` `full` or `summary`.
  Set `presentation_type: document` to request conversion on a pull.
* A `.csv` sheet uses `artifact_type: csv` and a CSV display path. Put
  column names in the first row. Build keeps the CSV bytes. One warning per
  file gives the count of uneven rows, the header width and the starting
  lines and widths of the first three uneven rows.
* For `artifact_type: xlsx` with a `.csv` display path, build converts one sheet to CSV and moves title rows below the data, padding them with empty cells. Uneven data rows stop conversion. Build skips an empty line, and above the header a line of spaces. A line of tabs is a row of empty cells. In a pull, build keeps this sheet as authored and warns for each file.
* For `artifact_type: xlsx` with a `.xlsx` display path, source and draft workbooks keep their bytes. Start each sheet with `## Sheet: NAME`, use tabs between cells in the header and rows, and leave one blank line between sheets. Build warns if the first line lacks the sheet heading.
* A `.email.json` file uses `artifact_type: json` and
  `presentation_type: email`. The object needs single-line strings `from`,
  `to`, `subject` and a Markdown `body` (optional in a draft). Optional
  headers are `cc`, `bcc` and `date` (source only). Optional `signature`
  lists lines with an empty line between paragraphs. Optional `attachments`
  lists filenames. Table checks use body line numbers and skip mail headers.
  Build warns if a code fence in the body has no closing line.
* The system sets the date of an email draft. In a Markdown email draft, build
  stops on a `Date:` line in the mail fields. A `Date:` line stays in the body
  if a blank line separates it from the mail fields above it and no other mail
  field follows it, with or without a blank line between them.
* Omit `content_mode` for plain inputs. The converter writes
  `source_html_v1` or `output_html_v1` under the same name. A finished HTML
  body keeps its original stamp unless a recorded edit changes the body.
  Scripted sources need their browser check stamp. Reviewer files and the
  AI-use policy stay intact.

Two optional files belong only to SOURCE. `look.yaml` holds the
`flow_config.look` mapping directly and replaces the inline value. It needs
the light and dark palettes and can include `font_family` and `house_style`.

`edits.json` holds an ordered array of objects. Each has `files` (distinct
exact paths relative to SOURCE), `old` (nonempty text), `new` (replacement
text), `reason`, `cause` (`tool` or `decision`) and `decided_by`. Each edit
replaces every literal match before conversion. A missing match in any
listed file stops the build. Edits may change an authored `publish.yaml`.
Consent and AI-use policy text are immutable.

The report warns when a labelled line changes in only one of two corresponding
material files under `attempt_1` and `attempt_2`. It pairs files by relative
path or material ID. It excludes metadata, the manifest, scoring facts,
other files outside the two tasks and materials with no counterpart.
The one-task warning does not compare tables with more than two columns, sheets or unlabelled prose.
The report includes the digest, files per edit, all changed output files,
counts by cause and house-rule warnings.
The count of edits that are not decisions equals the tool count.
`--format json` writes the report to stdout.

## Package rubric upgrades

The `aiw_scoring.library` commands `check`, `catalogue` and `export` default to snapshot `s3`.
Use `catalogue --snapshot s4 --check` to verify the Draft 16 catalogue in
`packages/aiw-scoring/docs/library/s4/`. Use `--snapshot s2` to replay the previous catalogue. The check and export also accept
`--snapshot s1`. Frozen units keep their snapshot pins.

`build_library_unit.py` reads registered package rubrics from the installed engine.
It writes the upgraded rubric to `scenario/library-rubric.json` in the output unit,
defaults to `--snapshot s3` and updates the binding and manifest pins.
Use `--snapshot s4` for Draft 16, including upgrades from `s3`. Add `--omit-dil-4`
to leave out the removal step in a unit that includes Diligence. The builder
keeps both leak gates and restores them if the source omitted all three items.
The builder refuses
the same snapshot and a move from `s4` to `s3`. Admission requires a library choice
for Draft 16 (`scoring_draft16_library_required`). The source bundle
and package files stay unchanged. A scenario-local rubric keeps its path in the copy.

## Dimension set (L760)

`scoring/unit.yaml` may name `dimensions: [<name>, ...]`, one or more of `description`, `delegation`, `discernment` and `diligence`, each once. A unit without the key scores all four, and the key is left out of its frozen form, so its `unit_sha256` does not change. The list is kept as written, so naming all four dimensions or reordering the list changes the `unit_sha256` and makes a new unit version. The `ScoringUnit` schema refuses an empty list, an unknown name and a repeat (422 `validation_error`). [The unit check](../apps/api/app/services/scoring_unit_dimensions.py) refuses a unit that names fewer than four dimensions and has a Task 2 (`scoring_dimensions_task2`), because such a unit has no overall score and so no Task 2 rise to report. It also refuses a named dimension with no scored step in the compiled rubric (`scoring_dimension_unscored:<dimension>`).

The engine's `compile_unit` takes the unit's declared set. The library rules that require items or gates hold only for the declared dimensions: the four-item minimum (`unit_dimension_items_minimum`), the level floor `des_1` (`unit_exclude_items_floor`), the required gates (`unit_gate_required:<gate>`) and the six fixed Discernment items (`unit_discernment_set_locked`). A unit with all four dimensions, or with no key, keeps every rule. A unit that names fewer dimensions carries no scored item or gate of another dimension by any path. The engine refuses such an item or gate in the library choice, in a unit without a library choice and in a judged item row, with `unit_item_dimension_undeclared:<item>`. The code names the first such item: in snapshot order for the library choice, else in the compiled rubric's item order and then its gate order. The push and check return `scoring_item_dimension_undeclared:<item>`. A unit without a library choice can remove only `block_level_5` gates, so a unit that names fewer dimensions is in practice a library unit. No item or gate of one dimension feeds the level of another: each dimension's level reads only its own item statuses, gates and floor. `build_library_unit.py` compiles an unselected source with all four dimensions and keeps only the items and gates of the declared dimensions in the output. An upgrade from `s3` uses the source unit’s declared dimensions throughout selection.
