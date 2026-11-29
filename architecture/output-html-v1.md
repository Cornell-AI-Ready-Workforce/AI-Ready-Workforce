# Output HTML v1

Status: canonical (owner lock L519: H3, H7, H9–H15, H19, H24–H30, H34) | Last verified: 2026-11-28 (selector kind: only a top-level `:is()` or `:where()` group gives a kind, a group inside a bracket gives none; no partner name in the alias sentence; L702: the contract names `edit` only for a part change; L701: server repair of a list in a list item; L697: email_headers and the action-contract email sentence removed; L690 item 1: server repair of Assistant writes; L690: output contract by profile, inline and data-id contract line, one further violation per rule before repeats; email page and body rules in the profile layer; L605: document profile base layer; L589: email stylesheet precedence; L603: document meta marker, stylesheet-free templates, bundle CSS refusal; frozen deck layout)

`output_html_v1` is the one contract for output files: documents, emails and
decks. The candidate types on the rendered page. The AI Assistant edits the
same HTML. The server validator is authoritative; the browser sanitizer mirrors
its refusals, canonical serialization and text projection, and a shared parity
corpus pins both. The mirror (`apps/app/lib/aiw/output-html/`) shares the
character, source and libxml2 writer layers in `apps/app/lib/aiw/html-contract/`
with the deck mirror (`deck-sanitize.ts`). When the browser parser cannot build
libxml2's tree for a source, for example an unclosed link that the browser
opens again in the next element, the mirror refuses with `source_repaired`. The
server never returns that rule.

The invariant: **the rendered page shows the same text, in the same order, as
`render_output_markdown`**. Every rule below exists to keep it. Three trust
boundaries remain, and the validator cannot close them: a colour trick through
the cascade (H13), SVG paths drawn to look like letters or numbers (SVG), and
layout overflow where text spills under a later sibling's background (H24).

`deck_html_v1` ([deck-html-v1.md](deck-html-v1.md)) and `document_v1` stay
frozen for stored and in-flight sessions (H5, H9). The edit bench passed (H33),
and new families store their editable drafts as `output_html_v1` unless they
opt out (H34, [instruments-and-evidence.md](instruments-and-evidence.md)
§ Material formats).

## Identity

- Artifact type `html`, metadata `content_mode: "output_html_v1"`.
- The root is `html[data-doc-version="1"][data-profile]`, with profile
  `document`, `email` or `deck`. The profile is content, so the content hash
  covers it. Metadata does not repeat it.
- Canonical UTF-8 serialization contains at most 1,048,576 bytes (H14). The
  limit is a guard against runaway content, not a working limit; paged `read`
  and element patches keep large files usable.
- The head contains `meta[charset="utf-8"]`, one `title`, and at most one
  `style`. The `title` is the display title.
- An output slot is a deliverable whose candidate-visible material has
  `content_mode: output_html_v1`; its profile is that material's
  `data-profile`, and its path is the material's `path`. Pack validation
  refuses a slot whose materials disagree on the profile
  (`output_deliverable_profile_conflict:<slot>:<attempt>`) and a material
  without a valid profile
  (`output_deliverable_profile_invalid:<material>:<attempt>`).
- In a session with an output slot, an Assistant `write` that creates a new
  file with the lowercase `.html` suffix creates an `output_html_v1` file of
  artifact type `html` (another type returns `output_artifact_type`). Empty
  content gets the template of the slot whose path matches exactly, else the
  `document` template; supplied content must pass this validator after the
  write repair (§ Assistant). An
  existing file keeps its mode. In a session without an output slot, a new
  `.html` file is a deck when the session has a `deck_html_v1` deliverable,
  else an `html_text` file of artifact type `text`. A shell file promoted to a new `.html` path in a session with
  an output slot is an output file too (H30): its decoded UTF-8 text must
  pass this validator at compilation and again in storage, and an invalid
  one is refused with `output_contract_violation`. Templates live in
  `app/resources/output_templates/`; the frontend tests read that directory, so
  there is no second copy. The Assistant `write` tool keeps one definition
  (L201).

## Profiles

Document and email templates contain no layout CSS. L605 applies the profile base
layer to every `output_html_v1` output with `data-profile="document"`, including
stored outputs. Stored or Assistant rules on `main` or elements inside it win
over the profile.
`set_font` inline styles also win. Type rules on `html` or `body` give way to
the profile. The Assistant output contract tells the Assistant to style `main`
or elements inside it.

