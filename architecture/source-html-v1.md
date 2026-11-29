# Source HTML v1

Status: canonical (owner lock L519: H2, H6, H10, H14, H16, H20, H21, H36) | Last verified: 2026-11-12 (L628: the bridge redraws the scroll bars when data-wide comes on, for WebKit, and keeps html's inline style; the bridge marks a page wider than the frame data-wide; source frame declares --font-sans; L603: document source grammar, meta marker, profile requirement at bundle check/push; frozen stored reads)

`source_html_v1` is the contract for source files: emails, dashboards, reports
and other reading material in a task's source pack. A source is free HTML in
the style of a Claude artifact, scripts included. Nobody edits it during a
session. New scriptless bundles declare a document or email profile. A source email (L589) has
`data-profile="email"`, and `body` holds one `<header data-email>` with
`<p data-field>` values for `from`, `to`, `cc`, `bcc`, `date` and `subject`, in
that order, then `<section data-body>`. `from`, `to` and `subject` are
required; `cc`, `bcc` and `date` are optional.

## Document profile and bundle authoring

`html[data-profile="document"]` opts into the static document grammar. Its body
uses `main`, `h1`–`h4`, `p`, `ul`, `ol`, `li`, `table`, `thead`, `tbody`, `tr`,
`th`, `td`, `blockquote`, `hr`, `strong`, `em`, `a` and `br`. The document skeleton
keeps `html`, `head`, `meta`, `title` and `body`. One optional `p[data-meta]`
immediately follows an `h1`, ignoring whitespace and comments. It projects as
an ordinary paragraph. A title heading is not inserted into headingless input.

The profile refuses `style` elements (`source_document_profile:style_element`),
`style` attributes (`:style_attribute`), `class` attributes (`:class_attribute`),
and script elements, event handlers or JavaScript URLs (`:script`). Unsupported
elements, attributes and meta placement return `:element`, `:attribute` and `:meta`.
Allowed attributes are `lang`, `dir`, `title`; `data-profile` on `html`;
`charset` on `meta`; `data-meta` on `p`; `href` on `a`; `start` on `ol`;
`colspan` and `rowspan` on cells; and `scope` on `th`. No column-width marker exists.

New scenario bundle check/import/push refuses an unprofiled scriptless source
with `source_profile_required`. Script means any script element, event handler
or JavaScript URL, as in the existing static checker. Scripted free HTML still
requires the existing data-block and checked-stamp contracts. Profiled bundle
materials refuse author CSS (`profile_author_css`); the document grammar gives
its more specific refusal first. Stored unprofiled sources and stored email CSS
remain readable. Reverting a stored bundle does not apply the new authoring rules.

The converter emits document or email profiles without a stylesheet. Code becomes
plain inline text or paragraphs with line breaks; headings above level four become
`h4`. Source read, scoring and submission projections keep their earlier bytes.

Delivered: the static checks and text projection
([source_html.py](../apps/api/app/core/source_html.py)), the pack build
checker, the sandboxed source frame and its bridge
([source-frame.tsx](../apps/app/components/candidate/cowork/source-frame.tsx)),
the app-wide `frame-src 'none'` header, the format registry entry
([source_html_v1.py](../apps/api/app/content/formats/source_html_v1.py)), API
pack validation, workspace write checks, source context items, and the file
viewer source view
([source-view.tsx](../apps/app/components/candidate/cowork/formats/source-view.tsx)),
and the paged Assistant read
([candidate_workspace_read_tool.py](../apps/api/app/services/candidate_workspace_read_tool.py)).

## Threat model

Pack authors (people and authoring tools) write sources, and pack review
approves them before any session uses them. Even so, a source must not
reach the app origin, the network or the app UI (H2). The sandbox blocks the
app origin. The frame CSP blocks every request the frame makes. The parent
page's `frame-src 'none'` blocks the frame navigating itself, which the frame's
own CSP cannot stop. The bridge rules keep the app UI under app control.

One channel stays open, and the owner accepts this risk (H21): no browser
applies CSP to WebRTC, so a source script can reach an outside STUN server.
Mitigations are `webrtc 'block'` in the frame CSP, the bridge removing
`RTCPeerConnection` and `webkitRTCPeerConnection` before authored scripts run
(best effort), and the static check `source_webrtc`.

## Identity and storage

- Artifact type `html`, metadata `content_mode: "source_html_v1"`. Only pack
  authoring creates it. Candidate saves, restores, internal appends and
  Assistant writes return `artifact_read_only`, whatever the artifact status.
- The stored body is the authored UTF-8 HTML, at most 2,097,152 UTF-8 bytes
  (H14, `source_file_size`), enough for an inlined chart library and its data.
  Storage does not canonicalize it. Its content hash is `workspace_content_hash`,
  as for every other format.
- The body is a complete document: `<!DOCTYPE html>`, `html`, and `head` with
  `meta[charset="utf-8"]` and exactly one non-empty `title` as a direct child
  (`source_document`). The parser supplies `body`; a frameset document is
  refused (`source_forbidden_element`). A body that is not text or not UTF-8
  returns `source_document`.

## Static checks

`validate_source_html` refuses a source when it:

- uses any element in `link`, `iframe`, `frame`, `frameset`, `fencedframe`,
  `portal`, `applet`, `object`, `embed`, `audio`, `video`, `source`, `track`,
  `base`, `form` or `meta[http-equiv]`, in any namespace
  (`source_forbidden_element`);
- has a `template` with a `shadowrootmode` or `shadowroot` attribute
  (`source_forbidden_element`): a browser renders a declarative shadow root,
  and the text projection leaves template contents out;
- loads a resource (`source_external_resource`): a `src` on any element other
  than a `data:image/(png|jpeg|gif|webp)` URL, any `script[src]`, an `img`
  without `src`, any `srcset` or `ping`, a `background` attribute other than
  such an image, an `href` or `xlink:href` outside `a` and `area` other than
  `#id` or such an image, an SVG animation of `href`, a `url()` other than a
  same-document `url(#id)` in an SVG animation's `to`, `from`, `by` or
  `values`, `@import`, or CSS
  `url()`, `src()`, `image()`, `image-set()` or `cross-fade()` other than those
  image types, `@font-face` with `data:font/(woff|woff2)`, and same-document
  `url(#id)` references. Links in `a` and `area` are not checked;
- has a `noscript` element (`source_forbidden_element`): sources always run
  with scripts;
- has any content before `head`, or a `head` whose first child is not
  `meta[charset]` (`source_head_order`), so the app's CSP comes before every
  authored script. The check accepts only the prefix the renderer accepts:
  optional ASCII whitespace, `<!DOCTYPE html>`, `<html>` with attributes,
  `<head>` with no attributes, then a `meta` whose only attribute is `charset`
  with the value `utf-8`, separated only by ASCII whitespace, with no BOM or
  comment before `head`. Tag names, the doctype and the charset value match in
  any letter case; attribute values may be quoted or unquoted, and the `meta`
  may end in `/>`. The static checks and the renderer share one corpus of prefix
  cases (`apps/api/fixtures/source_html_v1/head_prefix_cases.json`);
- has a script but no data block (`source_data_block_missing`), or a data
  block that is not strict JSON (`source_data_block_json`: no NaN or Infinity,
  no out-of-range numbers, no repeated keys, no lone surrogates). A script is
  any `script` element, an `on*` attribute or a `javascript:` URL, inside
  `template` contents too; a data block inside `template` does not count;
- names `RTCPeerConnection`, `webkitRTCPeerConnection`,
  `mozRTCPeerConnection` or `RTCDataChannel` in script text, an `on*`
  attribute or a `javascript:` URL (`source_webrtc`, H21). The scan is
  case-sensitive and does not catch obfuscated names; pack review covers them;
- has `data-profile="email"` on `html` and breaks the source email form
  (L589): not exactly one `header[data-email]` followed at once by one
  `section[data-body]`, a header child other than `p[data-field]`, another
  `data-email`, `data-body` or `data-field` element, or a field holding
  `script`, `style`, `template` or `noscript` (`source_email_structure`); a
  field name outside the six (`source_email_field_unknown`); a repeated field
  (`source_email_field_repeated`); an absent or empty `from`, `to` or
  `subject` (`source_email_field_missing`); a value other than the subject
  that starts with a field label such as `To:` (`source_email_field_label`); or
  fields out of order (`source_email_field_order`). Zero-width characters
  (U+200B-U+200D, U+FEFF) are removed before the empty and label checks;
- has a literal colour (`source_color_literal`, below).

A literal colour is refused (`source_color_literal`, H16); brand colours map
to `--doc-accent`. The check covers stylesheets, `style` attributes,
CSS-valued SVG attributes (`filter`, `clip-path`, `mask`, `marker-*`,
`cursor`, `text-decoration`), and colour names in custom properties that a colour position reads
through `var()`. It also refuses, whatever their value: SVG paint attributes
(`fill`, `stroke`, `stop-color`, `flood-color`, `lighting-color`, `color`),
MathML `mathcolor` and `mathbackground`, legacy HTML colour attributes
(`bgcolor`; `text`, `link`, `vlink` and `alink` on `body`; `color` on `font`,
`basefont` and `hr`; `bordercolor` on `table`), and declarations or `@property` registrations of
`--doc-*` and `--chart-*`.

An SVG animation (`animate`, `animateMotion`, `animateTransform`, `set`) sets its
`attributeName` target as that attribute would, so the attribute rules apply
to it. An animation of a paint attribute or another colour-valued property
(a colour longhand such as `text-decoration-color`, or a shorthand that sets a
colour, such as `border`) is refused whatever its values, tokens included, like `fill="var(--chart-1)"`
(H10). A colour animation goes in CSS (`@keyframes` with tokens). An animation
of a CSS-valued SVG attribute has `to`, `from`, `by` and each `values` item
checked as a declaration of that attribute. The check compares
`attributeName` trimmed and in lower case. Colours that scripts set cannot be
checked statically; pack review covers them.

## Stamps and the headless check

The headless check catches script behaviour: requests, navigation and errors.
A source needs it only when it has a script, that is a `script` element (a
data block included), an `on*` attribute or a `javascript:` URL, or an SVG
animation element (`animate`, `animateMotion`, `animateTransform`, `set` or
`discard`), which changes the document over time. For any other source the
static checks are the whole check (H36): `static_source_stamp` returns its
stamp without a browser load, and `check_source_stamp` accepts it without a
stored stamp.

A source that needs the headless check gets its stamp only from the pack
build tool. The tool writes `source_checked_sha256` (the content hash it
checked) into the material metadata, and `check_source_stamp` refuses the
source without a stamp that matches its content (`source_unchecked`). The
stamp is a checksum that catches content changed after the check; it does not
prove the check ran. At run time, `frame-src 'none'` still blocks the network
whether or not the check ran.

API pack validation runs the static checks and `check_source_stamp` on every
source material and refuses with
`source_pack_material_source_invalid:<attempt>:<material>:<rule>`. It also
refuses a source whose `artifact_type` is not `html` (`source_artifact_type`)
and a source marked `ai_draft` (`source_ai_draft`). Every workspace write of a
source runs the static checks (`source_html_invalid:<rule>`). Pending (PR3):
the material converter and the generator stamp scriptless sources.

## Pack build checker

The pack build tool is
[check_source_html.py](../apps/api/scripts/check_source_html.py). It takes
materials directories or single source files and checks every material whose
metadata file has `content_mode: source_html_v1`. The static checks run first.
A source that passes them and needs no browser gets its stamp at once. Any
other source loads in headless Chromium through the Playwright of `apps/app`
([check-source-html.mjs](../apps/app/scripts/check-source-html.mjs)). Run
`npm ci` and `npx playwright install chromium` in `apps/app` first.

The tool loads each source as the app renders it: the app's `srcdoc` (CSP,
token stylesheet, and the bridge with its storage stand-ins) in a
`sandbox="allow-scripts"` frame. It adds a probe script after the bridge and
never sends `aiw:hello`, so the bridge challenge does not run. Each source
loads twice, once with each initial theme. The parent is a synthetic `https`
document that the tool serves, so relative URLs resolve against an app-like
origin. It has no `frame-src` header, so a navigation shows as a request. The
tool blocks every other request and records:

