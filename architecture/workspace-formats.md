# Workspace formats

Status: canonical | Last verified: 2026-11-17 (document_v1 writes retired; stored readers unchanged)

One format registry decides, for each workspace artifact, how it is detected,
validated, projected to text, rendered and edited. It replaces most if/elif
chains on `metadata.content_mode`, `schema_version`, content type, extension
and `artifact_type`; § Resolution and § Frontend registry list the branches
that remain.

## Formats

| Format ID | Files | Status | Candidate edits | Assistant writes |
| --- | --- | --- | --- | --- |
| `text` | md, txt, other text | current | text, except a known extension other than md, markdown or txt (for example tsv, yaml or pdf) | yes |
| `csv` | csv | current | text | yes |
| `json` | json | current | text | yes |
| `workbook` | xlsx, xls | current | none (text for a string body without a known extension) | string bodies only |
| `html_text` | html without a content mode | current | text | yes |
| `binary` | base64 envelope from shell outputs | current | none | shell only |
| `document_v1` | stored semantic documents | retired | none | no |
| `deck_html_v1` | decks | frozen | deck ops | yes |
| `output_html_v1` | documents, emails, decks | new ([output-html-v1.md](output-html-v1.md)) | output ops | yes |
| `source_html_v1` | source material | new ([source-html-v1.md](source-html-v1.md)) | none | no |

`binary` is a storage encoding. The frontend shows it through the text views,
chosen by extension; there is no download viewer. A shell output keeps it
whatever its extension, except a shell file promoted to a new `.html` path in a
session with an output slot, which stores its decoded `output_html_v1` text
(H30). A later converter may turn binary into a data format.

Data files (csv, workbook, json) stay data formats. Stored `document_v1`
revisions keep their validator and read projections. They are not migrated.
Every write to a resolved `document_v1` artifact returns HTTP 409 with
`format_retired`. This includes saves, restores, Assistant changes, shell
writes and promotions. The owner must use `convert_material` for new
materials and start a new session. New bundles, curation and activation refuse
`document_v1` materials. The generator converts its output to HTML regardless
of `flow_config.material_formats`.

The frozen `deck_html_v1` format keeps its validator, projections and editor.
New families use `source_html_v1` for sources and `output_html_v1` for drafts
([instruments-and-evidence.md](instruments-and-evidence.md) § Material formats).

## Resolution

`resolve_format(artifact, revision) -> FormatSpec` is the registry's
detection function. The callers that still branch on format themselves are
listed after the steps.

1. `metadata.content_mode` carries one of two namespaces. Format markers
   (`document_v1`, `deck_html_v1`, `output_html_v1`, `source_html_v1`)
   select their format. They match exactly: a marker in another letter case
   or with whitespace around it returns `format_unknown`.
   Scoring access markers (`full`, `summary`) belong to `scoring_input.py`
   and are ignored here, in any letter case and with ASCII whitespace around
   them. Any other value returns `format_unknown`; there is no fallback.
   Write paths, the Assistant tools and the HTTP API turn it into the
   sanitized error code `format_unknown` (HTTP 409), never a server error.
   A revision without content keeps its stored `format`; without one, a
   format marker decides, else the result is `purged_unknown`.
2. Otherwise the content shape decides: a base64 envelope is `binary`; an
   object with `schema_version: "document_v1"` is `document_v1`.
3. Otherwise `artifact_type`, then the path extension, select a data or text
   format: `csv`, `json`, `xlsx` and `xls` (workbook), `html` and `htm`
   (`html_text`), else `text`.

Seeding (`workspace_content_for_material`), semantic normalization
(`_normalized_workspace_content`), the Save event `format` label and its
extension guard (`_candidate_workspace_artifact_format`), and the document
anchor of context items still detect formats themselves. Moving them to the
resolver changes characterization goldens, so each move waits for an owner
review of its diff. Seeding passes `output_html_v1` and `source_html_v1`
material bodies through unchanged, as it does decks; the write path
validates them.

These callers also read `content_mode` or the body shape directly:

- The source excerpt of the non-workspace Assistant context (`assistant_context.py`) and `reads_as_projection` (`candidate_workspace_read_tool.py`) select `source_html_v1`.
- Change compilation exempts `output_html_v1` from the text-file character cap (`_content_cap`) and refuses `document_v1` changes ([candidate-runtime.md](candidate-runtime.md) § Conversation and permissioned writes).
- Staged-output promotion stores a shell file as output HTML (H30, `workspace_staging.py`).
- Reviewer display reads `document_v1` bodies of older stored submissions (`submission_display.py`).

