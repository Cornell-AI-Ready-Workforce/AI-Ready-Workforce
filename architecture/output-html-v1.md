# Output HTML v1

Status: canonical | Last verified: 2026-12-03

The invariant: **the rendered page shows the same text, in the same order, as
`render_output_markdown`**. Every rule below exists to keep it. Three trust
boundaries remain, and the validator cannot close them: a colour trick through
the cascade (H13), SVG paths drawn to look like letters or numbers (SVG), and
layout overflow where text spills under a later sibling's background (H24).

## Identity

Code: `apps/api/app/content/output_slots.py`, `apps/api/app/content/formats/output_html_v1.py`.

## Profiles

Code: `apps/api/app/core/output_html.py`, `apps/api/app/resources/output_html_rules.json`, `apps/app/components/candidate/cowork/profiles/`.

## SVG

SVG is decoration: letterheads, icons, rules, simple diagrams. It carries no
text and is hidden from assistive technology.

- Trust boundary: a path can draw shapes that look like letters or numbers.
  The validator cannot detect this. Data belongs in `figure[data-chart]`;
  the Assistant output contract says so.

## Styles (H13, H26)

The light and dark values are in
[doc-theme-tokens.ts](../apps/app/components/candidate/cowork/doc-theme-tokens.ts).
`DESIGN.md` § Files, editing, and selection holds the contrast floors.
A family supplies validated colors and an optional font in `flow_config.look`.
The snapshot freezes it; the backend emits `policy.cowork_brief.look`.
[Document looks](document-looks.md) defines validation, the frozen named alias,
and the app's token rule. Stored HTML still names tokens only (H10).
Text tokens (`--doc-fg`, `--doc-muted`, `--doc-accent`) pass WCAG AA on
`--doc-bg` and `--doc-surface`, and `--doc-on-accent` passes AA on
`--doc-accent-fill`, in both themes, with or without an accent.

## Edits

Code: `apps/api/app/schemas/workspace_output.py`, `apps/api/app/core/output_html_operations.py`, `apps/api/app/content/formats/refusals.py`.

## Validator changes

A validator change may only allow more (H9). A change that removes an allowed
construct ships with a migration of stored content and new parity-corpus
cases.