Email outputs keep the platform-owned mail look (L589). Their profile stylesheet
comes after the stored stylesheet. Its page and body rules sit in the `profile`
cascade layer, so stored rules win over them, as for documents. Its header rules
stay outside the layer.
Its header `!important` declarations win for the properties they set, including
over inline `set_font` declarations.

Stored output validation still permits its existing CSS contract. New bundle
check/import/push refuses `style` elements and `style` or `class` attributes in
profiled materials (`profile_author_css`). Deck outputs have no profile stylesheet.
The deferred deck layout permits only the platform deck template stylesheet at
this boundary. `deck_html_v1` stays frozen.
Reverting a stored bundle preserves its original authoring contract.

The document profile accepts one optional `p[data-meta]` immediately after an
`h1`, ignoring whitespace and comments. Other tags, duplicate markers, other
profiles or other placement return `doc_meta`. The marker does not change the
paragraph's text projection or edit operations.

Converted outputs keep scoring and submission text byte-identical. Their
`read_text` returns the stored HTML, so stylesheet removal changes those bytes
and the converter HTML goldens. Nested output list items retain their existing
flat sequence without authored indentation CSS.

| Profile | `body` child | Required structure |
| --- | --- | --- |
| `document` | `main[data-doc]` | Flow content (below). |
| `email` | `main[data-doc]` | One `header[data-email]`, then one `section[data-body]` with flow content. |
| `deck` | `main[data-deck]` | Only `section[data-slide]`, numbered 1 to N in document order without gaps. |

Email fields are `p[data-field]` children of `header[data-email]`, in the
order `from`, `to`, `cc`, `bcc`, `subject`. `from`, `to` and `subject` are
required. The date is system-owned (`candidate-runtime.md`). The app draws
the mail look (L589, DESIGN.md): an initials avatar, the words to, Cc and Bcc,
and the save-time date, as generated content that is not document text. The
stored email holds only the field values (H19). The email template includes empty `cc` and `bcc` fields. An
empty or blank `cc` or `bcc` field adds no Markdown line and stays in `fields`.

Deck slides keep the `deck_html_v1` slide rules. `data-layout` is `title`,
`bullets`, `two-column`, `table`, `chart` or `image`. Each slide may have one
`aside[data-notes]` as its direct child; the renderer hides it on the slide
and shows it below the filmstrip. The stylesheet must set
`section[data-slide]{aspect-ratio:16/9}`.

The `deck` template is new (approved 2026-11-02, H19), and every slide in it
starts with an empty `aside[data-notes]`, so candidates can write notes. The `deck_html_v1` template uses a positioned
footer, positioned bullet markers and a `grid-column` heading, which H13
refuses. The new template draws decoration with borders and normal-flow
elements and must pass this validator. Its look is L511 variant Rule:

- A content slide starts with a `header` (one `p`, an uppercase accent label
  over a 2px rule) and ends with a `footer` (two `p` items above a 1px rule,
  the second right-aligned). Both stay in normal flow; the title slide has
  neither and ends with a 1px rule.
- Table cells align left. `th.num` and `td.num` align right, and a chart
  table aligns its value columns right.
- The `compact` class on a slide fits a table of six to ten rows.

## Elements

| Kind | Elements |
| --- | --- |
| Text elements | `h1`–`h4`, `p`, `li`, `td`, `th`, `figcaption`, `blockquote`, `aside[data-notes]` (deck only) |
| Inline marks | `strong`, `em`, `br`, `a[href]`, `span` |
| Structural | `div`, `section`, `header`, `footer`, `ul`, `ol`, `table`, `thead`, `tbody`, `tr`, `figure`, `hr` |
| Figures | `figure[data-chart]`, `svg` |

- Every text element, every `tr` and every slide has a unique `data-id`
  matching `^[a-z0-9][a-z0-9-]{0,63}$`. No other HTML element has one.
- Text elements hold only text and inline marks. Structural elements and
  `main` hold no text: direct text and tails other than whitespace return
  `element_placement`. Every visible character therefore belongs to an
  identified text element.
- `span` exists for styling (`class`, `style`). It never has a `data-id`.
- Links follow the `deck_html_v1` scheme rules.

| Parent | Element children |
| --- | --- |
| `main[data-doc]`, `section[data-body]`, `section` (not a slide), `div`, `header`, `footer`, `section[data-slide]` | `h1`–`h4`, `p`, `blockquote`, `div`, `section`, `header`, `footer`, `ul`, `ol`, `table`, `figure`, `hr`; in a deck, a `section` only as a slide (`slide_structure`) |
| `section[data-slide]` | Also one `aside[data-notes]` |
| `ul`, `ol` | `li` |
| `table` | `thead` (first), `tbody`, `tr` |
| `thead`, `tbody` | `tr` |
| `tr` | `td`, `th` |
| `figure` | One `figcaption`, plus one `table` (`figure[data-chart]` only) or one `svg` |