The duplicated extension lists (`file_extensions.py`, `KNOWN_FILE_EXTENSIONS`
in `workspace-artifact-renderer.ts`) keep all 23 entries; each side pins its
own copy with a test. They serve the Save label and shape guard, feedback
titles and the frontend text views.

## FormatSpec

Each format implements one module under `apps/api/app/content/formats/`;
`registry.py` registers them. Formats without format-specific text share the
projections in `plain.py`, which keep today's document body-shape checks.

- `validate(content, metadata)` and `canonicalize(content, metadata)`.
  Whole-body writes call these through `canonical_write`. It refuses
  `document_v1` before validation. The document validator remains available
  for stored reads. `binary` refuses an invalid base64 envelope with
  `binary_envelope_invalid`. Candidate deck and output transactions validate
  in their own appliers.
- `save_shapes`: the candidate save bodies a format accepts (`content`,
  `deck_transaction_v1`, `output_transaction_v1`) or none. `document_v1`
  accepts none. Sources accept none and return `artifact_read_only`.
  Other formats keep their repository Save guards.
- Named projections, one per function that exists today. Projections that
  produce different bytes today stay separate; merging two is a byte change
  (§ Approved byte changes).
- `profile(content, metadata)`: the drawing contract, independent of storage
  format and text projections. HTML profiles come from the parsed `html` element.
  Output HTML accepts `document`, `email` and `deck`; source HTML accepts `document`,
  `email` or no marker. New scriptless source bundles require a profile; stored
  unprofiled sources remain readable. An unknown marker returns `profile_unknown`.
  `document_v1` maps document to `document` and email to `email`. The document validator keeps its stored presentation checks.
  Frozen decks return `deck`; workbook and csv return
  `spreadsheet`. Other formats return null. After content purge, content-dependent
  profiles return null; the fixed deck and spreadsheet profiles remain available.

| Projection | Callers today |
| --- | --- |
| `read_text` | Assistant `read` (`ai_assistant_tools.py`); source excerpts in the non-workspace Assistant context (`assistant_context.py`) |
| `grep_text` | Assistant `grep`, shell snapshots |
| `submission_markdown` | `render_cowork_submission`, stored `final_response` |
| `scoring_text` | Scoring input saved-revision evidence (`scoring_input.py`) |
| `material_scoring_text` | Candidate-visible pack materials in research segment prompts: `candidate_source_contents` (`scoring_input.py`, read by `session_segments.py`) |
| `feedback_evidence_text` | `evidence_text` in `session_evidence.py` (feedback chat edit text) |
| `document_text` | `session_evidence.py` (`steps_v1` scoring evidence, feedback chat) |
| `segment_text` | `session_segments.py` |
| `preview_text` | Change-set compile previews |
| `employer_view` | Employer `content_markdown`, `content_json`, `content_html`, unrenderable flag |

Reviewer display and highlight mapping are not a format projection. They
read the stored `final_response` of the whole submission and keep their
offsets into its exact bytes (`submission_display.py`). The registry only
supplies `submission_markdown` when a submission is assembled.

No approved change covers pack materials, so `material_scoring_text` keeps
their raw bytes, deck HTML included, while `scoring_text` reads a saved deck
as Markdown. For `output_html_v1`, every text projection except `read_text`
(canonical HTML) is `render_output_markdown`, so scoring and submission read
the same text. For `source_html_v1`, every projection uses the unescaped
`render_source_text` except `submission_markdown` and `employer_view`, which
render Markdown and use `render_source_markdown`
([source-html-v1.md](source-html-v1.md)). Scoring maps both HTML markers to
`full` access.

The registry does not own access policy. Scoring `content_mode` (full or
summary access) stays in `scoring_input.py`, and Save transaction guards stay
in the repository layer.

## Approved byte changes

The registry reproduces today's bytes for every projection of every format,
except the approved changes below. The remaining characterization tests
(`apps/api/tests/test_format_characterization_*.py`, goldens in
`apps/api/tests/fixtures/format_characterization/`) pin persisted, submission,
scoring, evidence and display-offset projections. Direct assistant-tool,
truncation, access-policy and workspace prompt tests cover read and manifest
semantics; historical read-layout and manifest byte snapshots are no longer
part of the gate. This narrower test scope approves no byte changes. Each
approved change below moved goldens and, where scored text moved, a scorer
version (legacy `0.36.0`, Moves `1.11.0`). Nothing else may change bytes:

- Scoring saved-revision evidence of decks and `document_v1` bodies is the
  submission Markdown. A stored deck that fails validation gives its
  recovered text, as the employer view does; other bodies stay raw.
- Moves evidence (`feedback_evidence_text`, `document_text`) keeps numbers,
  booleans and keys of JSON and workbook bodies, one line per scalar leaf
  (`key.path: value` with `[]` for array membership, `- value` for scalar
  array elements, a blank line before each object or array element, line
  separators escaped); JSON saved as text reads like the typed value. Bodies
  that declare `schema_version: "document_v1"`, in any format, keep email
  fields and block text without marks. The document validator keeps its `table_cell` block check. A body the resolver recognized as `document_v1` by its content mode
  alone reads as block text. Other JSON with a `blocks` key reads as JSON.
  Session segments, compile previews and binary Moves text keep the earlier
  text through their projection choice. Frozen price-catalog quotes use the
  earlier text through `evidence_text_mode(frozen=True)`.
- A purged body submits an empty section (`plain.retained`), as the employer
  report shows a purged body; a purged deck, output or source no longer
  raises.
- Binary bodies project as `[binary file: N bytes]` in submission, grep
  (and so shell snapshots) and the employer report, whose `content_json` is
  empty. Read and scoring text keep the envelope JSON.
- A deck without its content mode still projects as raw HTML.

## API

Artifact and revision payloads carry four required fields resolved by the
server:

- `format`: an enum of the format IDs plus `purged_unknown` (below).
- `profile`: `document`, `email`, `spreadsheet`, `deck`, or null. The server
  resolves it once per revision payload and copies it to the containing artifact.
- `format_editable`: the repository Save guards accept a save body for this
  revision (`candidate_save_shapes`: an `output_html_v1` marker, a deck
  marker, or a string body whose path extension Save
  edits as text; `source_html_v1` and `document_v1` accept none).
- `read_only`: the candidate cannot save now. It is false only when the
  revision is the latest one with its body retained, `format_editable` is
  true, the artifact status is active or candidate-owned, and the session
  allows a Save: a mutable status and the direct-edit capability. The API
  reads the same predicates as Save, so the two agree. An expired time box
  or a closed run is left out to keep the poll query budget; until its sweep
  freezes the session, Save refuses while `read_only` is false. The Save
  guards stay authoritative. A stale-revision 409 carries the four
  fields in `current_revision`.

These fields are part of OpenAPI: regenerate the API types and run
`check:api-types` after a change.

## Revision format column

Each revision has a durable `format` column, written on every write, so a
purge that removes the body keeps the format. A migration backfills the
column from content; a row already purged whose format cannot be derived
gets `purged_unknown`. That value has a frontend entry with a purged
viewer only, `format_editable: false` and `read_only: true`; the resolver
never returns it for a row with content.

This is a production database migration, so it follows the migration gates:
migration `20261102_0001_revision_format` (follows
`20261102_0001_scenario_revs`) and three one-shots in `deploy/aws/one-shots`,
one transaction each:

- `revision-format.sql` adds the nullable column and a `NOT VALID` CHECK
  (metadata only).
- `revision-format-backfill.sql` fills at most 5,000 rows per run, tenant by
  tenant under row locks. It runs again after the roll for rows an older
  image wrote.
- `revision-format-validate.sql` refuses while rows remain, then validates
  the CHECK.

The migration and the one-shots share one SQL text; a test pins the parity.
The SQL escapes `\u0000` JSON escapes before it reads a body, because the
PostgreSQL JSON readers refuse them. The database CHECK, the backfill and the
model CHECK list the same formats. Every format marker, `output_html_v1` and
`source_html_v1` included, derives its format, retained or purged. A body with an unknown content mode
keeps a NULL format. On an isolated data plane, which has no `organizations`
rows, `tenant_migration` binds the plane's tenant (`migration_tenant_id`), and
the backfill reaches it. Raw research exports carry the column ([retention and
exports](retention-and-exports.md)). The rollout order and the rollback rule
are in [deploy/aws/one-shots/revision-format.md](../deploy/aws/one-shots/revision-format.md).

## Frontend registry

`apps/app/components/candidate/cowork/formats/` maps each format ID to two
halves:

- `format-spec.ts` (data): `draft`, the draft adapter kind (`text`,
  `document`, `deck`, `output`, or none), and `anchor`, how Add to chat
  anchors a selection: `text_node` (a document block or `data-id` element and
  UTF-16 offsets), `plain` (offsets into a string body), `quote` (the selected
  text and its SHA-256, `source_html_v1`), or none (`purged_unknown`).
