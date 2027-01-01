# UI contract

Status: canonical | Last verified: 2027-01-01

## 0. Sources and precedence

Product requirements are in [spec.md](spec.md). This file contains the adopted
visual and interaction rules.

Precedence is: approved screen specification and product requirements → this
contract → tokens → primitive reference → shadcn defaults. Extend an existing
primitive's variant when defaults disagree; do not fork it or bypass the shared
contract. A new screen, visual direction, or token requires an explicit product
or design decision. Historical mockups and rollout notes are not required to
implement the current contract.

## 1. Surfaces and registers

The interface uses restrained color, compact controls, and clear typography.
Consoles support scanning; reports support reading.

| Surface | Layout |
| --- | --- |
| Candidate feedback and employer reports | Centered editorial document with narrative sections and evidence-linked scores. |
| Candidate Workspace | Task, conversation, files, and an optional file preview as peer panels. |

Candidate and employer reports share evidence language. Employer reports add
only the authorized reviewer layer.

### Workroom and document registers

The default workroom register uses Pine warm paper. Document surfaces use
`data-register="candidate"` on a layout ancestor for warmer paper, larger radii,
and heavier headings. It applies to candidate documents and employer reading
surfaces, not scanning consoles. Pine accent (except in the portal register),
status semantics, spacing, density rules, and AI-surface rules do not vary by
register. All registers support light and dark
themes. System preference is the default with a manual override. Candidate
assessment surfaces expose the sun/moon control only in the active workspace top
bar; entry, feedback, completion, and error surfaces use the resolved theme
without that control.

### Portal register (WS23)

The scenario catalogue lists the skills each task measures. The employer
dashboard shows scored people independently of overall scores. It omits
unmeasured skill rows and Deliverable Quality bands. An empty date range
keeps the skills of the selected scenario. A skill subset has no weekly
overall score columns. Adaptive Flexibility
remains a label on two-task reports.

- Content sections have no card border and are separated by a 1 px top rule.
  Sign-in cards, dialogs and the scenario detail side panel keep the card
  border and radius.
- The pressed segmented-control option uses the card fill and a 1.5 px inset
  ring in label color.
- Split bars are 5 px on a 1 px border-colored rule, with the leading bar in
  `chart-bar` and the rest in `border-strong`. The Completed batches and the
  Status rows use them, each with its share. Status shares are of links issued,
  and that total closes the list.
- The stat strip has top and bottom rules and no fill.
- The dashboard rows share one column edge: 2 to 3 above the stat strip and
  3 to 2 below it. Status rows stretch to at most two Breakdown rows.
- The Daily chart has four or five gridlines at round whole numbers, evenly
  spaced date labels with the last day always labelled, and the highest day
  marked with its value. On a narrow chart the label before the last one is
  dropped. The pointer or the arrow keys select a day and show both its
  counts. On a chart under 500 px wide the counts sit at the edge away from
  the day.
- Usage charts label their scale: gridlines are quarters of the maximum, or
  halves when a quarter would print rounded, or the maximum alone when a half
  would too. Each category chart prints its own maximum and its share of the
  selected metric; a category without a value prints no maximum. A spend maximum
  below one cent prints "<$0.01".
- A share above zero but below 1 percent prints "<1%".
- Tables that share a page have fixed column widths, so their columns line up.
  A table alone on its page, such as Team, sizes its columns to its content.
  Long names wrap inside the column. An email can break before the "@" and
  after a hyphen; a part that is still too long breaks inside.
- Row actions use the neutral button. Accent text stays on the section action.
- The Employees section accepts a dropped CSV anywhere. The dashed button in
  its heading row shows the drop target. A drop of several files or of another
  file type is refused with a message.

Categorical charts use `chart-cat-1` to `chart-cat-5` in fixed order; colour
follows the series, never its rank, and any further series uses
`chart-cat-other`. Each adjacent pair passes the dataviz palette validator
(CVD ΔE ≥ 8, normal-vision ΔE ≥ 15) and 3:1 against canvas and card in its
theme. Non-adjacent pairs can be close, so a legend and a per-day tooltip
always name each series.

