# Document looks

Status: canonical | Last verified: 2026-11-24 (the retired alias name comes from the `AIW_LEGACY_DOCUMENT_ACCENT` setting, not the code; L624: house style on document Outputs, inside the profile layer, off for an Output that declares a colour or background; L621, L623: optional house style on source documents and source workbooks; email page and body rules in the profile layer; L605: document profile base layer; L589: email stylesheet precedence; L603: bundle layout boundary; stored-family look and legacy reverts; accents, optional font, and authored light/dark palettes)

`flow_config.look` supplies scenario colors, an optional font family and an
optional house style. It does
not change content, format validation, text projections or scoring. File profiles
remain a separate drawing contract ([workspace-formats.md](workspace-formats.md)).

## Values and validation

`DocumentLook` in `apps/api/app/schemas/document_look.py` is closed. Both `light`
and `dark` are required. Each contains exactly `doc-accent`, `doc-accent-fill`
and `doc-on-accent`. Each color is six-digit hexadecimal with a leading `#`.
Validation accepts either letter case and stores lowercase values.

`font_family` is optional and has a 200-character limit. It uses the same family
grammar as `set_font`, including quoted names, and must pass the shared CSS lexer.
URLs, declarations and CSS-wide keywords are refused. No font resource is fetched.
Other tokens retain the base theme values in `output_html_rules.json`.

Shape failures use `look_value`, followed by the theme and token when available.
Contrast failures use `look_contrast:<theme>:<text>:<background>:<ratio>`.

The validator merges each palette into its base theme. It requires 4.5:1 for
accent text on the page and surface, and on-accent text on the accent fill.
Every refused token pair must already belong to the output validator's base
`LOW_CONTRAST` set. This subset rule also covers accent text on rule tokens;
the explicit readability floor alone does not cover every accepted pair.

`TaskFamilyFlowConfig.look` validates stored look values. New family drafts,
activation, manifest checks, bundle import and bundle push share
`NewTaskFamilyFlowConfig`. Bundles return 422 `bundle_invalid` with the named
validation failure. New authoring refuses `document_accent`, including null,
with `use flow_config.look`.

## House style

`house_style` is optional (L621, L623). It is a closed object with one optional
key, `cell_highlights`: a list of 0 to 12 rules. A missing list is an empty
list. `house_style: {}` turns the house style on with no highlights. Bundles
still carry no CSS.

```yaml
house_style:
  cell_highlights:
    - {match: equals, text: PTO, fill: {light: '#f8cbad', dark: '#5e3a22'}}
    - {match: starts_with, text: NEW HIRE START, accent_text: true}
```

A rule is a closed object. `match` is `equals` or `starts_with`. `text` has 1
to 80 characters, has no whitespace at either end and has no control
characters. A rule has exactly one of `fill` or `accent_text: true`. `fill` is
a closed object with `light` and `dark`, each a six-digit hexadecimal color with
a leading `#`, stored lowercase. Two rules with the same `match` and `text` are
refused.

Shape failures start with `look_value:house_style` and add the key path, for
example `look_value:house_style:cell_highlights:<index>:<field>`. A fill fails
when the base theme's `--doc-fg` on it is under the output validator's minimum
contrast in its theme:
`look_contrast:<theme>:--doc-fg:cell_highlights[<index>]:<ratio>`.

The house style keeps the platform's type sizes, spacing and soft grid lines
(owner pick: style B). It draws on source documents (document profile,
source frame), on document Outputs (L624, owner pick A: same as source files)
and on source workbooks and csv files (spreadsheet profile):

- A document's section headings (`h2`, not a title) take `--doc-accent` and a
  1 px `--doc-accent` rule with 4 px padding. Header cells (`th`) take
  `--doc-accent-fill` with `--doc-on-accent` text and lose the neutral rule.
  Even body rows take `--doc-surface`.
- A sheet's header row takes `--doc-accent-fill` with bold `--doc-on-accent`
  text. Even body rows take `--doc-surface`, but only in a table with no
  highlighted cell. A sheet can hold more than one table, and the rule applies
  to each table.
- A body cell whose trimmed text matches a rule, case-sensitive, takes that
  rule's fill for the current theme, or bold `--doc-accent` text for
  `accent_text`. The first matching rule wins. Header cells, column letters
  and row numbers never match. The frozen first column takes its row's or
  cell's color and stays opaque.
- Selected text in a document's header cell or a sheet's header row swaps the
  header pair: a `--doc-on-accent` highlight with `--doc-accent-fill` text.

A document Output takes the document rules inside its `profile` cascade
layer, after the document profile, so its own rules on `main` and `set_font`
still win (L605). A document Output whose stored stylesheet or a `style`
attribute declares `color`, `background` or `background-color` draws without
the house style, because a stored colour would meet a house background (or the
reverse); `set_font` declarations do not count, and each mount checks again.
Email, deck, workbook and csv Outputs do not take the house
style; they draw as they do without one.