- `source_network`: a request that leaves the page, a load that the CSP blocks
  (other than `data:` and `blob:`), a WebSocket, or a frame navigation other
  than a fragment change;
- `source_script_error`: an uncaught error, an unhandled rejection or a page
  crash during a load and two theme changes (`aiw:theme` to the other theme,
  then back, with 0.25 seconds after each); a load that does not finish within
  10 seconds (the bridge load clock); or a load whose check does not finish
  within 15 seconds, for example a script that never yields.

Limits: the tool sees only errors in the first 0.5 seconds after load and
during the theme changes. It does not check colours that scripts set, and it
does not catch a request that a script makes only later or only after user
input. Pack review covers these.

The browser receives the bytes that the static checks read. A source that
passes gets the stamp of those bytes only when the file still holds them. A
source that fails loses its stamp. When the browser run fails, every source in
the run loses its stamp. Metadata files are replaced in one step. Run the
tool after each source edit.

## Text projection

The server never runs source scripts. Validation and `extract_source_text`
use one WHATWG-conformant HTML5 parse with scripting enabled (`justhtml`,
pinned), so they see the same tree a browser builds. `extract_source_text`
reads the static DOM and returns `source_text_v1`:

- `title`;
- `text`: the text of `body` in document order, with `script`, `style`,
  `template` and `noscript` content excluded, block elements separated by a
  blank line, and whitespace runs collapsed to one space. In a source email,
  each header field's text starts with its label (`From: `, `To: `, `Cc: `,
  `Bcc: `, `Date: `, `Subject: `); the stored HTML holds no labels;