### Public scenario library

The public scenario library (`/tryout` on the shared app host,
`apps/app/components/tryout-library/`) adds three things to this contract.
They apply to that page only.

- Display type: the page title, the featured title and the sheet title use a
  system serif stack (Iowan Old Style, Palatino, Georgia). The page loads no
  font file for it. Other text uses the candidate register fonts.
- Illustration: each scenario has a flat illustration, drawn as inline SVG at
  render time from code in `art/`. The illustration keeps its own palette and
  makes no network request. The featured card stays dark fir green in both
  themes, because its fir wedge is part of the picture. Page chrome reads the
  theme tokens.
- Ambient motion: a load sequence (cards rise, scene layers rise by depth, the
  sun rises, city windows light in turn), slow ambient loops (drifting clouds
  and mist, a tram, a sailboat, birds, glints), pointer parallax, a hover lift
  and a morph from the card picture into the sheet picture and back (a view
  transition: the picture changes to the other crop on the first frame, with
  no cross-fade, while its box moves and grows or shrinks). These use the
  page's own durations and an ease-out curve with no overshoot. With reduced
  motion the page is still: no animation and no transition.

The illustration code sets CSS custom properties for depth and stagger through
`style`; that is its only inline styling. The preview sheet is a native modal
`<dialog>`, so the view transition can morph the picture into the top layer.
Esc closes it and focus goes back to the card. A click on the backdrop also
closes it: an `onClick` on the `<dialog>` element, a pointer-only shortcut
beside Esc and Close, kept as a recorded exception to react-doctor's
`no-noninteractive-element-interactions` rule. The cards use the shared
`Button` primitive and `library.css` resets its layout classes on purpose, so
a change to the primitive's base classes needs a look at this page. **Begin** is a plain link to
`/tryout/<key>`: a visit creates the participant, so nothing prefetches it.
All page text is in `content.ts`.

## 2. Hard constraints

### Visual rules

- Solid backgrounds; no gradients, text gradients, glass effects, or decorative
  blur. A subtle radial highlight on a hero illustration requires explicit
  approval; modal backdrops use their specified treatment.
- No emoji as UI. Use meaningful Lucide or shared SVG icons. User-authored
  content can contain emoji. Do not place a decorative icon beside every label.
- No left-accent-border cards. Use a tint or badge for status. Diff-line markers
  are evidence annotations, not decorative card accents.
- No oversized radii on dense UI or shadows on buttons. Use token radii and
  named shadow levels (candidate radius tokens: `registers.candidate.radius`). The candidate report's
  wrapping section links are an approved pill exception; they have no false
  active state. The minimized feedback chat is the other one (L787). The workspace's change receipts carry the soft
  shadow (L609).
- No invented colors, abstract AI-generated hero shapes, or sections added just
  to fill space.

### Code rules

- Feature code composes [shared UI primitives](apps/app/components/ui), not new
  ad-hoc buttons, inputs, or cards. Add missing variants in place.
- No inline style objects in feature code. Tailwind classes read bridged tokens;
  inline styling is restricted to UI primitives, the typed reference, and the
  unsupported-browser card (§9).
- Use flex/grid with `gap`, not sibling margins, for related layout.
- Use responsive classes such as `hidden md:block`, not the native `hidden`
  attribute for responsive gating.

## 3. Layout, type, and motion

Tokens own exact values; do not copy a second palette or type scale into a
feature. Motion uses token durations and easing only: no spring, bounce or
overshoot; one moving element per state change; every transition has a
reduced-motion presentation.

Use tints instead of large solid status fills. Changing numbers can tween and
new rows can fade with a 4 px movement; respect reduced motion. Resizable-panel
proportions use percentage strings: numeric sizes in the installed panel API
mean pixels.

## 4. Components and states

### Buttons, badges, and cards