Every element may carry `class` and `style`. Other attributes: `lang`,
`data-doc-version` and `data-profile` on `html`; `charset` on `meta`; the
`data-*` markers named here on their elements; `data-id` as above; `colspan`
(1–1000) and `rowspan` (1–65534) on cells outside charts (a table with a span
refuses row operations); `href` on `a`; and the SVG attributes below. Every
other attribute is refused (`forbidden_attribute`), including `on*`, `id`
(outside SVG), `src`, `srcset`, `hidden` and every `aria-*` attribute other
than `aria-hidden` on SVG.

Forbidden elements: `script`, `iframe`, `object`, `embed`, `form`, `link`,
`img`, `picture`, `video`, `audio`, `canvas`, `input`, `button`, `select`,
`textarea`, `template`, `slot`, `base`, `dialog`, `details`, `math`, and any
`meta` without `charset`.

## Charts

`figure[data-chart]` holds its data as a table. The app draws the chart from
the table, above it, outside the stored HTML. The candidate and the Assistant
edit cells; the chart redraws. Scoring reads the table.

- `data-chart` is `bar`, `column` or `line` (H15).
- The table holds exactly a `thead` with one row of at least two `th`, then a
  `tbody` with at least one row (`chart_structure`). Column 1 holds category
  labels. Every other column is one series, named by its header. Units belong
  in header text, for example `Revenue ($M)`.
- No `colspan` or `rowspan` (`chart_structure`). At most 6 series and 100
  body rows (`chart_size`).
- A whole value cell matches `[+-]?[$€£¥]?[0-9]{1,3}(,[0-9]{3})*(\.[0-9]+)?%?`
  or `[+-]?[$€£¥]?[0-9]+(\.[0-9]+)?%?` (ASCII digits, no trailing newline), or
  is empty (a gap). Anything else returns `chart_value`.
- Series colours are `--chart-1` to `--chart-6` in column order. The app
  gives its drawn chart shapes their own classes, so document SVG rules do
  not restyle them.

## SVG

SVG is decoration: letterheads, icons, rules, simple diagrams. It carries no
text and is hidden from assistive technology.

- `svg` requires `aria-hidden="true"`. `title`, `desc`, `text`, `tspan`,
  `foreignObject`, `use`, `image`, `a`, `style`, animation and filter elements
  are refused (`svg_element`); `script` returns `forbidden_element`, as
  outside SVG. Allowed shapes may self-close (H24).
- Allowed elements: `svg`, `g`, `path`, `rect`, `circle`, `ellipse`, `line`,
  `polyline`, `polygon`, `defs`, `linearGradient`, `radialGradient`, `stop`,
  `clipPath`.
- Allowed attributes: `viewBox`, `preserveAspectRatio`, `width`, `height`,
  `x`, `y`, `x1`, `y1`, `x2`, `y2`, `cx`, `cy`, `r`, `rx`, `ry`, `d`,
  `points`, `transform` (not on `svg` itself, H25), `offset`, `gradientUnits`,
  `gradientTransform`, `aria-hidden`, `id`, `class`, `style`. Paint attributes (`fill`, `stroke`,
  `stop-color` and others) return `svg_paint_attribute`; colours come from
  CSS (H10).
- `id` is allowed only on `linearGradient`, `radialGradient` and
  `clipPath`, uses the `data-id` pattern, and is unique in the document.
- In CSS that applies inside SVG, `url(#<id>)` is allowed for `fill`,
  `stroke` and `clip-path` when `<id>` names a gradient (paint) or a
  `clipPath` (clip) in the same document. Every other `url()` is refused.
- Trust boundary: a path can draw shapes that look like letters or numbers.
  The validator cannot detect this. Data belongs in `figure[data-chart]`;
  the Assistant output contract says so.

## Styles (H13, H26)

The stylesheet and `style` attributes share the `deck_html_v1` lexical layer
(tokenizing, comment removal, escape decoding). The policy layer is separate
and specific to this format: `deck_html_v1` keeps its frozen verdicts, and
this format parses rule bodies recursively, so `@media` and `@supports`
contents get the same checks. Each declaration is checked on its own; the
validator never computes the cascade.