- `data`: each data block as `{name, value}`.

A **data block** is `script[type="application/json"][data-source-data]`;
`data-source-data` names it, for example `regional-revenue`. Every figure that
a script draws or computes must also be in a data block or in static text.
Pack review checks this by reading; no tool can prove it.

`render_source_text` formats the projection as unescaped text: `# ` and the
title, the text, then each data block under `## ` and its name as a fenced
`json` block with one value per line (`indent=0`; the fence grows when the
JSON holds backticks). `render_source_markdown` is the same structure with
Markdown escaping. The format registry assigns `render_source_text` to
`read`, grep, shell snapshots, Moves evidence, scoring text, segments and
change previews, and `render_source_markdown` to submission Markdown and the
employer `content_markdown`. The Assistant `read` and the chat context
excerpt of the non-workspace Assistant return this text at any size, never the
stored HTML; `read` pages it like other long reads. The A/B runner's frozen
`read`, grep and shell see the same projection for the same stored revision. A
frozen `read` part can end at a different paragraph break than production's,
because the frozen result carries other fields and the byte budget counts them. Scoring access treats the `source_html_v1` marker
as `full`.

## Rendering

`SourceFrame` renders a source in an iframe. The file viewer source view
(`SourceView`) mounts it read-only, with no Save and no History, and draws the
Add to chat toolbar over the selection. `source-quote.ts` normalizes the quote
and hashes it the same way as the server.

