# Workspace formats

Status: canonical | Last verified: 2026-12-19

## Formats

Offline checks, imports, pushes, curation, activation and draft publication reject new
`deck_html_v1` and `document_v1` materials. A non-HTML material with
`presentation_type` would seed a semantic document and is also rejected.
New decks use the `deck` profile of `output_html_v1`. Stored `deck_html_v1`
revisions retain their validator, projections, editor and revert path.
Stored semantic documents remain read-only. A scenario pull preserves the
original material bytes for digest checks and conversion. Convert retired
formats before pushing a new revision.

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

A change to any golden under `apps/api/tests/fixtures/format_characterization/` is a byte change and needs the owner's review of the diff. Regenerating with `AIW_REGENERATE_GOLDENS=1` approves nothing.

Tests: `apps/api/tests/test_format_characterization_*.py`, goldens in `apps/api/tests/fixtures/format_characterization/`.

## API

Code: `apps/api/app/schemas/workspace.py`, `apps/api/app/api/workspace_payloads.py`.

## Frontend registry

An output document mounts once; slide thumbnails draw clones of its sections.
No second surface exists. A future one, such as a presentation view, must read
the same draft through the adapter and not move the mounted DOM.