The pill utility in `apps/app/app/corners.css` sets pill geometry from its
inputs: `--pill-py`, `--pill-px`, `--pill-h` and `--pill-out`. Each pill
control also keeps plain `rounded-full`, padding and gap classes as the
fallback. Do not hand-pad a pill control beyond that fallback: change its
spacing through the inputs.

Icon-only circles do not take the utility. Pill labels, such as the title-row
**Read only** label, do not take it yet.

Badges use the shared semantic tones: success, accent, ruby, warn, navy, and
rare magenta for anchor cases. Use no more than three badges per row; additional
structured information belongs in a column. Cards use the current register's
radius, border, and shadow. Do not nest cards; use a divider or tinted section.

### Inputs and tables

Inputs use shared dimensions, token control borders, and the §5 focus ring.
Labels sit above the control. Helper text is allowed only under the copy rule in
section 7.

Tables use aligned headers, token typography, right-aligned tabular numbers,
and left-aligned text and badges. Hover changes the background tint, not a
border that shifts layout. Matrices retain their keyboard grid behavior.

### Error pages

Rules: `apps/app/lib/error-page-copy.ts`, `apps/app/lib/error-page-html.ts`, `apps/app/__tests__/app/not-found-page.test.tsx`.

### Transfer study exit

The time-up dialog and submitted footer for a transfer study exit both use **Continue** to open the session’s `/feedback` page. Both arms see the same four-scene Recovery Day film above the centered self-assessment card. Fit the film and Save on a 1280 × 720 screen. A failed film load leaves the form usable. Omit the film on a rating read error. Its question is the page heading. After Save, keep the film above the scoring status while the grade is pending. Replace both with **Overall score**, the Task 2 grade out of five and a primary **Continue to survey** link. The link requires an explicit click. At the polling limit or on permanent failure, show the status and link without a grade. Omit the scoring steps, report, feedback reaction and chat.

### Moves report

Wait films are local, script-free SVGs with a 608 × 342 frame and no external references. Scope names to `wf-`. Pause motion under `wf-paused` and show the first frame under reduced motion. The study exit film contains no text, scores, judgments or answer cues.

Rules: `apps/app/components/candidate/steps-report.tsx`, `apps/app/__tests__/components/candidate/steps-report-parts.test.tsx`, `apps/app/__tests__/components/candidate/wait-film.test.tsx`.

- The bonus reminder is a block of its own under the score box. Only a run that
  pays a bonus shows it, and the score box is the same without it.
- Each dimension card shows its level as an `N/5` chip. The five drawn steps
  beside the chip repeat it and are hidden from screen readers.
- When one card's written feedback fails, that card keeps its heading and level
  and shows the error in place of both columns. When every card fails, only the
  summary box shows the error.

### Feedback chat window

Rules: `apps/app/components/candidate/feedback-chat.tsx`, `apps/app/__tests__/components/candidate/feedback-chat-minimize.test.tsx`, `apps/app/tests/feedback-wait-and-chat.e2e.ts`.

- Above 1160 px the chat is a window in the page's bottom right corner, open
  when the report loads. The report stays centred and keeps its place while the
  chat is open, minimized or ended, and the window covers no card (L787).
- The person can minimize the window to a pill with the chat's title. A red dot
  marks a reply that ended while the chat was minimized. The draft stays. The
  chat opens again where the person was reading, or at its end when a reply
  ended meanwhile. A talk button or a failed send opens the window again.
- At 1160 px and below the chat sits in the report, before the reflection, with
  no minimize control.
- Begin Task 2 never waits on the chat. The chat and the talk buttons (the
  **Let’s talk about this** button on each dimension card) go away once Task 2
  launches.
- On a single sitting the usefulness question and its Submit stay under the
  report. Submit closes the chat: the chat and the talk buttons go away, and
  the end screen follows (L576).

## 5. Interaction conventions

- Every action has a keyboard equivalent. Shortcut tooltips use `⌘`, `⌥`, and
  `⇧` where appropriate.