- `sandbox="allow-scripts"`. No `allow-same-origin`, so the frame has an
  opaque origin and cannot read app cookies, storage or DOM. No
  `allow-forms`, `allow-popups`, `allow-top-navigation*` or `allow-modals`.
- `srcdoc` holds the stored body with three app additions inserted directly
  after the `meta[charset]`, in this order: a CSP `meta`, the theme token
  stylesheet, and the bridge script. A source whose server `profile` is `email`
  (L589) also gets the email profile stylesheet after the token stylesheet and
  the mail decorator after the bridge, in the same script element. The app does
  not read `data-profile` from the body. The decorator
  adds empty nodes whose words are generated content (DESIGN.md). The bridge
  script installs in-memory
  `localStorage` and `sessionStorage` stand-ins first, because storage access
  throws in an opaque origin. The stored body is not changed.
- CSP: `default-src 'none'; script-src 'unsafe-inline'; style-src
  'unsafe-inline'; img-src data:; font-src data:; form-action 'none';
  base-uri 'none'; webrtc 'block'`.
- Navigation: every response that `apps/app` serves carries the header
  `Content-Security-Policy: frame-src 'none'` (`next.config.ts`). It is set
  for all routes, not only the workspace, because client-side transitions
  keep the first document and its policy. The app's only other frame, the
  `srcdoc` preview in `artifact-preview.tsx`, is unaffected. A `srcdoc` frame
  still renders under it, but any navigation of the frame to a URL is blocked
  before the request leaves the browser. The header holds only `frame-src`,
  because a `srcdoc` frame inherits its parent's CSP and a strict
  `script-src` would also block source scripts. Embedding any frame that
  loads a URL would reopen source navigation to that origin, so it needs its
  own decision. Pending (PR3): end-to-end tests of navigation blocking.