A declaration applies to subject kinds: the element kind of a `style`
attribute's element, or the kind of each selector's last compound. The kinds
are text elements, cells, list items, inline marks, containers, table parts,
`hr`, the root, head elements, `::before` and `::after`, `::marker`, `svg`,
SVG shapes, and `any` (a class or `*` selector). A compound with no type
selector takes the kind that its top-level `:is()` and `:where()` branches
agree on. A group inside `:not()`, `:has()`, `:nth-child(… of …)` or an
attribute bracket gives no kind. Each declaration passes two checks in order:

1. Refusal checks name a specific rule (table below).
2. A closed allowlist (H26) admits the declaration only when every subject
   kind allows its property and its value. Anything else returns
   `css_declaration`, except three families: item placement and
   self-alignment, `grid-template-rows`, `grid-auto-*` and multi-column
   properties return `css_reorder`; `height`, `max-height` and their
   block-size forms return `css_hidden_text`; `vertical-align` outside cells
   returns `css_overlay`.

The allowlist covers typography (font family, size, weight, style, variant
caps and numerals, line height, letter and word spacing, text alignment,
decoration, `text-transform`, white space and wrapping), boxes (margins,
padding, borders, radius, widths, `min-height`, box sizing, token backgrounds
and gradients, bounded shadows and outlines), table layout, container layout
(flex and grid containers with gap, non-reversed direction and wrap,
`justify-content`, `align-items`, `align-content`, `grid-template-columns`,
`flex` sizes), `aspect-ratio`, `overflow` `visible` or `auto`, list-style
keywords, `content` on `::before` and `::after`, `color` on `::marker`, and
SVG paint and stroke properties. Every custom property is refused.
[output_html_allowlist.py](../apps/api/app/core/output_html_allowlist.py)
holds the property and value tables; the browser mirror
(`apps/app/lib/aiw/output-html/css-allowlist.ts`) matches them.

`display` depends on the kind:

| Kind | Allowed `display` |
| --- | --- |
| Text elements, `hr`, the root | `block`, `flow-root` |
| `td`, `th` | `table-cell` |
| `li` | `list-item` |
| Inline marks | `inline`, `inline-block` |
| Containers | `block`, `flow-root`, `flex`, `grid` |
| `table`, `thead`, `tbody`, `tr` | Each its own: `table`, `table-header-group`, `table-row-group`, `table-row` |
| `::before`, `::after` | `block`, `inline-block` |
| `svg` | `block`, `inline`, `inline-block` |
| Class or `*` selectors | none |

The template rule `aside[data-notes]{display:none}` is the one exception.

Functions: a function that the property's allowlist entry does not name
returns `css_unbounded`. Sizes, spacing, `display`, `overflow`, `position`,
margins and the other bounded properties take no function at all; shadows
and outlines take `var()` only for a colour token. Shorthands that set a
bounded longhand are refused: `font`, `flex-flow`, `grid`, `grid-area` and
`grid-template` return `css_unbounded`, `inset` returns `css_overlay`, and
`list-style` is refused (`css_content` with a string). Use the longhands.

| Rule | Refused |
| --- | --- |
| `css_external` | `@import`, `@font-face`, `url()` (except SVG fragments above), `image()`, `image-set()`, `src()`, `expression()`, `element()` |
| `css_content` | `content` outside `::before` and `::after`, or other than `""` or `none` there; `counter()`, `counters()`, `attr()`, `symbols()`; a string in `list-style` or `list-style-type`; `counter-reset`, `counter-increment`, `counter-set`; a string or `var()` in `text-emphasis`; `hyphenate-character` other than `auto`; `@counter-style`; `display` on head elements; `list-item` outside `li` |
| `css_hidden_text` | `display` `none`, `contents`, `table-column*` or an unknown value; `visibility` other than `visible`; `content-visibility`, `text-overflow`, `line-clamp`, `zoom`, `font-size-adjust`, `text-security`, `tab-size`; `opacity` outside SVG shapes, or below 0.4 on them; `font-size` other than px from 10 or rem from 0.625 (no `em` or `%`, so sizes cannot compound); `line-height` below 1 (unitless or em), 10px, 0.625rem or 100%, or in another unit; `letter-spacing` or `word-spacing` below 0, except em down to -0.05em; `overflow` `hidden` or `clip`; a zero width or height; `text-transform` other than `none` or `uppercase` (H25); `color: transparent` |
| `css_reorder` | `order`, `box-ordinal-group`; `-reverse` in `flex-direction` or `box-direction`; `flex-wrap: wrap-reverse`; `grid-row*`, `grid-column*`, `grid-template-areas`; `grid-auto-flow: dense`; `float` outside SVG (H25); `direction`; `unicode-bidi`; `writing-mode`; a vertical `auto` margin outside `::before` and `::after`; another known `display` value the kind does not allow, `ruby*` included |
| `css_overlay` | `position` other than `static` (`static` returns `css_declaration`); `top`, `right`, `bottom`, `left`, `inset*`, `offset*`; `z-index`; `transform` outside SVG shapes, `translate`, `rotate`, `scale`; `clip`, `clip-path` other than a fragment reference, `mask*`; `filter`, `backdrop-filter`, `mix-blend-mode`, `box-reflect`; `border-image`, `border-image-outset`, a `border-image-width` length other than px; any negative margin; `text-indent`; the H24 bounds: `box-shadow` offsets and blur above 8px or spread above 4px, `text-shadow` offsets or blur above 2px, `outline-offset` outside 0–4px, an outline width above 4px, a decoration thickness above 4px; `::before` or `::after` wider or taller than 48px |
| `color_literal` | A colour value other than the H10 tokens, `currentColor`, `transparent` (not for `color`) or `inherit`, in any colour property or gradient; `initial`, `unset`, `revert` or `revert-layer` in a colour property; `var()` of a name other than a token; `-webkit-text-fill-color` and `-webkit-text-stroke*`; declarations of `--doc-*` or `--chart-*` |
| `css_host` | `:host`, `:host()`, `:host-context()`, `::slotted`, `::part` selectors |
| `css_same_color` | A `color` token and a `background` token in one declaration block whose contrast is below 4.5:1 in the light or the dark theme (a token on itself is 1:1), read through a `var()` fallback; `currentColor` in a background |
| `css_at_rule` | Any other at-rule (`@import` and `@font-face` return `css_external`, `@counter-style` returns `css_content`), or `@media` and `@supports` nested deeper than 8 levels |
| `unsafe_css` | `!important`, `<`, or text the lexer cannot read |