- Esc closes the active overlay. Workspace file closing applies only when no
  modal owns Esc. Never discard a dirty draft through an implicit close. The
  Task 1 workspace tour is the exception: it has no Skip control, Esc does not
  end it, and it ends only when the candidate finishes its last step (L749) or
  when the server's tour limit ends it. A reload during it shows it again, and
  while it runs nothing that would remove it or its anchor is in reach (L751).
- Focus rings stay visible: 2 px Pine with a 2 px offset. Removing an outline
  requires an equivalent replacement.
- Async controls expose pending and failed states. A failed request must not
  look like a successful transition or disappear without an actionable error.

## 6. Accessibility floor

- Body contrast is at least 4.5:1; large text and UI affordances at least 3:1.
- Interactive elements use native buttons/links or appropriate roles and
  keyboard focus. Icon-only controls need accessible names.
- Status carries a label or icon as well as color.
- Dynamic agreement updates, drift alerts, and AI suggestion arrivals use
  polite live announcements. Animated labels have a stable screen-reader name
  and a reduced-motion presentation.

## 7. Data and copy

Use one self-explanatory heading or label. Do not add subtitles, helper text,
section descriptions, or calls to action unless requested or needed to prevent
misunderstanding or error. Do not restate a heading. Existing approved dimension
subtitles, assessment introduction, and reflection lead lines are explicit
exceptions, not permission to add similar copy elsewhere.

Copy is declarative and calm. Reviewer copy addresses the reviewer; system copy
states system behavior. Use a specific, actionable error rather than an alarmist
label. A refusal or error message on the candidate surface gives a reason and an
action, two sentences at most (L198). AI suggestions remain suggestions, not
claims of certainty.

Expert calibration and reviewer tools can use κ, Δ, and σ. Candidate and employer
documents use plain-language statistic labels with precise values. Do not invent
agreement bands while their thresholds remain undecided. Numbers use tabular
figures. The collaborator is always **AI Assistant**; the workspace is
**Candidate Workspace**, and assessment stages are **Task 1 / Task 2**.

Consent and AI-use-policy text remain verbatim. Never display model confidence,
including confidence language embedded in backend-authored rationale. Candidate
feedback shows writer output and verified quotes, never a judge's reason
verbatim. The moves report (including the
summary box) and the feedback chat render all model text after bidi-control
characters are removed. They withhold no text by word list; the writer prompt
keeps verdict and confidence language out (L176).

## 8. AI surfaces

Suggestions identify their basis and link to evidence. Use the shared Pine tint
to distinguish AI-authored material from human-authored material. Use the shared
Sparkle SVG when needed, never a sparkles emoji.

### Conversation and composer

The [workspace](apps/app/components/candidate/cowork/cowork-workspace.tsx) has one
neutral composer, without Ask/Request change modes. Requests, clarification,
failures, and AI change cards stay in the center conversation. The assistant
writes each change in the turn that makes it; there is no Apply or Discard step.
Read/search and isolated computation cannot change live artifacts.
A grouped read has one progress step. It names only visible files. The finished
label describes the request because individual reads can fail. A refused
change shows the same failure suffix as a failed tool call, even when the
Assistant can try again.

The composer sits at the bottom of the chat card from the first paint, also
while the chat is empty, so nothing moves on the first send (L764). Its
placeholder is **Ask AI Assistant**; an open Assistant free-text question
replaces it with the question text. The empty chat has no assistant row, no
greeting and no prompt suggestions beyond the two-minute starting hint, which
opens above the composer. Opening or closing the hint does not move the
composer or, where the browser supports CSS subgrid, the task email
notification.

Typed clarification questions have two or three compact answer actions only
while unresolved. The chosen answer persists as a conversation receipt. Ordinary
messages do not acquire generic answer buttons.