- `html` gets `data-theme="light"` or `"dark"`. The token stylesheet defines
  the base `output_html_v1` tokens for both themes (H10), with the session's
  look when the brief has one ([Document looks](document-looks.md)). It also
  declares the app's `--font-sans`, so a source draws the same sans font as an
  output.
- The bridge sets `data-wide` on `html` while the page's `scrollWidth` is more
  than 1 px over its `clientWidth`, both read with the attribute off, and the
  document profile draws its scroll bars only then (L628). It measures in the next
  animation frame after a `ResizeObserver` change on `html` or `body`. When the
  attribute comes on, it hides `html`'s overflow for one layout, so WebKit draws
  the bars again with the profile's rule. It then puts back `html`'s inline
  style as it was (`cssText`) and restores the scroll position.

## Bridge (H6)

Messages use `postMessage`. The app accepts a message only when all hold:
`event.source` is the current frame's `contentWindow`; `event.origin` is
`"null"`; the message is an object of at most 20 KB with a known `type` and
only the fields below; and it is within the rate limit (30 messages per
second; more are dropped). Author scripts share the frame, so the app treats
every message as untrusted input.

Lifecycle, per frame load:

1. On the frame's `load` event the app creates a new random `nonce` and
   posts `aiw:hello` with it. The state is `waiting`.
2. In `waiting` the app accepts only `aiw:ready` carrying that nonce. It then
   sends `aiw:theme` and moves to `ready`.
3. In `ready` the app accepts the frame messages below. Each carries the
   nonce; a message with another nonce is dropped.
4. Two clocks share one retry count: `load` must arrive within 10 seconds of
   the frame being inserted or reset (so a source that hangs before `load`
   is also reset), and `aiw:ready` within 2 seconds of `load`. When either
   clock expires, the app resets `srcdoc` to the stored source. The count
   belongs to the frame and its source; an accepted `aiw:ready` does not
   clear it. After two failed resets it shows "This source didn’t open,
   please reload." with a Reload button, which rebuilds the frame and resets
   the count (H20). A body whose head prefix the renderer refuses shows that
   state at once.