- `registry.tsx` (React): `Work`, the Work or Preview tab with the editor where
  there is one; `History`, the revision renderer; and an optional `lineText`
  for the History line delta.

The deck and output editors own their drafts. The text and document drafts
stay in `use-file-draft.ts`, which still branches on the draft kind and the
renderer, and they save through `file-draft-saves.ts`. `draft-adapter.ts`
gives the file pane one view of dirty state, the base revision, the conflict
view and Save for every kind.

The frontend picks the entry from `format`. `read_only` decides only whether
Save is offered. `profile` decides the drawing inside an entry: the deck pane
size (`isDeckArtifact`) and a source frame's profile stylesheet and email decorator.
`components/candidate/cowork/profiles/` holds one platform stylesheet per
profile. The source frame, the output shadow root
and older-format roots share the document or email profile stylesheet. The
platform still owns every layout. The document profile's table cells keep each
word whole (L626, `overflow-wrap: break-word`), so a table wider than the pane
scrolls its file sideways. The profile draws a thin scroll bar on the source
frame's document and an output's host (L628, `::-webkit-scrollbar`) only while
that box carries `data-wide`: the frame's bridge script and `OutputPage` set it
while the page runs more than 1 px past the box's client width, measured with
the attribute off, so the bars it draws never change the result and a page that
fits keeps the browser's own bars. WebKit keeps a box's native bars when the
bar rule starts to match later, so when either measurer turns `data-wide` on, it
hides the box's overflow for one layout and then puts back the box's inline
style as it was (`cssText`), before it restores the scroll position. A measure
that stays wide does not redraw.
The L628 gate is the journey `apps/app/tests/document-scroll-bar.e2e.ts` on the
webkit target, which draws the styled bars headless: from `apps/app`, with the
`make e2e` environment, `E2E_CROSS_BROWSER=1 npx e2e run --workers 1 --target
webkit tests/document-scroll-bar.e2e.ts`. `make e2e` runs this gate in its
WebKit step (L635). Headless Chromium hides every scroll bar, so the Chromium
run checks only the attribute and the 1 px tolerance. The source
frame's scroll-position check fails without the restore only on headed Chromium
(`--target web --headed`).
The bars take room from the page, so when
`OutputPage` turns `data-wide` on, it scrolls the caret being edited back into
view (`revealCaret` in `output-editing.ts`). A paste in the Output editor writes
its text itself, and the browser scrolls nothing for a caret that a script
places, so the paste scrolls its caret into view the same way, and so does Tab
when it moves the caret to a table cell's end. A caret with no box of its own
(after a `<br>` or at a cell's end) is placed at the right end of the node's
last line box, never at the whole line, which can be wider than the box. A deck's page
never scrolls. History's Before and After panes
add one rule to the profile layer that keeps
`overflow-wrap: anywhere` in their cells (`revision-history.tsx`). A scenario look's optional house style keeps
the profile's type sizes, spacing and grid lines, and `profiles/house-style.ts`
adds its accent rules to document sources, to document Outputs inside the
profile layer unless the Output declares a colour or background, and to
workbook and csv sources
([document-looks.md](document-looks.md) § House style). The
output view's deck and email branches read the profile of the tree the browser
validator mirror accepted, which equals the server's. `document_v1` views still
branch on `presentation_type` inside the frozen format. The frontend does not detect `deck_html_v1`,
`output_html_v1`, `source_html_v1`, `document_v1` or `purged_unknown` itself.
For the text and data formats (`text`, `csv`, `json`, `workbook`,
`html_text`, `binary`), the renderer keeps the L148 extension rule to choose
the Markdown, CSV, workbook, sandboxed HTML or raw text view
(`workspace-artifact-renderer.ts`). A `document_v1` body that fails its
`schema_version` shows an error. A body with only the content-mode marker and
no `schema_version`, which the backend accepts, keeps that rule and shows as
text. `workbook` uses the text draft adapter: a string body without a known
extension edits as text, and `read_only` keeps other workbook files from
saving. The workspace file list still reads `content_mode` to mark decks
(`apps/app/lib/aiw/cowork-workspace.ts`).

An output document mounts once; slide thumbnails draw clones of its sections.
No second surface exists. A future one, such as a presentation view, must read
the same draft through the adapter and not move the mounted DOM.