When the Assistant would overwrite an edit the participant saved after
sending the request, the turn preserves the edit. The Assistant asks
which version to keep. A pre-existing fixed refusal for the turn still
takes precedence. A selection from History may restore earlier wording
within the selected element.

For a generic deck or output refusal that leaves files unchanged, the
chat message is “The assistant’s change couldn’t be saved. Your files are unchanged. Ask again.”
The editor keeps its own generic message in the tables below.

### AI change card

Do not add a separate panel, Before/After comparison, “Proposed changes” label,
approval copy, or conversation-top review banner. The card never moves into a
modal or right rail. Candidate Work Save is separate.

### Files, editing, and selection

The Files & activity navigator contains Progress, Outputs, and Sources. Hide
Progress until the assistant writes a change, then show one completed row per
AI change using its summary and durable identity. Old pending, discarded, stale,
or failed sets do not add rows. Do not add a fixed checklist or Planning row.

A file row in Outputs, Sources and Unclassified files shows the type icon and
the file name only, on one line. A name wider than the panel is cut in the
middle: the start, an ellipsis, then the last word with its extension. When the
name has no space, or its last word is longer than 20 characters, the kept end
is the last 12 characters. Spaces and hyphens before the ellipsis are removed.
The cut follows the panel width, and the full name shows on hover (L741).

Non-deck HTML uses the sandboxed renderer; Markdown never enables raw HTML.

Document table cells keep their words whole, except in History's Before and
After panes, where they wrap anywhere so a table fits its pane. In a source, a
table wider than its pane scrolls sideways in its own box, with a drawn scroll
bar and a tab stop, and the text around it stays in place. In a document Output, a wider
table scrolls the page sideways, and the page shows its scroll bar.

An open file has one title row and no second bar: Close, the file name, then at
the right the file's controls and its status (L787). An output that can be
edited shows its save status with the revision. A source, and an output that
cannot be edited, also a deck or HTML output, show **Read only**. After
submission each file shows **Submitted · read only**. An output then has the
**History** switch; a source has no History. History is the only other
view of an output, so the document's own view has no label. A press opens
History, the icon turns to a cross, and the next press goes back; an unsaved
draft stays. A failed save, such as the one before a pause, leaves History,
because its error and **Retry Save** are in the editor. When the pane is too
narrow for the row, the name shortens first and then the controls take a second
line. In the Files list, the open file's row carries a tint.

A deck's open view is its editor and exposes **Add to chat**. The file type label reads **Deck**.
The **Notes** toggle sits in the title row, left of the status; the notes text shows under the filmstrip. There is no **Expand** control.
A slide whose text is larger than its 960 × 540 frame scrolls inside the frame. This is interim; the owner decides the final shape.
The **Add to chat** toolbar follows that scroll and hides when the selection leaves the slide.
Cancel keeps the current slide.

Add to chat on a deck element with unsaved changes saves the deck first, so the chip
names the new revision. Send with unsaved deck changes saves them before the message
goes out; a Send during a running save waits for that save. While the save runs, the
composer shows **Saving revision…** and Send is disabled. A failed save holds the
message and its chips, gives the message back to the composer, and shows the reason
in the Save row or the conflict view. A refused deck save shows its rule's message,
never the rule code (L198):