`::before` and `::after` are allowed for decoration with `content:""`; with
`position` refused they can draw only inline or block decoration, not
overlays. `::marker` allows `color` only. `::first-letter`, `::first-line` and
every other pseudo-element allow nothing.

SVG exceptions apply when every subject kind is `svg` or an SVG shape:
`clip-path`, `fill` and `stroke` with the fragment references above, and the
SVG allowlist entries (`stroke-width`, `stroke-linecap`, `stroke-linejoin`,
`stroke-dasharray`, `stop-color`, and `width`, `height` and `flex` sizes on
`svg`). `transform` and `opacity` (from 0.4) are allowed only on shapes inside
an `svg`, never on the outer `svg` element (H24).

Rendering:

- The renderer mounts the document in a Shadow DOM host and maps `:root` to
  an inner wrapper element, never to `:host`. The host's trusted rules come
  from the outer (light DOM) scope, which wins over any shadow rule:
  `contain: layout paint`, `isolation: isolate`, `overflow: auto` for
  documents and emails, and the pane's size. A deck host is a fixed 960 × 540
  box with `overflow: hidden`, scaled to the pane, and keeps the slide frame
  rules of `deck-preview.tsx`. The app's rules inside the shadow root follow
  the document's stylesheet, which cannot use `!important`; they include
  `svg{overflow:hidden!important}` (H24) and the chart shapes. Between the two,
  the file's profile stylesheet (`components/candidate/cowork/profiles/`)
  draws the document or email layout; the deck keeps its template stylesheet.
- The host defines the theme tokens. Stored HTML carries no theme.

| Token | Use |
| --- | --- |
| `--doc-bg`, `--doc-fg` | Page and body text |
| `--doc-muted` | Secondary text |
| `--doc-rule` | Lines and borders |
| `--doc-surface` | Table headings, callouts, deck canvas |
| `--doc-accent` | Accent text and lines |
| `--doc-accent-fill`, `--doc-on-accent` | Filled surfaces and the text on them |
| `--chart-1` … `--chart-6` | Chart series and figure colours |

The light and dark values are in `DESIGN.md` § Files, editing, and selection
and in
[doc-theme-tokens.ts](../apps/app/components/candidate/cowork/doc-theme-tokens.ts).
A family supplies validated colors and an optional font in `flow_config.look`.
The snapshot freezes it; the backend emits `policy.cowork_brief.look`.
[Document looks](document-looks.md) defines validation, the frozen named alias,
and the app's token rule. Stored HTML still names tokens only (H10).
Text tokens (`--doc-fg`, `--doc-muted`, `--doc-accent`) pass WCAG AA on
`--doc-bg` and `--doc-surface`, and `--doc-on-accent` passes AA on
`--doc-accent-fill`, in both themes, with or without an accent.

## Characters and canonical form

