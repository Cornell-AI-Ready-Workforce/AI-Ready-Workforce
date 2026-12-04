# Workspace formats

Status: canonical | Last verified: 2026-12-03

## Formats

The frozen `deck_html_v1` format keeps its validator, projections and editor.
New families use `source_html_v1` for sources and `output_html_v1` for drafts
([instruments-and-evidence.md](instruments-and-evidence.md) § Material formats).

## Resolution

Seeding (`workspace_content_for_material`), semantic normalization
(`_normalized_workspace_content`), the Save event `format` label and its
extension guard (`_candidate_workspace_artifact_format`), and the document
anchor of context items still detect formats themselves. Moving them to the
resolver changes characterization goldens, so each move waits for an owner
review of its diff. Seeding passes `output_html_v1` and `source_html_v1`
material bodies through unchanged, as it does decks; the write path
validates them.

## FormatSpec

The registry does not own access policy. Scoring `content_mode` (full or
summary access) stays in `scoring_input.py`, and Save transaction guards stay
in the repository layer.

## Approved byte changes

A change to any golden under `apps/api/tests/fixtures/format_characterization/` is a byte change: it needs the owner's review of the diff, and a change to scored text also needs a new `SCORER_VERSION`. Regenerating with `AIW_REGENERATE_GOLDENS=1` approves nothing.

Tests: `apps/api/tests/test_format_characterization_*.py`, goldens in `apps/api/tests/fixtures/format_characterization/`.

## API

Code: `apps/api/app/schemas/workspace.py`, `apps/api/app/api/workspace_payloads.py`.

## Frontend registry

An output document mounts once; slide thumbnails draw clones of its sections.
No second surface exists. A future one, such as a presentation view, must read
the same draft through the adapter and not move the mounted DOM.