| Rule | Message |
| --- | --- |
| `charset` | The deck must stay in UTF-8. Cancel the change and try again. |
| `color_token` | The deck color must be a plain color code, such as #1f6f5c. Cancel the change and try again. |
| `content_model` | This change puts an element where the deck doesn’t allow it. |
| `control_character` | This change contains hidden control characters. Delete the pasted text and type it instead. |
| `css_attr` | This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again. |
| `css_content` | This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again. |
| `css_counter` | This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again. |
| `css_declaration` | This change adds a style the deck can’t read. |
| `css_display_none` | This change hides text on the slide. Cancel the change and try again. |
| `css_font_size_zero` | This change shrinks text to zero size. Cancel the change and try again. |
| `css_off_canvas` | This change moves text off the slide. Cancel the change and try again. |
| `css_same_color` | This change makes text the same color as its background. Cancel the change and try again. |
| `css_visibility_hidden` | This change hides text on the slide. Cancel the change and try again. |
| `css_zero_size` | This change shrinks text to zero size. Cancel the change and try again. |
| `deck_root` | The deck’s frame is missing. Cancel the change and try again. |
| `deck_version` | This deck’s version isn’t one the editor can save. |
| `document_siblings` | This change adds content outside the deck. |
| `document_structure` | This change breaks the deck’s page structure. Cancel the change and try again. |
| `duplicate_attribute` | An element in this change repeats a setting. |
| `duplicate_id` | Two elements in this change share the same id. |
| `element_placement` | This change places text outside a text element. |
| `element_scope` | The assistant’s change edits text outside the part you selected. Ask again about that part only. |
| `event_attribute` | This change adds a script trigger, which the deck doesn’t allow. |
| `expected_text` | The text you edited no longer matches the saved deck. Cancel the change, then edit it again. |
| `external_source` | This change loads an external file, which the deck doesn’t allow. |
| `file_size` | The deck is larger than the allowed size of 32 KB. Shorten the text. |
| `font_style` | This change sets a font the deck’s controls don’t offer. Use the font controls. |
| `forbidden_attribute` | This change adds a setting the deck doesn’t allow. |
| `forbidden_element` | This change adds an element the deck doesn’t allow. |
| `head_structure` | This change alters the deck’s header. Cancel the change and try again. |
| `html_input` | This change contains characters the deck can’t store. Delete the pasted text and type it instead. |
| `inline_markup` | This change adds formatting other than bold, italic, links and line breaks. |
| `insert_anchor` | A new paragraph or list item can only follow an existing one. Cancel the change and add it after one. |
| `invalid_id` | An element in this change has an id the deck doesn’t allow. |
| `last_list_item` | A list needs at least one item. Edit the item instead of deleting it. |
| `link_href` | A link must use http, https or mailto. |
| `missing_id` | An element in this change has no id. |
| `missing_target` | The element you changed is no longer in the deck. Cancel the change and try again. |
| `nested_anchor` | This change puts a link inside another link. Cancel the change and try again. |
| `notes_count` | A slide can have only one notes block. |
| `notes_marker` | This change adds a notes block the deck doesn’t recognize. |
| `notes_visibility` | Notes must stay hidden on the slide. |
| `op_count` | This change is too large to save at once. Save in smaller steps. |
| `op_shape` | This change couldn’t be read. Cancel the change and try again. |
| `root_tokens` | The deck’s font tokens are missing. Cancel the change and try again. |
| `sibling_target` | Only list items and paragraphs can be added or deleted. |
| `slide_aspect_ratio` | The slide size setting is missing. Cancel the change and try again. |
| `slide_layout` | This change gives a slide a layout the deck doesn’t have. |
| `slide_sequence` | The slides are out of order. Cancel the change and try again. |
| `slide_structure` | This change breaks a slide’s structure. Cancel the change and try again. |
| `source_repaired` | The browser repaired this change’s markup, so it can’t be saved as written. Cancel the change and try again. |
| `structural_id` | This change gives an id to a container element. |
| `style_count` | The deck must have exactly one style block. |
| `style_on_non_text` | Font settings are allowed only on text elements. |
| `stylesheet_template` | This change alters the deck’s styles, which must match its template. Cancel the change and try again. |
| `text_target` | Text and font changes apply only to text elements. |
| `undeclared_token` | This change uses a font setting the deck doesn’t define. |
| `unsafe_css` | This change adds a style the deck doesn’t allow. |
| `utf8` | This change contains characters the deck can’t store. |
| Any other rule | This change can’t be saved. Cancel it and try again. |

An `output_html_v1` email whose From is named `[You]` shows the sender line as
**me**, with a person icon in the avatar. A click on that line starts no edit,
and the stored From does not change. A From typed to `[You]` shows as typed,
with its initials, until its edit ends (L742).