In Chromium a blocked navigation lands on an error page with no bridge, so it
fails the challenge and is reset. WebKit cancels a blocked navigation, so the
source stays and its bridge keeps answering. In every engine, no request
leaves the browser. The app's own reloads answer the challenge.

| Direction | `type` | Fields |
| --- | --- | --- |
| App → frame | `aiw:hello` | `nonce` |
| Frame → app | `aiw:ready` | `nonce` |
| Frame → app | `aiw:selection` | `nonce`, `quote` (1–4,000 characters), `rect` (the selection's bounding box), `first_line` and `last_line` (from `getClientRects()`); each `{x, y, width, height}` as finite numbers in frame pixels |
| Frame → app | `aiw:selection-cleared` | `nonce` |
| Frame → app | `aiw:error` | `nonce`, `kind` (`runtime`, `promise`, `resource`, `blank`); at most 12 per load. The app accepts only `kind` and a count, never error text, which could contain candidate input |
| App → frame | `aiw:theme` | `theme` (`light` or `dark`) |

- `SourceFrame` clips `rect`, `first_line` and `last_line` to the frame's
  visible area and reports no selection when nothing remains.
- A scroll or resize outside the frame keeps the selection. `SourceView`
  places the toolbar again from the frame's current rect, and hides it while
  the selection is out of view.
- A new load or a new source body clears the selection. The bridge sends
  `aiw:selection-cleared` for a selection over 4,000 characters or 20 KB and
  sends the selection again after a frame scroll or resize.
- The app sends `aiw:theme` after every `aiw:ready` and on every theme
  change, including when a hidden `Activity` shows again. Source scripts may
  listen for it and redraw.

## Source context items

Add to chat on a source creates a context item with
`source_kind: "artifact_revision"` and one quote segment
`{quote, quote_sha256}` in place of the `text_node_id` and UTF-16 offsets
that other formats use. The quote segment is its own model,
`CandidateWorkspaceContextQuoteSegment`, beside the text-node
`CandidateWorkspaceContextSegment` in the `ContextSegment` union. It is
accepted only for `source_html_v1` revisions.

- The server normalizes the quote (NFC, whitespace runs to one space, trim)
  and checks `quote_sha256` against it. The request quote holds 1–4,000
  characters. The item holds exactly one quote segment; a quote segment on
  another format, or a `text_node_id` segment on a source, returns
  `candidate_workspace_context_range_invalid`.
- The stored segment is `{quote, quote_sha256, quote_verified}` with the
  normalized quote. The server derives `quote_verified` once, when the item
  is created; the request cannot set it. Candidate API responses and
  candidate event reads leave it out (H16); staff event reads keep it (H35).
- `quote_verified` is true when the normalized quote occurs in the
  normalized projection text or in a string value of a data block. A
  script-rendered value, such as `$1,234` drawn from `1234`, is not
  verified. The item is still accepted.
- The context item and its `context_added_to_chat` event carry
  `quote_verified`. The Assistant prompt adds one line after an
  unverified quote: "This text was not found in the source's static text."
  The product has no reviewer view of Add-to-chat quotes yet; the marker
  "Not found in the source text" is built with the next one (H35).
- A quote that occurs more than once is valid; the item carries no position.
- A retention purge sets `quote` to null in every context item of the
  session (pending, removed and consumed) and keeps `quote_sha256` and
  `quote_verified`. The purge proof counts these items in
  `context_quotes_purged` ([retention and exports](retention-and-exports.md)).

The chip label uses the source title, or the file title and revision when the
title is empty. The prompt names the source path and quotes the selection in
the `<<selected_text>>` fence. A session with a visible source gets one source
contract block in the Assistant prompt (`source_contract` in
[assistant_policy.yaml](../apps/api/app/policies/assistant_policy.yaml)):
sources are read-only, `read` and grep return their text and data blocks, a
quote arrives in that fence, and an unverified quote is text the user
supplied. Artifact entries of sources in the visible workspace manifest carry
`content_mode: source_html_v1`.