## Frozen session values

The instrument snapshot freezes `flow_config.look`. The snapshot brief reader
validates it and emits `policy.cowork_brief.look`. `SessionDetail` exposes this
look through its typed policy and brief schemas. Other policy and brief fields
remain extensible. A flow without look keeps its existing dump bytes and brief.

The sole named alias has its six values in `apps/api/app/content/cowork_look.py`.
The code does not hold the alias name: the server reads it from the setting
`AIW_LEGACY_DOCUMENT_ACCENT`, which deploy configuration sets to the name that
stored families and snapshots carry. Unset, every named accent is refused with
`look_value:document_accent`. Set, that one name resolves to the six values and
any other name is refused. Stored family
reads, stored-revision reverts and frozen snapshots share its six values:

| Theme | doc-accent | doc-accent-fill | doc-on-accent |
| --- | --- | --- | --- |
| light | #c50f2d | #c8102e | #ffffff |
| dark | #f4878f | #6b1d25 | #f8e7e8 |

The stored-read `TaskFamilyFlowConfig` maps `document_accent` with the alias name to `look`
before validation. Other values, including null, fail with
`look_value:document_accent`. A simultaneous look and alias also fails.
The input mapping is not changed. New launches freeze look values without the
retired name, so an older library family keeps its look on each new launch.

A revert validates its stored manifest with the stored-read model and writes
normalized look values into the rebuilt family. The revision keeps its original
bundle bytes. Omitted scoring and single-attempt settings keep the bundle's
authoring defaults; stored family rows retain their older read defaults.
New authoring still uses `NewTaskFamilyFlowConfig`, which refuses
the alias before stored-read normalization can run.

The snapshot reader does not mutate an existing snapshot or emit the retired
name. Older frozen snapshots retain their alias and resolve it at read time.
The alias is not an authoring option or a named-accent registry.

## Frontend

L605 applies the profile base layer to every `output_html_v1` output with
`data-profile="document"`, including stored outputs. Stored or Assistant rules on
`main` or elements inside it win over the profile. `set_font` inline styles also
win. Type rules on `html` or
`body` give way to the profile. The Assistant output contract tells the Assistant
to style `main` or elements inside it. New bundle authoring refuses CSS in
profiled materials.

Email outputs keep the platform-owned mail look (L589). Their profile stylesheet
comes after the stored stylesheet. Its page and body rules sit in the `profile`
cascade layer, so stored rules win over them, as for documents. Its header rules
stay outside the layer.
Its header `!important` declarations win for the properties they set, including
over inline `set_font` declarations.

The optional `font_family` belongs on source, output and document profile roots.
Deck outputs have no profile stylesheet; their template layout stays frozen.

`apps/app/lib/aiw/cowork-session.ts` checks the brief's look against the same
closed shape: only `light`, `dark`, `font_family` and `house_style`, exactly
the three tokens per theme, six-digit hexadecimal values, and the house-style
rules above. `house_style: null` is refused; the server never emits it. An
unknown shape makes the brief malformed, and the workspace
blocks; it never falls back to the base look.
`DocLookContext` carries the look from the session wrapper.
`docTokenDeclarations(theme, look)` in `doc-theme-tokens.ts` replaces the three
accent values in place, so the source frame token stylesheet, the output shadow
root and older-format profile roots share one token rule. The look that the alias
gives has the same token strings as the retired named accent. The app draws
`font_family` through `--doc-font` on the source frame, output base layer and document profile root. The output-rule mirror
(`rule-table.ts`) has no accents table.

`components/candidate/cowork/profiles/house-style.ts` holds the house-style
rules; `document.ts`, `spreadsheet.ts` and `email.ts` do not change. A
document source's frame adds `HOUSE_STYLE_DOCUMENT_CSS` after the profile
stylesheet. `mountOutput` adds the same value inside a document Output's
`@layer profile`, after the document profile, so the Work view, the conflict
view and a History revision draw it. `ArtifactPreview` gives the spreadsheet
house style only to a source file (status `source` or `read_only`). That workbook or csv root carries
`data-house-style`, its fills for the current theme as `--hs-fill-<index>`
tokens, and the `HOUSE_STYLE_SPREADSHEET_CSS` rules. A highlighted body cell
carries `data-hl`: `accent`, or the index of its fill rule. The highlight adds
no text node and no element, so text projections, selection quotes and the
accessibility tree do not change. Every color is a token, so a theme change
needs no reload. On a document Output only the profile-layer stylesheet
changes; the DOM does not. A session without `house_style` draws the same
srcdoc, Output shadow root and workbook DOM as before.

Backend and frontend changes ship together. A frontend from before this change
cannot read `brief.look`.