While an `output_html_v1` email is edited, an empty Cc or Bcc row shows; its
read-only views and History hide it. Outside History, an empty field of an email, document or deck
output shows no mark. It keeps its row and one line of height (L586). Output
text shows no box, neither under the pointer nor on the element in edit: the
caret alone shows where the text goes. An edit begun from the keyboard (Tab
between table cells, Escape from the toolbar) outlines the element in edit with
the focus ring; a click or the tour's edit step shows the caret alone. Enter,
Backspace, Undo, Redo and the toolbar's actions keep the mark of the edit they
continue. The element a refused save names keeps its outline.
In a document or email output, a click in the page area off every text element
puts the caret at the end of the nearest text line; under the body, at the end
of the body. In an email, the subject and the body lines count, and a click in
the header (the avatar, the sender line, the labels, the date) starts no edit
(L743). A refused output save or Assistant change shows the message
for its rule. Only rules a candidate can trigger by typing, pasting, a toolbar
action, a save beside a parallel revision or a scoped Assistant request have
their own message:

| Rule | Message |
| --- | --- |
| `chart_size` | A chart holds at most 6 series and 100 rows. Remove a column or a row. |
| `chart_value` | A chart cell holds a number, such as 1.2 or $1,250. Edit the cell and try again. |
| `control_character` | This change contains hidden control characters. Delete the pasted text and type it instead. |
| `element_scope` | The assistant’s change edits text outside the part you selected. Ask again about that part only. |
| `expected_text` | The text you edited no longer matches the saved file. Cancel the change, then edit it again. |
| `file_size` | The file is larger than the allowed size of 1 MB. Shorten the text. |
| `last_list_item` | A list needs at least one item. Edit the item instead of deleting it. |
| `last_row` | A table needs at least one row. Edit the row instead of deleting it. |
| `op_count` | This change is too large to save at once. Save in smaller steps. |
| `row_cells` | A new row needs one cell for each column. Cancel the change and try again. |
| `unknown_element` | The part you changed is no longer in the file. Cancel the change and try again. |
| Any other rule | This change can’t be saved. Cancel it and try again. |

`--doc-fg`, `--doc-muted` and `--doc-accent` reach at least 5.4:1 on `--doc-bg`
and `--doc-surface`, and `--doc-on-accent` reaches 7.9:1 on `--doc-accent-fill`,
in both themes (WCAG AA).

### Panels and deliverables

A deliverable slot whose linked file has the slot's name shows one line: the
file icon and the name. A slot linked to a file with another name shows the
label and, under it, the file; an unlinked slot shows the label (L743).
The submit confirmation also shows a matching name once. When the names
differ, it shows the label and file name separated by an em dash.

For a deck, the file pane opens at half the workspace width.
The candidate drags the handles for more space. Separators use the shared
accessible primitive and do not emit evaluation telemetry.

**Submit** is 36 px tall with a 10 px radius. It is terminal and never gated on
content, but it needs every slot linked. Do not add readiness counters, content
advice, uploads, or arbitrary file pickers.

### Workspace tour

The first-task tour appears only for a fresh session with no candidate messages
or candidate-touched outputs, determined from revision provenance. A local seen
flag is written when the candidate finishes the last step; clearing site data
can show it again only while the session is still fresh. Resumed work must not
trigger it. A reload during the tour shows it again from the first step (L751).

The tour ends only at its last step or at the server's tour limit (L751). While
it runs, the Files toggle is disabled and no separator collapses Files, the
open file's close button and its **History** switch are disabled on the open and
edit steps, and the composer, the deliverable links, and Submit are inert. The
open step has no Next: when the spotlighted row opens the file, by pointer or keyboard, the
tour moves on to the edit step by itself once the file is on screen, and a
Retry that opens it moves on the same way (L775). A session without direct
edit has no edit step, so the open step shows Next on the open file instead.
The edit step holds
Next until the candidate's first edit. While it holds, a second line under the
step text reads "Type in the file to continue.", and a press anywhere in the
popup, the held Next included, puts the caret at the end of the file body
(L773). A file open from the
brief or the Files list does nothing on a do-it step except the spotlighted
row. When the tour leaves its do-it steps (Next on the edit step, or the tour
limit), it discards its typing and closes the file it opened, so the task
starts with no file open. Only when the tour's output was already open before
the tour does that file stay open, on its saved content.