The `deck_html_v1` character rules, canonical lxml serialization,
non-mutating validation, element text flattening and UTF-16 context offsets
apply unchanged. One widening: childless SVG shapes may self-close inside
`svg` (H24).

Elements nest at most 256 deep (`html` is depth 1), the HTML parser's limit: a
deeper document returns `html_input`, and an edit that would nest deeper returns
`inline_markup`. After each operation batch the server parses and validates the
serialized result, so a stored file always reads back.

Every attribute value holds at most 8,192 characters after parsing
(`attribute_size`, checked with the other element rules). libxml2 escapes a long
attribute value in quadratic time. This narrowing shipped before any output was
stored, so H9 needs no migration. A write serializes once: the size guard's
canonical bytes are the stored body.

Refusal precedence: source character and syntax checks before parsing;
document siblings and control characters; root and profile structure; the
stylesheet; non-element nodes (`html_input`); element checks (forbidden
elements, text nesting, attributes, SVG), then placement, then IDs, each over
all elements in document order; charts and `table_size` in one pass; the size
guard (`file_size`); then a second source guard on the raw text. The parity
corpus pins the first failing rule. On an inline Assistant `write`, the repair
(§ Assistant) runs after control characters and before root and profile
structure. The second source guard still reads the original raw text.

## Text projection

`extract_output_text` returns `output_text_v1`:

- `version`, `profile`, `title`; `fields` for email (`{name, id, text}`).
- `body`: a list of nodes in document order. Node kinds: `heading`
  (`id`, `level`, `text`), `paragraph`, `quote`, `list` (`ordered`, `items`
  of `{id, text}`), `table` (`rows` of `{id, group, cells}`, each cell
  `{id, text, header, column, colspan, rowspan}`), `chart` (`chart`, `caption`, and
  the `table` node), `figure` (an SVG figure: `caption` only), and for decks `slide` (`number`, `id`, `layout`,
  `body`, `notes`). Structural wrappers add no node.
- Each text element appears once. Email fields appear only in `fields`;
  chart cells only in their chart.
- A row's `group` is the 0-based number of its row group (`thead`, `tbody` or
  bare rows). A cell's `column` is its logical column under the HTML table
  algorithm. `colspan` is kept as written; `rowspan` stops at the end of its
  group. The validator refuses a table whose span area (colspan × effective
  rowspan, summed) exceeds 100,000 (`table_size`, H26). Markdown renders each
  cell once on logical columns and pads only the first row to the table
  width.

`render_output_markdown` formats that object once, with list and table
structure. The format registry ([workspace-formats.md](workspace-formats.md))
assigns it to submission, grep, shell snapshots, Moves evidence, segments,
change previews, employer `content_markdown` and scoring. `read` returns the
canonical HTML.

## Edits

Candidate saves use `output_transaction_v1`: the `deck_transaction_v1`
request, idempotency and refusal shapes (`output_html_invalid:<rule>`), with
these operations. The body also carries `schema_version:
"output_transaction_v1"`, because both transaction bodies carry `ops`. An
inserted element takes its ID from `id` (decks use `new_id`). An output file
accepts no other save body; a source accepts none (`artifact_read_only`).

| Operation | Payload | Rules |
| --- | --- | --- |
| `set_text` | `id`, `expected_text`, `html` | Any text element; inline marks only |
| `set_font` | `id`, `family?`, `size?`, `weight?` | `family`: string of at most 200 characters, a font-family list (names and generic families); `size`: integer px, 10–96; `weight`: integer, 100–900 in steps of 100; null clears |
| `insert_sibling` | `after_id`, `id`, `html` | `p`, `li`, `blockquote`, not an email field; same tag as the target |
| `delete_element` | `id` | `p`, `li`, `blockquote`, not an email field; not the last `li` of a list |
| `insert_row` | `after_id`, `id`, `cells` (`{id, html}` per column, at most 1,000) | Body rows of a table without spans; cell count equals the column count |
| `delete_row` | `id` | Body rows of a table without spans; not a `thead` row, the last row of its `tbody`, or the last body row of a table without a `tbody` |

A transaction holds 1 to 200 operations (`op_count`). New IDs must be
unused, including IDs deleted earlier in the same transaction. An unknown target ID returns `unknown_element`. A transaction
that targets one ID with two operations is applied in order; an operation on
an ID deleted earlier in the transaction returns `unknown_element`.

