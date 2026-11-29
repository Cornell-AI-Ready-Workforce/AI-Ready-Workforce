# HTML deck v1

Status: canonical | Last verified: 2026-11-18 (L701: read results up to 64,000 bytes; document_v1 writes retired; stored readers unchanged)

A validated deck mounts in a Shadow DOM host in the app origin, without an
iframe. A client sanitizer runs before mounting. It uses the validator's
allowlist for elements, attributes, links, styles, and structure, and mounts
style text through `textContent`, never HTML string concatenation. The renderer
shows notes below the filmstrip and rewrites `:root` to `:host` inside its
Shadow DOM. The server validator is authoritative; the browser mirrors its
refusals, serialization, and text projection, and refuses the whole deck on any
refusal regardless of the rule name.

The HTML deck v1 contract:

- Artifact type `html` with metadata `content_mode: "deck_html_v1"`. Canonical UTF-8 serialization contains at most 32768 bytes; source formatting and discarded comments do not count.
- The content root is `main[data-deck]`. Its element children are only `section[data-slide]`, numbered 1 through N in document order without gaps.
- The head contains `meta[charset]`, `title`, and exactly one `style`. The charset must be `utf-8`, case-insensitively. The source guard requires `title` directly inside `head`; a misplaced or second title returns `html_input` before parsing.
- Comments are allowed and ignored.
- Every slide and text element has a unique `data-id` matching `^[a-z0-9][a-z0-9-]{0,63}$`.
- Text elements are `h1`, `h2`, `h3`, `p`, `li`, `td`, `th`, `figcaption`, and `aside[data-notes]`. Structural wrappers are `div`, `table`, `thead`, `tbody`, `tr`, `ul`, `ol`, and `figure`; they carry no `data-id`.
- Text elements contain only text and the inline marks `strong`, `em`, `br`, and `a[href]`. Link schemes are limited to `http:`, `https:`, and `mailto:`; scheme matching ignores ASCII case only, and non-ASCII lookalikes return `link_href`. Nested anchors return `nested_anchor` before parser repair.

The shared content model limits element children:

| Parent | Element children |
| --- | --- |
| `main` | `section` |
| `section` | `h1`, `h2`, `h3`, `p`, `div`, `ul`, `ol`, `table`, `figure`, `aside[data-notes]` |
| `div` | `h1`, `h2`, `h3`, `p`, `div`, `ul`, `ol`, `table`, `figure` |
| `ul`, `ol` | `li` |
| `table` | `thead`, `tbody`, `tr` |
| `thead`, `tbody` | `tr` |
| `tr` | `td`, `th` |
| `figure` | `figcaption`; `img` is forbidden |
| Text elements | Inline marks only; no text elements or wrappers |

Placement rules:

- List items require a `ul` or `ol` parent. Table cells require a `tr` parent. Captions require a `figure` parent. Notes require a direct `section` parent; each slide may have one notes element, hidden in the rendered deck.
- If a table has `thead`, it must precede every other element child; otherwise the save returns `content_model`.
- Structural refusals are `slide_structure` (misplaced sections), `element_placement` (text or inline elements outside their allowed context, or direct text inside a structural element), and `content_model` (other disallowed parent/child pairs).
- Check order: global main/slide checks precede stylesheet validation and document-order element checks. Forbidden-element, text-nesting, and attribute checks precede section-placement checks. Placement checks precede ID checks. The parity corpus pins the first failing rule.

Every element may carry `class`. Other allowed attributes are:

| Element | Attributes |
| --- | --- |
| `html` | `lang`, `data-deck-version="1"` |
| `meta` | `charset` |
| `main` | `data-deck` |
| `section` | `data-slide`, `data-id`, `data-layout` |
| Text elements | `data-id`, `style` |
| `aside` | Also `data-notes` |
| `td`, `th` | Also `colspan`, `rowspan` |
| `a` | `href` |

Layouts are `title`, `bullets`, `two-column`, `table`, and `image`.
Every other attribute is refused, including `on*`, `id`, `src`, and `srcset`.
Forbidden elements are `script`, `iframe`, `object`, `embed`, `form`, `link`,
`img`, `svg`, `video`, `audio`, `input`, `button`, `template`, `slot`, `base`,
and any `meta` without `charset`.