Missing artifacts omit those steps. A failed file open offers Retry, or Next to
pass over the steps that need the file. The first step reads "Read the task
here." The last
step spotlights the Deliverables list and Submit together, on one anchor: it
asks for a link per deliverable when selection is needed, and otherwise names
the list and asks to submit before the timer runs out.

### Task email

When the brief's primary source is an email, a fresh session shows a
notification from its sender in the empty chat: sender, time, subject, first
body line, and **Open email** (L764). It sits in the middle of the free space
above the composer, in the composer's column, measured as if the starting hint
were closed, so neither its arrival nor the hint opening or closing moves it.
On a short chat it moves up to stay clear of the hint. A browser without CSS
subgrid (Chrome and Edge before 117) keeps the plain column layout, where the
notification moves with the hint. It arrives after the tour ends and does not
arrive while the timer pause page shows. A click turns it into the email, drawn by the file
pane's source view, which fills the free space above the hint and the composer,
and records the same open as the brief link. The email in the chat has no
**Read only** label; the file pane keeps that label for every source,
the email included. The email's redirect button opens it in the file pane and
clears the chat. The first message takes the notification or the email out of
the chat at once, with no motion, and records no open; no email row stays in
the thread. The email stays in Sources and the brief link. An open from the
brief or the Files list ends the flow too. The flow never shows on a read-only
workspace, for a primary source that is not an email, or after a message, a
worked output, or an open (a local flag, like the tour's seen flag).

### Timer pause

A pause button (pause icon, label "Pause timer") sits beside the top-bar timer.
It shows only while a server deadline runs and the workspace can change. It is
disabled during an assistant turn, a save, a dictation that records or
transcribes, a submit, and a pause or resume that runs. While a pause runs,
"Pausing…" shows beside it and Submit is disabled. A pause saves the open
draft first and stops the timer only when that save succeeds; a failed save
keeps the timer running and the file pane shows its own error. While paused, a
page of its own covers the whole workspace: the brand at the top left, the pause
mark, "Paused", the time left in large mono digits labelled "Time left", the
line "The timer is stopped. Your work is saved.", and a primary Resume button.
The server owns the clock: the page shows the server's time left and does not
count down, and after Resume the top bar counts down from the new deadline. The
workspace stays mounted under the page and inert, so typed text and unsaved
drafts remain. The workspace's dialogs and the tour do not show over the page;
a dialog that was open shows again after Resume. A reload while paused opens on
the paused page. When another tab paused the timer, the server refuses a chat
send, a file save or restore, a file view record, a chat-context change, a
deliverable link, a submit, and a pause; each of these re-reads the state and
shows the page, not an error. A dictation upload refused this way re-reads too,
and the composer keeps its dictation error for after Resume, because the
recording is lost. The pause is platform-wide, with no flag or setting.

## 9. Assessment entry and reflection

Rules: `apps/app/app/(candidate)/session/[id]/launch/page.tsx`, `apps/app/__tests__/components/unsupported-browser-notice.test.tsx`, `apps/app/__tests__/components/candidate/session-reflection-view.test.tsx`, `apps/app/tests/between-task-gate.e2e.ts`.

## 10. Change verification

UI work follows [AGENTS.md](AGENTS.md). Inspect the owning contract and shared
primitives, and present substantive wording or design options for selection. Verify layout, panel resizing, keyboard
interaction, and before/after visuals in a visible headed browser; component
tests and panel mocks do not replace that check. Update this contract when an
approved change alters its rules; do not append a release-history paragraph.