Every refusal carries the first failing rule (pinned by the parity corpus)
and three nullable location fields: `element_id` (the failing element's
`data-id`, or for an element without one, such as an inline mark, its text
element's), `detail` (the failing declaration or attribute, cut to 200
characters), and `hint` (the nearest allowed token or tag). The HTTP 409 names the location detail
`rule_detail`, because `detail` is the error envelope's string; it also
carries `op_kind`. Save events add `op_kinds` and distinct `element_ids`, row
cell IDs included, as for decks. Each is null when the failure has no such
location, for example file size, a malformed root or an unknown target; the
validator never invents one. Assistant refusals also list up to
10 further violations (`max_violations`), so one retry can fix them all. The
list holds one entry for each other rule, in the order the checks meet them,
then repeats of a rule in the order met (L690). The browser mirror reports
only the first rule. The Assistant tool result carries `error_code:
output_contract_violation`, `rule`, `element_id`, `rule_detail`, `hint` and
`violations` (each `{rule, element_id, rule_detail, hint}`). Compilation
collects the violations with a second, collecting parse, only for a refused
body. An inline Assistant `write` of an output file is the exception: its one
parse collects on the repaired tree (§ Assistant), so the list names only the
faults that remain after the repair. Each collecting parse runs the
stylesheet, element, placement, ID, chart and table checks to the end before
it selects the list. It keeps at most 21
records: the first violation, 10 other rules and 10 repeats. A refusal from
the storage transaction (element scope) carries no further violations.

After each candidate save and Assistant patch, the browser measures slide
overflow on decks. When an edit makes a slide's overflow grow, the app shows
a warning; it does not refuse the edit (H16). Candidate saves change
structure only through the operations above and CSS only through `set_font`.
Every other structure, CSS and SVG change goes through Assistant writes and
patches, which validate the whole document. Context items, element scope and
the Assistant refusal path follow the `deck_html_v1` rules: the model retries
within its step budget. A compilation refusal reads
`output_contract_violation:<rule>; element_id=<id>`; a refusal from the
storage element-scope check reads `output_contract_violation:<rule>`. The
prompt names the element and, in a deck, its slide. The chip label is the head
title, or the file and revision when the title is empty. When no corrected save
succeeds, the refusal message replaces the model's final reply, as for decks. The
message follows the output refusal table in `DESIGN.md`: a rule a candidate can
trigger has its own message; every other rule has the generic message.

## Assistant

- Sessions with an output slot get one output contract block in the Assistant
  prompt (`output_contract` in `assistant_policy.yaml`). The policy holds the
  block in three parts: `before_deck_layout`, `deck_layout` and
  `after_deck_layout`. A session with an output slot of profile `deck` gets
  all three parts. Every other output session gets the block without
  `deck_layout` (L690). The block states the creation rule, the profiles and
  their structure, the deck layout and fit rules (deck sessions only), the
  text elements and `data-id` rule, the inline marks, list items, the
  elements that take no `data-id`, the `display` selector rule, the forbidden
  elements, a summary of the CSS allowlist, the colour tokens, charts, SVG,
  the size limit, paged `read` and the refusal fields. Other sessions get no
  block, so their prompt bytes do not change.
- `deliverable_slots` entries of output slots carry `content_mode:
  output_html_v1` and `profile`. Artifact entries of output files carry
  `content_mode: output_html_v1`.
- `patch` and `edit` work on the canonical HTML with exact text. An output
  file is bounded only by the 1,048,576-byte guard (`file_size`), not by the
  200,000-character cap of text files, so every stored output stays patchable.
  A `write` keeps the 200,000-character cap on its `content`, as the shared
  tool schema states: a whole-file rewrite of a larger file is longer than a
  model reply. A change set holds at most 2,097,152 characters of file
  content, two full-size outputs, counted on the canonical bodies for
  `write`, `patch` and `edit` alike and on the canonical body of a shell file
  promoted as output HTML.
- A model edits a long output without reading every part: `grep` finds the
  passage (its Markdown line), one `read` of the first part gives
  `base_revision_id`, and an `edit` replaces the passage's exact HTML text.
  The output contract block says so in one sentence; a near-1 MB edit takes
  three of the 24 tool steps of a turn.