Styles:

- Inline `style` is limited to text elements and the properties `font-family`, `font-size`, and `font-weight`. Each value is `var(--deck-…)` and references a custom property declared on `:root` for that property. Root deck tokens use the `--deck-` prefix.
- A single-pass tokenizer checks stylesheet code. Comments open only outside strings. Raw newlines in strings and unterminated comments or strings are refused. Comments are removed from token names before identifier and function-name escapes are decoded, and refusal checks run after decoding, so `ur/**/l(` is refused, including comment joins inside escapes.
- Outside strings and comments, the tokenizer refuses `@import`, `!important`, and functions whose decoded names end with `url`, `image-set`, `-webkit-image-set`, `expression`, `src`, or `image`, also when the name is prefixed with NBSP or ZWSP. Literal `<` is refused everywhere in the style element, including strings and comments.
- Validation requires explicit top-level declarations: `section[data-slide]` sets `aspect-ratio:16/9`, and `aside[data-notes]` sets `display:none`. These are declaration-level checks; they do not compute the CSS cascade or browser layout.
- L197 freezes the style element to the packaged template's rules and declaration order. Only `--deck-accent`, the template's colour token, may change. It accepts only `#rgb` and `#rrggbb` (otherwise `color_token`), and an accent with contrast below 4.5:1 against white returns `css_same_color`. Font tokens stay frozen. Other stylesheet changes return `stylesheet_template`. Title-slide `h2`, `h3`, links, and table headings use white text against the accent background.
- CSS `content`, counters, and `attr()` return `css_content`, `css_counter`, and `css_attr`. Only the frozen template pseudo-elements use `content:""` (bullets, the heading bar, the footer rule); they generate no scored text. Every other `content` declaration is refused, including empty content in inline styles or altered template rules.
- Slides use `overflow:auto` and title slides `justify-content:safe center`, so overflowing centered text stays reachable. This is interim choice A; the owner will decide the final shape on the board.
- Inline styles receive the same generated-text and hidden-text checks before the font-token check. Hidden-text refusals are `css_display_none`, `css_visibility_hidden`, `css_font_size_zero`, `css_zero_size`, `css_off_canvas`, and `css_same_color`. The frozen notes rule is the only permitted `display:none`. Matching literal foreground and background colours are refused without computing the cascade.

Characters and canonical form:

- Unicode categories Cf, Co, Cc, noncharacters, and the fixed `Default_Ignorable_Code_Point` ranges of [Unicode 16.0.0](https://www.unicode.org/Public/16.0.0/ucd/DerivedCoreProperties.txt) return `control_character`. U+200C, U+200D, tab, line feed, and U+FE0E/U+FE0F after a non-selector character (typed emoji) are allowed. Source text and numeric and named references are checked before parsing on both whole-content and operation paths; text and attribute values receive the same checks.
- Self-closing non-void tags return `html_input` before parsing. Root siblings other than comments, and text outside `html`, are refused.
- Validation never normalizes or mutates its input. Storage keeps the canonical lxml HTML serialization at import and after every write; [deck_html.py](../apps/api/app/core/deck_html.py) owns its byte-level rules.

The shared [parity corpus](../apps/api/tests/fixtures/deck_validator_corpus.json)
([schema](../apps/api/tests/fixtures/deck_validator_corpus.schema.json)) feeds
backend `test_deck_validator_corpus.py` and frontend Vitest. Cases pin verdict,
refusal code, canonical HTML, and extracted Markdown. An input with two
violations pins the first failing rule in validator order.

Flattened element text concatenates descendant text nodes in document order.
Each `br` contributes `"\n"`; entities are decoded. Whitespace is neither
collapsed nor trimmed. Comments contribute no text. Context-item offsets
count UTF-16 code units in this flattened text.

Deck context items:

- `text_node_id` resolves as a text element's `data-id` in the referenced revision. Revision hashes, UTF-16 ranges, quote hashes, and the 4,000-character quote cap use the document context checks and error shapes.
- The chip label uses the head title; its quote contains only the selected text. The prompt names the element ID and slide number and limits changes to that element.
- Selection text uses the `<<selected_text>>` and `<</selected_text>>` fence. Occurrences of either marker inside the selection become `<<marker removed>>`.
- The save transaction reads the request's bound element IDs from persisted context items. It replaces each permitted subtree with a placeholder and compares the remaining canonical trees. A changed tag, non-style attribute, sibling, ancestor, tail, or missing target returns `element_scope` and writes no revision. The bound element's own validated style may change. Unscoped requests keep whole-deck editing.

The derived `deck_text_v1` object contains `version: "deck_text_v1"`, the
head title as `title`, and a `slides` array. Each slide contains `number`,
`id`, `layout`, `title`, `elements`, and `notes`. Missing layout and notes
are null. Slide title is the first `h1`, `h2`, or `h3` flattened text, or
null. Elements contain `{id, tag, text}` in document order, excluding notes.
Notes contain the flattened `aside[data-notes]` text.
`extract_deck_text` supplies this object to both scoring and employer reports.
`render_deck_text` formats it with list and table structure; it does not extract text again.
`deck_html_to_markdown` validates, extracts once, and calls that formatter.
Extraction stays available for stored decks that fail rendering validation.

The [deck module](../apps/api/app/core/deck_html.py), its `deck_html_styles` and `deck_html_operations` siblings, and [content rules](../apps/api/app/content/deck_html_rules.py) provide validation,
canonicalization, `deck_text_v1` extraction, and atomic in-memory operation
batches:

- The authored-material loader stamps missing slide IDs as `s{n}` and text IDs as `s{n}-e{k}` in document order, counting authored IDs and notes. Authored IDs stay fixed; collisions are refused. Loader refusals name the relative material path.
- Imports and source-pack API writes store canonical HTML. Data-pack validation refuses noncanonical deck material from other callers. Source-pack creation and PATCH canonicalize material content. Approval, deprecation, and mock-pack creation do not revalidate or rewrite deck material.
- Deck capability manifests expose full content and the direct-edit capability.
- Candidate saves, restores, Assistant changes, and internal artifact writes validate and canonicalize decks before they store content and compute hashes. Candidate saves and Assistant updates compare canonical content before they accept a revision; formatting-only changes return the no-op refusal.
- An invalid candidate save returns `error_code: deck_html_invalid` and `detail: deck_html_invalid:<rule>`, where the rule is exactly the validator's rule name.
- Assistant compilation returns `deck_contract_violation` with the same rule name and validated element ID, so the model can retry within the step budget. Storage revalidates changes inside the transaction; a refusal keeps the prior revision.
- Only `deck_contract_violation` replaces the final model reply with the deck refusal message, and only when no corrected save succeeds. The deck contract runs before generic character caps, so an oversized deck returns `file_size` and its L198 message. Non-deck refusals keep the model's own reply; model-facing correction instructions are never the candidate reply. Deck refusals use the editor's approved message map, kept equal by a pytest contract check. Provider success wording cannot replace that refusal.

Families with a deck deliverable receive one Assistant HTML contract block:

- It requires stable element IDs, allowed inline marks, deck font tokens, and the file-size limit. Each context chip carries its own edit-scope instruction.
- The visible `deliverable_slots` entry includes the linked deck's `slide_count`. Prompt assembly ignores comments and counts canonical `section[data-slide]` tags without validating stored decks.
- Legacy manifests keep `active_changeset`; generic_v3 manifests omit it.
- The smoke provider's deck and output edits are defined in [smoke_html_edits.py](../apps/api/app/providers/smoke_html_edits.py); its `patch` tool path and legacy `prepare_changeset` path share one element edit, which the compiler checks like any other change.

Deck text projection:

- `read` returns the raw canonical HTML. A `read` result over 64,000 bytes is cut at a text boundary and marked `truncated` (L701; a `grep`, `glob` or `shell` result keeps the 32,000-byte limit); before the cut, a document_v1 file is converted to Markdown, and the full Markdown is returned when it fits (L247). The notice of a cut part names the byte position where it stopped; `read` with that `offset` (and an optional `length`) returns the next part of the same text (H14). An offset inside a character or past the end, or a part that cannot hold one whole character, returns `read_range_invalid`.
- `grep`, shell snapshots, and submit read `deck_html_to_markdown`; grep line numbers index that projection, not the HTML. The projection includes every text element, slide headings, lists, tables, and notes. Heading and table-cell line breaks become spaces.
- Research segment input, change-set previews, employer `content_markdown`, and audit-packet revision text also use this projection. Raw revisions stay stored.
- Employer report deliverables expose optional `content_html` from the submitted canonical deck revision. It is null for non-deck deliverables, purged revisions, invalid decks, and all other `Deliverable` producers. An invalid stored deck returns `deck_unrenderable: true` and its extracted text in `content_markdown` (L199). If fallback parsing or text rendering fails, `content_markdown` is empty and the flag stays true. The read model supplies no candidate-facing copy; the employer surface owns its fixed sentence.
- After submission, the report uses the submitted revision reference, never a later draft or a cached copy. Content availability gates HTML, Markdown, JSON, and `raw_content_retained` together. A purged workspace revision returns null HTML, empty Markdown and JSON, and `raw_content_retained: false`.
- Research segment inputs omit revisions whose content has been purged.

Deck transactions (`deck_transaction_v1`):

- The candidate revision POST accepts `{base_revision_id: UUID, ops: [...], client_save_id?: UUID | null}` beside the text save body. It requires 1–200 operations, refuses unknown request fields, and has no `base_content_hash`. Stylesheet tokens are computed once per batch; full validation runs before and after the batch.
- The server assigns a save ID when `client_save_id` is omitted or null. A repeated save ID with the same request returns its original saved revision, even after a later save. Different request data with that ID returns `client_save_id_conflict`.
- The session and artifact locks protect the base-revision check. A stale base returns 409 with `current_revision`. A transaction applies atomically through `apply_ops` and stores its canonical UTF-8 string. An unchanged result returns `artifact_content_unchanged` without a revision or save event.
- Operation refusals return 409 with `error_code: deck_html_invalid`, `detail: deck_html_invalid:<rule>`, `rule`, `element_id`, and `op_kind`. Deck refusals and stale-base responses include the standard `error_detail` and `request_id` fields. OpenAPI describes both structured responses; Restore also documents its stale-base response. Malformed request bodies return 422.
- Save events add ordered `op_kinds` and distinct `element_ids`, including inserted IDs, without HTML or selected text.
- Unknown operation kinds or fields are refused. The request schema bounds every element ID to 64 characters and enforces the ID pattern. Operation `html` and `expected_text` fields allow at most 32768 characters; the final deck still has the 32768-byte limit.
- `set_text` checks `expected_text` against flattened text before it replaces allowed inline HTML. `set_font` requires at least one of `family`, `size`, or `weight`, and accepts declared root tokens of the requested font property; null clears a property, and an empty style attribute is removed.
- `insert_sibling` and `delete_element` accept only `li` or `p`. Inserted elements keep the target's tag and require an unused valid ID. Deletion refuses the last `li` of its list. Deleted IDs cannot be reused in the same transaction.
- Validation errors carry a rule, and an element ID only when the ID matches the ID rule; otherwise the ID is null. Errors raised while one operation applies carry its kind. Post-batch validation errors carry `op_kind: null`.

Deck creation and template:

- The shared fixtures contain a six-slide sample and the supplied four-slide template (`title`, `bullets`, `table`, `two-column`). The `image` layout is allowed; the template has no image slide.
- The Assistant's `write` tool definition is the same for every task family (L201): no deck parameter and no deck sentence. In a session whose frozen deliverables include a candidate-visible deck, a write that creates a new `.html` file is a deck write: its artifact type is `html`, empty content seeds the blank template, and supplied content must satisfy the deck contract. A session with an output slot creates output files instead ([output-html-v1.md](output-html-v1.md) § Identity). In a session without a deck deliverable or an output slot, a `.html` path is ordinary text.
- The match is the lowercase `.html` suffix of a new file; an existing `.html` text file keeps its mode, and staged-output promotion does not change. Compilation validates new decks before storage, so invalid bodies use the compile-error retry path. Later edits use the normal tools.
- The deck contract in the assistant policy, rendered only for deck sessions, states the creation rule and lists the four layouts and their element IDs.
- The production template is `app/resources/deck_template.html`, included in Python package data and the API image. API and frontend template fixtures must match that resource byte for byte.