- The server repairs four mechanical faults in the inline `content` of an
  Assistant `write` to an `output_html_v1` file, new or existing (L690 item
  1). The `patch` and `edit` tools, candidate saves, a `write` with
  `staged_output_id`, other content modes, material conversion and reads get
  no repair.
  - A `code` element becomes a `span` when it has no `svg` ancestor and its
    nearest ancestor that is neither an inline mark nor a `code` is a text
    element. The `span` keeps the children, text and attributes of the
    `code` element, but not its `data-id`. Every other `code` element, for
    example one in `pre` or under a structural element, stays `code` with
    its `data-id`, and the validator refuses it.
  - A `data-id` on an HTML element that takes none is removed. A `code`
    element that stays `code` keeps its `data-id`. The repair changes nothing
    inside `svg`.
  - When the text of a `style` element contains `data-id` in any letter case,
    or a backslash (a CSS escape can spell the name), the repair removes
    no `data-id`, because a CSS attribute selector can name it. A `code`
    element with a `data-id` then stays `code`. The validator refuses these
    elements. The other repairs still run.
  - A text element, `tr` or slide without a `data-id` attribute gets
    `repair-<n>`. `n` counts from 1 in document order and skips each value
    that a `data-id` or `id` in the body already holds. The same body
    therefore always gets the same ids.
  - A `ul` that is a child of an `li` of a `ul` is lifted (L701): its items
    become items of the outer list, directly after that `li`, in source
    order. Text after the inner list stays in the outer item, before the
    lifted items, with one space added when neither side of the join has
    whitespace. Nested levels lift from the innermost. A list stays in place,
    and the validator refuses it (`content_model`), when it or its outer list
    is an `ol` (a lift would change the numbers), when it has an attribute, or
    when it holds text other than whitespace or an element other than `li`.
  - The repair does not change `pre`, `b`, `i`, `h5`, `h6`, a present
    `data-id` that is empty or invalid, a duplicate `data-id`, or any CSS.
    The validator refuses them.
  - The full validator then runs on the repaired tree, and no rule changes.
    The stored content is the canonical form of the repaired body. A refusal
    names only the faults that remain, and its further violations follow the
    L690 order (§ Edits). A refusal gives no `element_id` for an element
    whose `data-id` the repair generated, in the first violation and in each
    further violation.
  - When a repair runs, the `write` tool result and the stored tool call carry
    `repairs`: a list of `{rule, count}`. The rules are `forbidden_element`,
    `structural_id`, `missing_id` and `content_model`, in that order, and only
    a rule with a count above 0 is listed. `content_model` counts one per
    lifted list. The counts add up over the inline output files of
    the write. A `code` element with a `data-id` counts once as
    `forbidden_element` and once as `structural_id`. A write without a repair
    and a refused write carry no `repairs` field. The field holds no content
    text and no ids. It is not part of the compiled change fingerprint
    (`compiled_sha256`). A successful `write` ends the turn, so no model step
    reads the field; it is a stored record for measurement.
  - The browser mirror does not repair. A candidate edit that adds `code` is
    still refused. The output contract block still names `code` as refused.
- Storage revalidates every Assistant write inside the apply transaction and
  then applies element scope.
- A contract refusal anywhere in compilation is a refusal the model can
  answer (`deck_contract_violation` or `output_contract_violation`), also when
  the stored body's change preview fails today's validator; it never fails
  the turn.
- One Assistant change parses each body once for validation, the change
  preview and storage. While the change runs, a context-variable scope maps
  each exact body to its canonical form, Markdown and validated tree; all are
  pure functions of that string, so a hit returns what a new parse returns.
  The scope ends with the change, so no body outlives it or reaches another
  request. A repaired `write` puts only its canonical repaired body in the
  scope. The original body gets no entry, so a path without the repair still
  refuses it. A 970 KB patch takes two parses when its result is canonical and
  three otherwise (six before), the stored body's preview included.
- The smoke provider ([smoke_html_edits.py](../apps/api/app/providers/smoke_html_edits.py))
  appends one sentence to the chip's element, else to the first `p` or `li`
  that is not an email field, and creates a file from its template when the
  message asks to create or start a `.html` path in a session with a deck or
  output slot. A chip edits the one file that holds its element under the
  chip's label (head title, else file title and revision) and nothing when
  two files match. A file longer than one read is read part by part only
  until the parts hold the edit target: the first part gives the head title,
  and the edit appends the sentence to the chip's selected text, else to the
  first body `p` or `li` the parts read so far hold. When no part before the
  last holds one, the provider has read the whole file and edits it as a
  whole read. Parts count only from the latest read at offset 0 and in its
  revision. The provider does not check its edit: the compiler does, so an
  edit the contract refuses (text in a chart value cell) takes the refusal
  path, and after a refused change the provider replies instead of trying
  again. After a whole read, a stored body that fails its contract gets no
  edit; a partial read does not parse the body, so the compiler refuses that
  edit. The smoke model
  (`smoke-assistant-v1`) is offered `write` as well as `patch`, so a smoke
  stack creates files (H30); every real model keeps its tool set.

## Validator changes

A validator change may only allow more (H9). A change that removes an allowed
construct ships with a migration of stored content and new parity-corpus
cases.
