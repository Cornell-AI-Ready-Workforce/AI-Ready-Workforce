# UI contract

Status: canonical | Last verified: 2026-12-02 (L734: an empty chat shows the assistant row over the composer in the middle of the chat card, placeholder How can I help? until the first item, the centred state also shows while the workspace loads, with the top strips over the card as one stack, the starting hint keeps its space under that composer, and the first send shows the bottom layout at once, then fades the row out, moves the composer to the bottom and fades the thread in with Web Animations; workspace motion: one shared moving background in segmented tabs, collapsible panels animate height and opacity at 180 ms, all instant under reduced motion; pill controls take the shared `pill` utility: concentric start icon, text-end compensation, real half-height radius, optical gap; no partner name in the tree: the wait film list names films, the server maps a stored scenario slug to a film through `AIW_WAIT_FILM_ALIASES`, and the retired named accent comes from `AIW_LEGACY_DOCUMENT_ACCENT`; dictation recovery and blocked microphone description; L711-L713: a scenario with a wait film shows it in the wait card under the stepper, with a pause button; `acme-hr`, `acme-finance` and `recovery-day-v3` have one; L706: a picked source row has the accent tint and a left accent bar, the keyboard cursor is an accent ring shown only after an arrow key, and no row says Attached earlier; a bar chart label wraps onto two lines in a column up to 45% of the chart width; L697-L698: a `document_v1` file is read-only in Preview and History, with no Save row and no Restore, and the `document_v1` editor is removed; the tour's edit step puts the caret at the end of an output page's body, and Esc in the page ends the tour; L642: the time-up dialog centers its text and action; L635: Cancel with unsaved edits asks first in every workspace editor, title Discard unsaved changes?, Keep editing and Discard, no body line; make e2e ends with a WebKit step for the journeys tagged cross-browser; Output editor: a paste scrolls its caret into view, Tab moves between table cells only with a collapsed caret and scrolls to it, Alt+F10 focuses the selection toolbar on an editable page, Escape returns to the page; Save row: Save comes before Cancel in focus order, Cancel stays left on screen, a Save that cannot save stays a Tab stop and does nothing when pressed; owner 12 Nov: a long unbroken string in the chat thread, the feedback drawer or a report card's feedback line breaks inside itself and stays in its column; L628: a document page wider than its pane keeps its scroll bars drawn, History's Before and After panes keep the old cell wrap; L626: document table cells keep each word whole; L624: a document Output takes the house style as a document Source does, unless its stored HTML declares a colour or background; L621, L623: a look's optional house style draws accent section headings, accent header rows, alternate rows and workbook cell highlights on source documents and source workbooks; one named scoring protocol: any stored protocol other than steps_v1, or none, is retired; L616: no grace state, the time-up dialog opens after a running poll only; L614-L615: time notice line at 5:00 and 1:00, time-up dialog; L609 QA: candidate register tokens reach the theme bridge on :root, resume view on the paper sheet, tour spotlight follows a floating card; L609: candidate fonts, paper-sheet launch page, soft-card workspace panes, two-row composer, segmented Output tabs, sentence-case section labels; email profile draws the page and body type in the platform font, stored source emails keep their type; transient score-wait reads keep the self-assessment form; L605: every Output, stored ones included, takes the document profile as its base layer, own rules on main and set_font win, html and body type gives way, one 40 rem column for title, rule and body; L601-L603: document and spreadsheet profiles (variant A) draw documents, policies, plans, workbooks and csv files, the look's font family is drawn, thread and table documents are refused; the server profile picks the drawing, older-format emails draw as an email profile root with the document tokens, scenario look replaces the named accent; L597: a wide table shows the Columns row only, no browser scroll bar; a click under an email output's body edits its end; L595: email date on its own line, header values break between words; L594: older-format emails take the mail look; L589: mail look of email outputs and source emails; L591: attach list checks, count line and two chip rows with +N; L592: seven-step tour, + ringed on the AI Assistant step; L585: source label and switches in the title row; L586: empty output fields show no mark; L570, L576: one-task dashboard; L574-L576: feedback chat on a single sitting, first chip, no footer line, closes at Submit; L541: moves report section describes steps_v1 only, retired-score card, dashboard and ops notes on retired scores; L540: practice launch view and AI Use Mirror removed; L536 scorer name in the moves report section; attach sources from the composer, L346, L350, L531; steps_v1 report, wait, reflection and chat on the moves report parts; steps_line, L533)

## 0. Sources and precedence

Product requirements are in [spec.md](spec.md). This file contains the adopted
visual and interaction rules.

| Source | Responsibility |
| --- | --- |
| [tokens.ts](apps/app/design/tokens.ts) | Canonical color, type, spacing, radius, shadow, and motion values. |
| [globals.css](apps/app/app/globals.css) | Tailwind `@theme inline` bridge, scoped registers, and themes. |
| [primitives.tsx](apps/app/design/primitives.tsx) | Typed reference for primitive variants, sizes, and behavior; feature code does not import it. |
| [components/ui](apps/app/components/ui) | Production shadcn primitives imported by feature code. |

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
| Dashboard, review queue, calibration, cohort tables | Dense console with sidebar, grids, and aligned rows. |
| Candidate feedback and employer reports | Centered editorial document with narrative sections and evidence-linked scores. |
| Candidate Workspace | Task, conversation, files, and an optional file preview as peer panels. |

Candidate and employer reports share evidence language. Employer reports add
only the authorized reviewer layer.

### Workroom and document registers

The default workroom register uses Pine warm paper. Document surfaces use
`data-register="candidate"` on a layout ancestor for warmer paper, larger radii,
and heavier headings. It applies to candidate documents and employer reading
surfaces, not scanning consoles. Keep this mechanism until an explicit decision
changes it.

The scoped CSS mirrors `registers.candidate` from the tokens and overrides
neutral values across `--aiw-*`, shadcn, and `--ops-*` variables. Pine accent
(except in the portal register), status semantics, spacing, density rules, and
AI-surface rules do not vary by register. All registers support light and dark
themes. System preference is the default with a manual override. Candidate
assessment surfaces expose the sun/moon control only in the active workspace top
bar; entry, feedback, completion, and error surfaces use the resolved theme
without that control.

Candidate rounded rectangles progressively use
`corner-shape: superellipse(1.5)` under the existing support check. Pills and
circles remain round, and unsupported browsers retain ordinary radii.

Candidate routes draw the portal fonts: Hanken Grotesk for sans and JetBrains
Mono for mono (L609). The candidate route group loads them for its register.
The candidate fonts apply to the chrome, including the controls in the file
pane. Document, email and spreadsheet profile bodies keep their own stack, so
the bodies of Outputs and Sources match the L601-L605 look.

### Portal register (WS23)

The operator and employer route groups set `data-register="portal"` on their
layout ancestor. It uses the "D · Warm" style.
`:root:has([data-register="portal"])` extends it to overlays that portal to
`<body>`. A `data-register="candidate"` reading surface inside it keeps
candidate neutrals and inherits the portal accent and fonts. Values live in
`registers.portal` in [tokens.ts](apps/app/design/tokens.ts).

| Token | Light | Dark |
| --- | --- | --- |
| Canvas / card / subtle | `#fafaf9` / `#ffffff` / `#f5f5f4` | `#161412` / `#1c1a17` / `#24211d` |
| Heading / label / body / muted | `#1c1917` / `#292524` / `#57534e` / `#78716c` | `#f5f2ed` / `#e2ddd5` / `#aaa298` / `#7d766d` |
| Border / strong / control | `#e7e5e4` / `#d6d3d1` / `#8c857f` | `#2e2a26` / `#3f3a34` / `#8f877e` |
| Accent / hover / text on accent | `#ac4f28` / `#9a4523` / `#ffffff` | `#eb9470` / `#f2a888` / `#1c1109` |
| Sidebar / active row | `#f5f4f2` / `#e9e7e4` | `#1a1816` / `#2a2622` |
| Chart area / leading bar | `rgba(217,130,107,0.42)` / `#c96a47` | `rgba(235,148,112,0.30)` / `#eb9470` |
| Categorical series 1–5 | `#c96a47` `#2a78d6` `#15966a` `#6a5bc9` `#c08400` | `#d95926` `#3987e5` `#199e70` `#9085e9` `#c98500` |
| Other series / dotted grid | `#78716c` / `#b5aea8` | `#7d766d` / `#5e574f` |

Terracotta replaces Pine wherever this contract names Pine as the accent,
including focus rings. Status colors are the shared ones. Radii are 8 px
(control) and 10 px (card); cards have no shadow; headings use weight 600. Sans
is Hanken Grotesk and mono is JetBrains Mono (`next/font/local`, latin subset).

| Tailwind utility | Size / weight | Use |
| --- | --- | --- |
| `text-portal-hero` | 64 px / 600, −1.83 px | Dashboard hero number |
| `text-portal-h1` | 36 px / 600, −0.68 px | Page title |
| `text-portal-stat` | 30 px / 500, −0.46 px | Stat-strip value |
| `text-portal-h2` | 20 px / 600 | Section heading |
| `text-portal-body` | 16 px / 400, 1.45 | Body, table cells, navigation; buttons at 500 |
| `text-portal-small` | 15 px / 400, 1.45 | Secondary text, table headers; form labels at 500 |
| `text-portal-label` | 14 px / 500, 0.08em, with `uppercase` | Eyebrow label |
| `text-portal-micro` | 13 px / 400 | Badges at 500, monospace IDs, chart axes |

Component treatments:

- The sidebar is 256 px and light. Its active row uses the active tint and
  heading text, not the accent.
- Content sections have no card border and are separated by a 1 px top rule.
  Sign-in cards, dialogs and the scenario detail side panel keep the card
  border and radius.
- The pressed segmented-control option uses the card fill and a 1.5 px inset
  ring in label color.
- Split bars are 5 px on a 1 px border-colored rule, with the leading bar in
  `chart-bar` and the rest in `border-strong`.
- The stat strip has top and bottom rules and no fill.
- On the organization dashboard, when `retired_score_excluded_count` is above
  0, the Average score cell of the stat strip adds a line under its sub-line:
  **Old score hidden: N sessions.**, or **Old score hidden: 1 session.**
  (L541; wording L543). Those sessions stay in
  the participation counts, so the line sits with the score only.
- When `scenario_task_count` is 1, the dashboard shows Task 1 only (L570,
  L576). The Average score sub-line reads **N people scored** (**1 person
  scored**). The Breakdown has one **Score** column and no Adaptive
  Flexibility row, and the week view has no Task 2 or Change column.

Categorical charts use `chart-cat-1` to `chart-cat-5` in fixed order; colour
follows the series, never its rank, and any further series uses
`chart-cat-other`. Each adjacent pair passes the dataviz palette validator
(CVD ΔE ≥ 8, normal-vision ΔE ≥ 15) and 3:1 against canvas and card in its
theme. Non-adjacent pairs can be close, so a legend and a per-day tooltip
always name each series.

The ops Usage page is ruled, with no cards. It holds:

- the 7 / 30 / 90-day period control in `?days=` (default 30);
- a hero total labelled "Estimated at list price";
- a Spend / Tokens / Calls toggle and the category legend;
- one stacked daily bar chart (bars drawn as cells, dotted grid, mono axis
  dates from the API's New York days);
- the stat strip and one small chart per category;
- model and organization tables with spend, tokens, calls and unpriced calls.

The chart is the only daily representation. Categories are assistant, scoring,
feedback, transcription and generation, then each unmapped purpose under its
raw key. Unpriced calls, missing attribution and organization read errors stay
visible. Money shows cents; a non-zero amount that rounds to $0.00 shows
`<$0.01`. Spend per call shows 3 decimals; a non-zero value that rounds to
$0.000 shows `<$0.001`, and a period with no priced calls shows `$0.000`.
Token counts are compact (`340K`, `1.2M`). An empty period shows zeros and an
empty chart.

The ops organization page shows the organization status badge beside the name:
Active (success), Suspended (warn), Archived (unavailable). The header actions
are **Research data**, the ghost **Edit organization**, and **Enter org**. Edit
organization opens the portal dialog with Name, Allowed email domain, Status
(Active / Suspended / Archived segmented control), and an **Entry** section
under a rule: Study entry run and Open entry run (each with **None**),
Completion redirect URL, and Completion code. Entry settings load when the
dialog opens. **Save** stays disabled until a value changes. When a change
replaces an entry value that is already set, the checkbox **Change the live
entry. Qualtrics and Connect links use it.** appears and Save waits for it. A
slug never changes, so the host stays. Its recent sessions table shows **Old
score hidden** and no score in the **Last scored** cell of a session whose
score is retired (L541).

The ops scenario detail page's header actions are **Preview as employee** and,
for a published scenario, **Retire**. Retire opens the portal dialog **Retire
scenario** with no body, **Cancel** and **Retire**. The scenario retires only on
that confirm; a failure shows in the dialog. The side panel holds **Scenario
ID**, **Available to** (All organizations / One organization) and **Register**,
which reads **Save** once the scenario is registered. It has no Publish
control: publishing stays the `make publish-family` script step.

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
  named shadow levels (candidate radius tokens: §3). The candidate report's
  wrapping section links are an approved pill exception; they have no false
  active state. The workspace's change receipts and active Output tab segment
  carry the soft shadow (L609).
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
- Component props are typed; do not use `any`.
- React Effects follow the shrink-only
  [reviewed allowlist](apps/app/scripts/check-no-direct-use-effect.mjs).

## 3. Layout, type, and motion

Tokens own exact values; do not copy a second palette or type scale into a
feature. The main conventions are:

| Element | Contract |
| --- | --- |
| App shell | Sidebar plus filling main area; sidebar is 224 px. |
| Rows and matrices | Explicit grid columns where alignment matters; no auto-fit for aligned data. |
| Numerals | Tabular figures for scores, counts, times, and changing statistics. |
| Typography | Token-defined sans and monospace stacks, heading weights and tracking; preserve stylistic set `ss01`. |
| Accent | Pine teal for primary actions, selection, active state, and focus; use sparingly. |
| Status | Fixed success green, error red, warning ochre, plus neutral, unavailable (sunken fill: Retired, Not registered) and running states. |
| Spacing | `4 / 6 / 8 / 12 / 16 / 22 / 32 / 48` px scale. |
| Density | 32 px standard rows, 36 px matrix rows, 28 px sidebar items; 32 px medium and 26 px small buttons. |
| Shadows | `soft`, `ambient`, `card`, and `deep`; use each register/theme's token values. |
| Candidate radii | `--radius-control` 8 px (controls, rows, chips), `--radius-card` 10 px (cards, Submit, segment track), `--radius-box` 12 px (document boxes, Begin), `--radius-panel` 16 px (workspace cards, change receipts), `--radius-sheet` 20 px (launch sheet, user bubble), `--radius-composer` 22 px (composer); `registers.candidate.radius` (L609). |
| Motion | 120 ms micro-interactions, 180 ms state changes, 240 ms overlays, 400 ms number changes; token durations and easing only, no spring, bounce or overshoot; one moving element per state change; every transition has a reduced-motion presentation. |

Workroom headings use weight 300; document display through h3 uses 450.
Body prose uses the defined 18 px base and 1.4 line height, with explicit report
and workspace exceptions below. Code uses the token monospace stack for IDs,
shortcuts, and trace references. Light shadows use the register's neutral tint;
dark themes use their specified black shadows.

Use tints instead of large solid status fills. Changing numbers can tween and
new rows can fade with a 4 px movement; respect reduced motion. Resizable-panel
proportions use percentage strings: numeric sizes in the installed panel API
mean pixels.

A state change moves one element. A segmented tab control has one shared
selected background, the `TabsIndicator` (Base UI `Tabs.Indicator`), that
moves to the active tab's position and width at 180 ms with the standard
easing (`--ease-standard`). A tab draws no background of its own and keeps
only its label color change (muted when inactive, heading color when
active). A collapsible panel (`CollapsibleContent`) animates its height from
`--collapsible-panel-height` to 0 under `data-starting-style` and
`data-ending-style`, with opacity, at 180 ms with `--ease-standard`. Put a
panel's borders, padding and margins on a child, so the panel's height
reaches 0 with no jump. Under `prefers-reduced-motion: reduce`, the
indicator, the tab label crossfade and the panel open and close at once
(`motion-reduce:transition-none`).

## 4. Components and states

### Buttons, badges, and cards

| Button variant | Use |
| --- | --- |
| Primary | Principal action; at most one per screen. |
| Ghost | Secondary action. |
| Quiet | Borderless list rows and icon-only controls. |
| Neutral | Tertiary, dismissive, or Cancel. |
| Dark | AI-action surfaces such as Send, and the workspace Submit button. |
| Info | Actions inside information banners. |
| Warning | The confirming action of the terminal candidate Submit dialog. |

A pill control is a fully rounded button, link, chip or status pill that holds
text, such as a suggestion chip, a report section link, the timer or the
updated-file notice. Every pill control, whatever its element, takes the shared
`pill` utility in [corners.css](apps/app/app/corners.css); a `Button` takes it
through `className`. Set its inputs, measured from the visible edge of the
shape (the inner edge of a visible border, or the fill edge): `--pill-py`,
`--pill-px`, `--pill-h` and `--pill-out`. The utility applies these rules:

- A start icon is concentric: its space to the edge is `--pill-py` on every
  side. A nested pill at the end has the same space on its top, bottom and end.
- A text end moves in by the corner area that the round end removes, so the
  text looks `--pill-px` from the edge.
- The radius is the real one-line half-height. A pill that wraps keeps that
  radius and becomes a rounded rectangle.
- The gap between an icon and text is `--pill-px` less the empty space above
  the capitals, and never less than `--pill-py`.

The rules need `lh`, `cap`, `pi` in `calc()` and `:has()`, which some supported
browsers do not have. There the utility does nothing, so each pill control also
keeps plain `rounded-full`, padding and gap classes for the look it had before
the utility. Do not hand-pad a pill control beyond that fallback: change its
spacing through the inputs.

Icon-only circles do not take the utility. Pill labels, such as the title-row
Output and Source labels, do not take it yet.

Badges use the shared semantic tones: success, accent, ruby, warn, navy, and
rare magenta for anchor cases. Use no more than three badges per row; additional
structured information belongs in a column. Cards use the current register's
radius, border, and shadow. Do not nest cards; use a divider or tinted section.

Every entity status goes through
[status-display.ts](apps/app/lib/aiw/status-display.ts) and
[StatusBadge](apps/app/components/ui/status-badge.tsx). Do not render backend
status strings or create local status-to-tone maps. Unknown states show an
honest `?`-marked Unknown chip with the raw value available. The
[status guard](apps/app/scripts/check-status-through-mapper.mjs) enforces this.

Every async operation shows a running state with a factual named action.
Candidate scoring uses its reported stage: evaluating → `connecting`,
summarizing → `shaping`, reviewing → `solving`. The active marker is the 20 px
`thinking-orbs` indicator in its 22 px box; completed and pending markers remain
distinct. Implementation: [scoring stepper](apps/app/components/candidate/scoring-stepper.tsx).

### Inputs and tables

Inputs use shared dimensions, token control borders, and the §5 focus ring.
Labels sit above the control. Helper text is allowed only under the copy rule in
section 7.

Tables use aligned headers, token typography, right-aligned tabular numbers,
and left-aligned text and badges. Hover changes the background tint, not a
border that shifts layout. Matrices retain their keyboard grid behavior.

### Error pages

Three error pages use one portal-register card, centered on the canvas. The
card holds the logo and **AI-Ready Workforce**, the heading, one body line, at
most one primary button, and a mono footer. No page has a theme control. The
404 uses the app theme: the saved preference, or the system setting when there
is none. The 503 and 403 pages follow the system setting because they load no
app script. A page never shows a cause, an environment variable, request
details, or the host. The copy is locked and lives in
[error-page-copy.ts](apps/app/lib/error-page-copy.ts).

| Page | Title | Heading / body | Button | Footer |
| --- | --- | --- | --- | --- |
| 404 | Page not found · AI-Ready Workforce | **We cannot find this page** / **Check the address that you received. If you think that this is an error, contact the administrator.** | **Go to dashboard** (`/dashboard`) | Error 404 |
| 503 | Not available · AI-Ready Workforce | **AI-Ready Workforce is not available now** / **Our system has a temporary problem. Try again in one minute.** | **Try again** reloads the URL | Error 503 |
| 403 | Different organization · AI-Ready Workforce | **You are signed in to a different organization** / **Sign out first. Then sign in with an account for this organization.** | **Sign out** | Error 403 |

- Every 404 uses the one [not-found page](apps/app/app/not-found.tsx). It shows
  **Go to dashboard** only when the request has the proxy's `x-aiw-org-slug`
  header and the `aiw-staff-session` cookie.
- The proxy serves the 503 and 403 pages as standalone HTML from
  [error-page-html.ts](apps/app/lib/error-page-html.ts), with no app bundle.
- **Sign out** sends `DELETE /api/staff-auth/session`, then opens the host's
  sign-in URL or reloads the URL. While it runs, the button is disabled and
  reads **Signing out**. On failure, the body reads **We cannot sign you out.
  Try again.** and the button is enabled again.

### Moves report

A debrief with `scoring_protocol` `steps_v1` (AI Fluency Scorer) uses the
[steps report parts](apps/app/components/candidate/steps-report.tsx). It is the
only report (L539, L541).

- The page is a 760 px report track inside a bordered, shadowed frame on the
  canvas. Sections sit 16 px apart. Cards use the shared `Card` primitive
  (`size="report"`: 10 px corners, 16 px padding, no shadow). The heading is
  the generic **How you worked with AI** (25 px), or **Reflect on Task 1** on
  the arm 1 page. Card titles are 18 px and card text is 14 px.
- The score box is the same in all three arms: **N/5 overall**, the four 4D
  names on one muted line, and, when the run pays the improvement bonus, the
  reminder band chosen by `bonus_reminder_variant`. **N/5 overall** is the
  mean of the four levels, halves rounded up (L508). The Task 1 reminder is the
  LIVE text (L507). Task 2 has no bonus line (L506). Arm 1 shows the score box
  whether or not the run pays the bonus, and waits for the score first.
- Arm 1 Task 1 lists the four dimensions as plain rows (name and subtitle) with
  no definition controls.
- Task 1 in the feedback arms adds the summary box, the section links and the
  four **How you worked** cards. The summary box holds **Top tip to try** alone
  on Pine tint, from `top_tip.line`. Task 1 has no Adaptive Flexibility card.
  Task 2 has no summary box. Deliverable Quality does not show (L489).
- Cards keep the title, definition control and subtitle. The chip is the
  dimension level, **N/5**, with no band word (L502). A dimension with no level
  shows no chip.
- A **What you did well** line shows the line, the quote in curly quotes with
  no timestamp, and why. A **Ways to improve** line shows the line, the quote,
  why, and the example message alone in curly quotes on a subtle surface, with
  no label. An action tip has no example message. Each part shows only when
  present. The quote of a card line is the person's exact words; a quoted span
  inside a line or a why is an exact span of the evidence.
- **What you did well** always shows. With no line it shows "Not observed in
  this task" as plain 14 px text in the body color (L313). **Ways to improve**
  shows only when it has a line; the two columns sit side by side whenever it
  does.
- The first flagged improve line in page order carries the accent **Top tip to
  try** badge. No other line carries it.
- The report opens complete. Until the backend serves it, the page shows the
  wait card. The wait card's stepper shows the score job's reported stage
  (L187). With no reported stage, the first step is live. The stepper never
  moves on elapsed time.

The wait card's headline and a line under the stepper change with the
wall-clock wait, counted from when the wait card opens. A reload restarts the
count. The text is locked. Each phase cell gives the headline, then the line.

| Wait | Feedback wait card (L187) | self_reflection wait card (L213) |
| --- | --- | --- |
| Before 90 s | **Preparing your feedback**; no line | **Preparing your overall score**; no line |
| From 90 s | **Your reviewers are reading your session** / **Still working. Most reports take two to three minutes.** | **Your reviewers are reading your session** / **Still working. Most scores take two to three minutes.** |
| From 120 s | **Still writing your feedback** / **Almost there. Your report opens on its own.** | **Still scoring your work** / **Almost there. Your reflection opens on its own.** |
| Footer before the polling cap | **Your report opens automatically. Do not refresh the page.** | **Your reflection opens automatically when this finishes. Do not refresh the page.** |
| After the polling cap | **Preparing your feedback**, the pending screen's timed-out copy, no stepper, no line, no footer, and a neutral **Refresh** button (L216) | **Preparing your overall score**, the pending screen's timed-out copy, no line, no footer, and the same **Refresh** button |

Refresh re-reads the page and restarts the polling; the headline and line come
back at the phase the wait already reached.

- Every wait card asks for a self-assessment before the report or the score
  opens (L308, locked text). This applies after Task 1 and Task 2, in every
  arm. The form sits in the card under the stepper, outside the status region.
  It asks **How well do you think you did on the task?** with five choices
  from 1 to 5, **Not well** under 1 and **Very well** under 5. An optional
  **Comments (optional)** box takes up to 2,500 characters. The button is
  **Save self-assessment**. A press with no choice shows **Choose a rating.**
  and moves focus to the first choice. Until the save, the footer is
  **Your report opens after you rate your work. Do not refresh the page.**
  and the 120 s line does not show. When scoring ends before the save, the
  headline is **Your feedback is ready**, every step shows done, the footer
  is **Your report opens after you rate your work.** and the button is
  **See my feedback**. After the save, the form closes and the card shows
  **Self-assessment saved** with a check, above its live footer. A timed-out
  card keeps the form until the save. When the self-assessment read fails with
  a final error, the form does not show; the card shows **Your self-assessment
  couldn’t be loaded. Refresh and try again.** as an alert with one **Refresh**,
  and no footer. A 5xx or a transport failure keeps the form, its draft and the
  polling. The control arm uses the same text. A report the person already opened shows no
  form.
- Wait film (L711, L712, L713): a scenario with a film shows it in the wait
  card under the stepper and its line, above **Self-assessment saved**, at
  the card's full content width with 12 px box corners (`--radius-box`) on
  the subtle surface. The film shows only while the card waits with no
  question open: the card is not timed out, and the self-assessment is saved
  or was not read. While the form asks, when the report is ready, on the
  self-assessment error and on the timed-out card, the card has no film and
  renders as it does without one. A read that does not know the scenario (a
  transient retry, or a failed session read) keeps the last known film, so
  the film stays in place, paused or playing; a read with no film or another
  film replaces it. Each film is one static SVG file,
  `apps/app/public/wait-films/<film name>.svg`. The film list in
  [wait-film-urls.ts](apps/app/components/candidate/wait-film-urls.ts) is
  the only source of a film URL. The films are `acme-hr`, `acme-finance`
  and `recovery-day-v3`. The server picks the film for the session's
  scenario slug in
  [wait-film-name.ts](apps/app/components/candidate/wait-film-name.ts): a
  slug that is a film name gets that film; another slug gets the film that
  the server-only variable `AIW_WAIT_FILM_ALIASES` names for it (a JSON
  object of stored scenario slug to film name, set by deploy configuration);
  a slug with no match gets no film. Unset or empty, the variable gives no
  aliases. Malformed JSON, or an alias to a name that is not in the film
  list, fails the page with an error that names the variable. The variable
  never reaches the browser. The film is decoration: it is hidden
  from assistive technology, and its wrapper in the status region turns live
  announcements off. A neutral 28 px icon button at its top-right corner
  pauses the film in place and plays it on from the same frame. Its
  accessible name is **Pause animation** or **Play animation**; the film has
  no caption and no other text. Under reduced motion the film shows its
  first frame and does not move, and the button does not show. When the file
  does not load, the card shows without the film, the console gets one
  error, and the polling goes on.
- When `card_check.status` is `failed`, the ruby error **Your written feedback
  couldn’t be prepared.** replaces the summary box and the cards show their
  chips only. No template text is shown.
- Task 2, all arms: the Task 1 and Task 2 comparison chart sits under the
  score box. The cards follow, then an Adaptive Flexibility card. Its heading
  matches the dimension cards: the title with the definition gloss, and the
  subtitle under the title. The card has no chip and shows no score and no
  confidence. Under the heading it shows the change line (`af_line`), then each
  dimension's level change in muted text, for example **Delegation 3 → 4 ·
  Description 4 → 4**. Then `steps_line`, the backend's sentence on the steps
  that went from no in Task 1 to yes in Task 2, shows on its own line in the
  mock's form: "In this task you X. In Task 1 you did not." or "In this task
  you X and Y. In Task 1 you did neither." (L505, L533). It does not show when
  `steps_line` is null.
- The comparison chart has no Deliverable Quality bar. Below 768 px, the
  dimension names on its x-axis tilt 40° so each name shows in full without
  overlap. The axis and the chart grow to fit the longest name. At 768 px and
  wider, the names stay level.
- A stored score of any protocol other than `steps_v1` is retired (L539, L541). Its read answers
  409 `scoring_protocol_retired`, and the state is final (L541-2). The feedback
  and reflection pages show **Feedback for this session is no longer
  available.** as the page heading, with no button, no polling, no score and
  no raw code. A self-assessment or reflection save shows the same text as its
  error. The feedback chat shows **The chat is closed.**

### Feedback chat drawer

Arm 3 (`ai_feedback_chat`) on Task 1 or a single sitting, while
`feedback_chat.available`:

- The drawer is open when the report loads, and the report's load loads the
  history. The person cannot hide it: there is no offer card and no close
  control.
- At every width the drawer is at least 460 px tall and at most 640 px or the
  viewport height minus 32 px, whichever is smaller. On a viewport shorter than
  492 px, the 460 px minimum wins over the cap (CSS `min-height` beats
  `max-height`), so the drawer can run below the fold. Its message list
  scrolls inside (L188).
- Above 1040 px the drawer is a sticky 300–370 px column docked 32 px from the
  right edge. On load its top lines up with the report card's top. While the
  page scrolls, it sticks 16 px from the viewport top. The report stays centred
  unless the drawer and a 22 px gap would overlap it; then it moves left only
  that far. Below 1216 px the pair fills the width as one block. At 1040 px and
  below the drawer sits in the report flow after the cards, before **Reflect on
  Task 1** or, on a single sitting, before the usefulness question.
- The drawer has the heading **Chat about your feedback**, an empty message
  list, three suggestion chips with Pine borders, and a composer. No line sits
  under the composer (L575). The first chip is **What can I try to score better
  next time?**, or **What can I do better next time I work with AI?** on a
  single sitting (L576). The middle chip names the lowest-scoring 4D
  dimension. The chips show only until the first message. The composer is a
  card box with a 12 px inset (L191): Enter sends, Shift+Enter
  adds a line, and the draft grows to six lines, then scrolls.
- Replies carry the name **Feedback assistant**. A send answers at once with
  the stored question and a pending reply (L139). The pending reply shows the
  running state **Thinking…** with the elapsed seconds, counted from the time
  the server stored it, and **Still writing. This can take a minute.** after 60
  seconds (L137); the text is static. While a reply is pending the drawer polls
  the history every second (L165) and nothing else can be sent; polling stops
  when no reply is pending. The drawer never times a pending reply out itself:
  the server ends every pending reply as delivered or failed.
- The server fails a reply whose quotes fail verification. It applies no
  later-task filter (L206), and the assistant governor does not run on feedback
  chat (L177). A failed reply shows **The reply failed. Try again.** with Retry
  on the last message. A failed send returns the text to the composer; when the
  composer already holds a newer draft, the failed message stays in the list
  with Retry instead. Later sends leave it in place; only its own Retry removes
  it.
- The drawer text uses the moves report's scale (L141): a reply and the
  person's message are 14 px at line height 1.5, a chip is 13 px, a name label
  is 11 px, and reply paragraphs are 8 px apart. A reply paragraph that is
  exactly one quoted span sits in a tinted block. The composer stays 16 px,
  because a smaller input makes iPhone Safari zoom. The workspace chat keeps
  its own scale.
- A message over 8,000 characters is refused before sending with the inline
  error **Your message is over 8,000 characters. Shorten it and send again.**,
  and the draft stays in the composer.
- A closed or ineligible chat (a 409 chat `error_code`) shows **The chat is
  closed.**, hides the chips, and disables the composer. It offers no Retry.
- The person can send 40 messages. Once the history reports them all sent, or a
  send is refused with 409 `feedback_chat_turn_limit`, the list ends with **You’ve
  sent all 40 messages.** and the composer is disabled. Nothing offers Retry.
- Each of the four dimension cards ends with a row under a top rule that holds a small ghost button, **Let’s talk
  about this**. Its accessible name
  adds the card: **Let’s talk about this: [dimension]**. A press sends
  **Let’s talk about my feedback for [dimension]** the way a chip sends, and
  leaves any draft in the composer. The button is disabled whenever the chips
  are: while a send is out or a reply is pending. It shows only while the chat
  takes messages. At 1040 px and below a press scrolls the drawer into view,
  without smooth scrolling under reduced motion.
- Begin Task 2 never waits on the chat. The drawer and the talk buttons go away
  once Task 2 launches.
- On a single sitting the usefulness question and its Submit stay under the
  report. Submit closes the chat: the drawer and the talk buttons go away, and
  the end screen follows (L576).

### Deliverable Quality by band

The organization dashboard uses the shared
[band breakdown](apps/app/components/employer/band-breakdown.tsx): one 22 px
stacked bar per group with a legend below. The rows are **Task 1 · N** and
**Task 2 · N**, in a ruled section under the Breakdown table; a one-task
scenario shows the Task 1 row only (L570). Segments run
Strong, Developing, Focus area, Not yet observed, in accent deep, mid, and
light, then the neutral `chart-cat-other`; dark themes swap deep and mid. A
segment shows its count when it holds at least 10% of the group. Each bar's
accessible label lists every count, including zero.

A group the API suppresses shows the existing suppressed state instead of a
bar. The API suppresses a group under the floor, and any group that would break
the cohort guarantee: no sum or difference of published aggregates gives the
scores or bands of a population of 1 to 4 scored people. A population is the
set of people that unit, role, run and scope membership can single out.
Per-value counts (score buckets, bands) inside a published population of 5 or
more are published by design, even when a count is 1 to 4. Population sizes
(funnel stages, n) are not protected values. The guarantee covers responses
computed from the same data ([Attempts and serving reads](architecture/scoring.md#attempts-and-serving-reads)). The dashboard
uses the lock **Hidden · N of 5 with Task N**. A dashboard group that spans
scenarios shows no band section.

## 5. Interaction conventions

- Every action has a keyboard equivalent. Shortcut tooltips use `⌘`, `⌥`, and
  `⇧` where appropriate.
- Reviewer/calibration score entry uses 1–5 keys and arrow-key adjustment.
  Navigation uses `g` then a letter: `r` for reviewer, `c` for calibration, `a`
  for authoring. `?` opens shortcut help.
- Esc closes the active overlay. Workspace file closing applies only when no
  modal owns Esc. Never discard a dirty draft through an implicit close.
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
- Calibration matrices use full grid navigation: arrows move focus and Enter
  activates. Tables and resizable separators remain keyboard-operable.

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

Do not invent progress or show “AI is thinking...” with animated dots. A running
assistant turn shows a turn-progress block in the conversation, where the reply
will appear (L530). The block replaces the L354 status pill above the composer;
Stop stays in the composer. The header shows the current step and the total turn
time, for example **Planning the Recovery Day · 48s**. A model step shows the
model's thought heading in the model's casing. Before a heading arrives, and
between steps, the header shows **Thinking**. A tool step shows its factual
activity label, such as a file read. The header opens a timeline with one dot
per step and the time of each step. The current step has the accent dot; a
running model step has its own clock, and a running tool step shows no time. A
step that a stop or a failure cut off shows **stopped** or **failed** after its
time. The live region reads only the header words, not the times. When the
turn ends, the same block stays above the outcome, with the header **Worked for
1m 10s**, **Stopped · 49s**, or **Failed · 32s** above the failure card. Model
steps of turns from before L530 show **Thinking · 4s**. The block is the same on
every scenario and organization. The feedback chat drawer uses its own running
text (§4).

### Conversation and composer

The [workspace](apps/app/components/candidate/cowork/cowork-workspace.tsx) has one
neutral composer, without Ask/Request change modes. Requests, clarification,
failures, and AI change cards stay in the center conversation. The assistant
writes each change in the turn that makes it; there is no Apply or Discard step.
Read/search and isolated computation cannot change live artifacts.

The composer is a box of two rows (L609; it replaces the L354 pill). The draft
spans the full width on top. Under it, **+** and the mic (when dictation is not
off) sit at the left, and Send or Stop sits at the right. +, Send, Stop, and the
mic are 36 px circles; + and the mic use the body color. The box has a 22 px
radius, the ambient shadow, and a 2 px accent focus ring. The tray (attached
source chips, then Add to chat chips), the **Queued** badge, and a hold status
such as **Saving revision…** sit inside the box above the draft, without divider
lines. Attached source chips have an 8 px radius.

While the conversation has no items (no messages, no turns, nothing restored
by polling), the chat card shows the assistant row over the composer, and the
pair sits in the vertical middle of the card (L734). The row is the live
assistant header: the sparkles avatar and **AI Assistant**, with no time. It is
centred on the composer's 720 px column, 16 px above the box. Nothing else is
added: no greeting, no suggestions, no file shortcuts. The draft placeholder is
**How can I help?** in this state and **Ask AI Assistant** after it. An open
Assistant free-text question replaces both with the question text. Nothing
known before the conversation loads says whether it has items, so a loading
workspace shows the centred state. In this state the strips at the top of the
card (**Loading your workspace…**, Reconnecting and the alerts) lie over the
card as one stack in their usual order: they take no space, none covers
another, and the composer does not move when one comes or goes. A workspace that loads with items then shows
the composer at the bottom at once, with no motion. A read-only or terminal
workspace has no composer and no centred state.

The first send puts the chat in its bottom layout at once: the thread with the
user bubble, and the composer at the bottom. No content waits on a motion
event. Three Web Animations then play over that layout, one moving element per
step. The assistant row fades out at the place it had (180 ms, `--ease-exit`).
The composer then moves from its old place to the bottom with a FLIP transform
(240 ms, `--ease-standard`). The thread then fades in (180 ms, `--ease-enter`).
Each animation holds its start state until its step begins and ends at the
layout's own state, so an animation that does not run leaves the chat readable.
The move starts from the draft box's old place, so nothing moves between the
send and the move, also when the starting hint's space goes. Under
`prefers-reduced-motion: reduce` nothing animates: the composer is at the bottom
and the thread shows at once. A first send that fails before it is saved leaves
the chat empty, so the animations stop and the centred state returns.

The thread text and the composer box share one centered 720 px column. The user
bubble has no border, a 20 px radius, and 10/16 px padding. All text in the
thread (messages, the AI change card's note, turn progress lines) wraps with
`overflow-wrap: anywhere`, set once on the thread's column, and so does
Assistant prose in the feedback chat drawer and a moves report card's feedback
lines (the quote and the example message): a long unbroken string, such as a
link, breaks inside itself only when it cannot fit on a line, so no item is
wider than its column and neither the thread, the drawer nor a card scrolls or
overflows sideways.
Normal words stay whole. The assistant avatar
is round, the name is 14 px semibold, and the time is 13 px. Assistant prose
uses a 1.65 line height; the feedback chat drawer keeps its own scale (§4).

**+** (`aria-label="Attach sources"`) opens the source list inside the box,
above the draft (L531). There is no search field and no dialog. The list shows
source files only, by basename with the type icon: no outputs and no Task brief
(L346). Click or Enter on a row attaches the file; a click on a row already in
the tray removes it. A tray file's row has the `accent-tint` fill, a 3 px accent
bar on its left edge, a medium-weight name and an accent check (L706). A file sent
on an earlier message has no mark and can be attached again. No row is
highlighted when the list opens. The first ↑ or ↓ shows the keyboard cursor on
the last or the first row as a 1.5 px inset accent ring, never a fill; ↑↓ then
move it, and Enter acts only while it shows. A click hides the cursor until the
next arrow key, which shows it on the clicked row. Hover tints a row at half the
`accent-tint` fill. The list stays open for more picks. Esc, + again, or a press
outside the list and + closes it. While the list is open, it keeps a 300 px box
with the count line **N attached** under it; picked files show only as checks,
and the tray shows no file chips (L591). When the list closes, the file chips
show above the draft, two rows at most, then a **+N** chip that opens the list.
Dragging a source row from Files onto the composer attaches it; during the drag
the composer shows a dashed accent outline with **Drop to attach**.

Every composer send and Try it take the tray, including a typed answer to an
Assistant question. The sent files leave the tray when the send starts, so a file
picked again before the send is saved stays for the next send. An answer option
leaves the tray pending. A send that fails before it is saved puts its files
back in the tray.
The sent user message shows its attached file names as small chips in the tray
style, without a remove control, between **You** and the bubble. A send refused
with `workspace_attachment_not_source` shows **That file can’t be attached. Attach a
file from Sources and send again.** in the workspace error strip; the
draft and the tray stay.

Typed clarification questions have two or three compact answer actions only
while unresolved. The chosen answer persists as a conversation receipt. Ordinary
messages do not acquire generic answer buttons.

A running turn leaves the draft editable. The primary action becomes **Stop**
with a square icon and `aria-label="Stop"`; dictation is disabled. Enter queues
exactly one draft, shown by a removable **Queued** badge. Editing keeps it queued;
clearing removes it. The queued message sends once after the turn completes,
fails, or stops, using the tray, open file, and question state at send
time. This also applies to a turn restored by polling.

Stop has its own pending state. A completed cancellation leaves the turn's
block with the **Stopped** header in chronological position, with no reply
bubble, Change Set, or Retry. A late stop changes nothing. A failed stop shows the ordinary
workspace error and restores the control. Stop then send is the redirect path.

A failed assistant turn shows a sanitized chronological receipt with exactly one
**Retry** action. Retry repeats the original request without another candidate
message and disables the old action while claimed. If the API is unreachable
before the receipt loads, retain one local Retry for the exact persisted
request. Never substitute a fabricated assistant reply.

Conversation polling is 4 seconds idle and 2 seconds with an active turn.
Transient network failures, conversation-conflict 409s
(`candidate_workspace_conversation_malformed`), 429s, and 5xx failures preserve
the loaded workspace, conversation, open file, and draft under
**Reconnecting**. The attempt-deadline 409 stays final. The third consecutive
failure shows **Workspace connection lost** with one Retry and disables the
composer. A successful poll clears it. Initial-load and non-transient failures
block the surface explicitly.

A fresh conversation with no candidate prompt starts a two-minute local hint
timer after loading. If the candidate has not typed, show the approved strip:
**Need something to start with?** / **Briefly describe each attached source in
1-2 sentences** / **Try it**. Typing, dismissing, sending, a prior
durable prompt, or a terminal session suppresses it. Try it sends through the
ordinary explicit message path; it never sends automatically. While the chat is
in the centred state, the strip has its place under the composer and keeps that
space while it is hidden, so opening it moves neither the composer nor the
assistant row (L734). The kept space is outside the tour's composer target, so
the tour lights the draft box only. On a very short window with the source
list open, the assistant row, the composer and that space can be taller than
the card, and the chat card then scrolls. The hint stays hidden until the
workspace state has loaded, also when the first read waits offline. Otherwise
it sits above the composer.

### AI change card

The [AI change card](apps/app/components/candidate/cowork/inline-change-set-card.tsx)
stays at the reply that made the change, with no border and no title. Its order
is:

1. The assistant header, as on a reply: the Sparkle avatar, the assistant name,
   and the time the change was made.
2. The assistant's note, when present.
3. One attachment receipt per changed file: a type tile, the basename on one line,
   and a muted line with the file type and **Updated**, or **Created** for a new
   file (for example **Document · Updated**). The receipt opens that file in the
   viewer; it has no separate Open or Download control. Every receipt is 280 px
   wide, narrower only when the column is narrower; a long basename ends in an
   ellipsis, and the receipt's accessible name carries the full name (L186).
   Receipts have a 16 px radius and the soft shadow; the type tile has no
   outline (L609).

While a change is written, the running turn-progress block shows; the card has
no spinner. A failed write shows **Couldn’t update · no files
changed**. Sessions from before in-turn writes keep one passive line per old
state, with no action and no spinner: **Discarded**, **Replaced · newer changes
are ready**, **Out of date — file changed since preparation**, or **Not applied ·
no files changed** for a set that was never applied. An old set left mid-write
shows the files it wrote, or the not-applied line.

Do not add a separate panel, Before/After comparison, “Proposed changes” label,
approval copy, or conversation-top review banner. The card never moves into a
modal or right rail. Candidate Work Save is separate.

### Files, editing, and selection

The Files & activity navigator contains Progress, Outputs, and Sources. Hide
Progress until the assistant writes a change, then show one completed row per
AI change using its summary and durable identity. Old pending, discarded, stale,
or failed sets do not add rows. Do not add a fixed checklist or Planning row.

Files immediately under `outputs/`, `sources/`, or `inputs/` appear flat; real
subfolders retain their hierarchy. Rows use monochrome type icons and wrapping
basenames. Feedback text also omits folder prefixes from file labels. Change
notes and file Preview show their text as written, with folder paths (L226).
Outputs retain revision/time metadata. Sources show only **Source ·
read only**, with no candidate-facing revision, timestamp, or History.
The label sits at the right of the title row, in the style of the **Output**
label. Both labels are pine-tint pills in the sans font (L609). The title row
has no divider, and **Close** is a quiet icon button in the body color. A source
has no second bar: its Markdown **Source** switch and its deck **Notes** switch
sit in the title row, left of the label (L585). Outputs keep the title row and
the tab row. The tab row has no divider; its tabs are a segmented control: a
subtle-surface track with 3 px padding and a 10 px radius, and 30 px segments
with 14 px text. The active segment is a card-surface chip with the soft shadow
(L609); in dark it also has a border-strong hairline. Document boxes in the pane
have a 12 px radius.
Unknown artifact status appears under **Unclassified files** rather than a
guessed group. No file row contains a deliverable-linking control.

A deck Output has exactly **Preview · History**. Preview is the editor and
exposes **Add to chat**. The file type label reads **Deck**.
The **Notes** toggle sits at the right end of the Output tab row; the notes text shows under the filmstrip. There is no **Expand** control.
A slide whose text is larger than its 960 × 540 frame scrolls inside the frame. This is interim; the owner decides the final shape.
The **Add to chat** toolbar follows that scroll and hides when the selection leaves the slide.
Cancel keeps the current slide.

An editable Output other than a deck has exactly **Work · History**. Save/Cancel
and Cmd/Ctrl+S belong to Work; History revisions are immutable.
In the Save row of an `output_html_v1` Output, a deck and a text Output,
**Save** comes before **Cancel** in focus order. On screen, Cancel stays left of
Save. A Save that cannot save stays a Tab stop, looks disabled and does nothing
when pressed.
A `document_v1` file takes no edits (L697). A session that started before its
scenario changed to HTML can still hold one (L698). Its Output opens read-only:
**Preview · History**, the rendered document with **Add to chat**, and no Save
row.
**Cancel** with unsaved edits asks first in every editor (L635). The dialog is
the close dialog's component with the title **Discard unsaved changes?**, no
body line, a neutral **Keep editing** and a dark **Discard**. **Discard** drops
the draft as Cancel did before. **Keep editing** and Esc keep the draft and
return focus to Cancel. The tour's own discard of its draft asks nothing.

An Output with plain-text content opens formatted in Work when its name has no
known file extension or ends in `.md` or `.markdown`. The file type the
assistant chose does not matter. The text after the last dot is an extension
only when it is in the known list, which the frontend and the backend keep the
same. Its **Edit** switch shows the Markdown text in the editor; switching back
shows the draft formatted and keeps it. The tour's edit step shows the editor
at once, and Escape from it moves focus to the file's close button. A read-only
one renders formatted with the **Source** toggle. Sources keep their existing
views. A `csv`, `html`, `htm`, `json`, or `txt` Output without deck metadata
opens in the text editor.

Save is enabled only when the canonical draft differs from the latest revision.
Complete reversion, including after an AI change, disables it. When a settled
turn changes the open file, a clean editor loads the new revision in place,
with no click and no remount, and History reloads in full. This also applies to
a revision that only polling sees, once per revision. Under a dirty draft, the
draft keeps its base and the floating Pine notice shows at the pane's visible
bottom whenever a newer revision arrives; **Load latest** opens the
side-by-side conflict view and preserves the draft. If the re-read fails, the
pane and the draft stay and the pane shows **The file couldn’t refresh.** with
**Retry**.

Work or Preview, the **Source** or **Edit** switch, and an expanded History
revision are each recorded as a view. A record that fails after one retry shows
**The view could not be recorded.** in the workspace error strip; the view still
changes.

History offers **Restore this version** in the header of every revision except
the newest, a purged one and a `document_v1` one. A `document_v1` file offers
no restore. Where the server would refuse it, such as content
equal to the newest or a read-only file, the control shows disabled. Restore
writes a new revision with that content and deletes nothing. It does not need
direct edit. Over a dirty draft it first asks **Discard unsaved changes?** with
**Restore and discard my draft**; the draft goes only when the restore lands. A
running restore shows **Restoring…** with a spinner until the request settles,
and disables every restore, Save, and the editor. A transport failure shows an
alert on that revision and keeps the draft. A newer revision on the server shows
**This file has a newer version now. Try the restore again.**, keeps the draft,
and makes that revision the base for the next try. Revision details label the
origin **AI change** or **Restored**. A terminal session offers no restore.

An older-format document (`document_v1`, presentation `document`) is a document
profile root in its read-only views. It draws as a document source and a document output do.
The document profile (L601, variant A) draws a 36/48/44 px page, a title of
25 px at weight 450, sections of 20 px at weight 450 without accent, smaller
headings of 18 px, and a 15 px/1.6 body in one 40 rem column (about 68 characters,
owner pick L605), so the title, its rule, a header bar and the rows under it keep
one width. Every Output, stored ones included, takes the profile as its base layer (L605): a
rule of its own stylesheet on `main` or an element inside it wins, a `set_font`
style wins, and type set on `html` or `body` gives way. The title
block ends in a rule. A `document_v1` Source whose first two blocks are a
level-1 then a level-2 heading draws them as its muted 12 px org line and its
title, and a paragraph after them as its muted 13 px meta line (`p[data-meta]`
in HTML). Any other Source, and every Output, keeps its first level-1 heading
as its title. Tables take the spreadsheet header
row and grid. Table cells keep each word whole (L626, `overflow-wrap: break-word`),
numeric cells wrap only at spaces, and a table wider than the pane scrolls sideways as before.
While a source frame's document or an Output's page is wider than its pane, it keeps
a thin scroll bar drawn in the document tokens on each axis that overflows, so a
cut-off column shows its cue (L628). A page that fits keeps the browser's own bars.
History's Before and After panes keep the cell wrap of before L626, so a table fits its pane.
A `document_v1` thread or table is refused and shows the
structured-file error: no stored revision uses them. Stable
material links open the source.

A declared `document_v1` payload renders by content type, not extension. Semantic
Sources have no syntax toggle. Other supported Sources retain their bounded
rendered/raw toggle. Initial History fills its row; revision details retain
actor, origin, and line delta. Later revisions retain Before/After. CSV,
semantic tables, and workbooks keep scoped/sticky headers, identity columns
where appropriate, wrapping sheet tabs, and accessible horizontal-scroll
buttons and position slider. The browser draws no scroll bar in the table
region, so these controls are the one horizontal scroll control (L597).
A workbook or CSV file is a spreadsheet profile root (L601, variant A). Column
letters freeze at the top and row numbers at the left; both are drawn, not
text, so they never enter a selection, a quote or the accessibility tree. The
header row is neutral and bold, with a 2 px rule, and freezes under the
letters. The first data column freezes after the row numbers. Workbook sheet
tabs sit in a spreadsheet strip under the sheet. The active tab has the page
surface, accent text, and an accent underline. The strip joins the bottom edge
of a sheet that ends in its table; after scroll controls or text it sits 8 px
below. The authored five-field catering menu aligns as a table while preserving
all source text and terms; its wide item-description column must not obscure
terms on narrow views. Non-deck HTML uses the sandboxed renderer; Markdown never
enables raw HTML.

Readable selection in a Source, saved Work, deck Preview, immutable History, or
assistant response exposes **Add to chat**: a small toolbar centred above the
first line of the selection when it fits between the 48 px top bar and that
line, and centred below the last line otherwise; it never covers the top bar,
in documents and in text fields alike (L185, L192). Passive selection sends
nothing. Unsaved Work, candidate messages, and sandboxed HTML other than a
`source_html_v1` source frame are excluded.
The toolbar disappears when its selection clears, collapses, or moves elsewhere;
it stays when the candidate tabs to it. Add
focuses the composer and creates a removable chip labelled with the file name
and revision, without the folder (L193). Successful ordinary Send consumes the
ordered chips after persistence; a structured question answer leaves them
pending.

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

An `output_html_v1` Output is edited on the page, as a deck is: Work for a
document or an email, Preview for a deck. Its selection toolbar holds **Add to
chat**, **Bold** and **Italic**; in a list item it adds **Add item** and
**Delete item**, and in a table body row **Add row** and **Delete row**. Undo and
Redo step through typing and these changes together. A paste keeps the caret
in view, as typing does: the page scrolls to it. In a table cell, Tab moves the
caret to the end of the next cell and Shift+Tab to the end of the previous one,
across rows, and the page scrolls to that caret; Tab from the last cell and
Shift+Tab from the first cell move focus out of the table. Tab moves between
cells only when the caret is collapsed: with text selected, Tab moves focus out
of the page. Outside a table, Tab moves focus as the browser does. On an
editable page, a deck's slide included, Alt+F10 moves focus to the selection
toolbar when it shows, from any cell or selection; the toolbar then acts on
that cell's row or that selection. Escape in the toolbar returns focus to the
page with the caret or selection kept, and the file stays open. A page that
cannot be edited leaves Alt+F10 to the browser.
Its **Add to chat** chip
names the document title, or the file name and revision when the title is empty.
The app draws each chart
from its table and draws it again when a cell changes. A bar chart's category
labels take a column of up to 45% of the chart width (L706). A label wider than
the column wraps at a space onto a second line, and a parenthesised group that
fits the column stays on one line; a word wider than the column ends in "…"; a
label has at most two lines. When any label wraps, every row
grows to fit two lines, so the bars stay evenly spaced. Column and line charts
keep one label line under each category. An email output shows
the mail look (L589): the subject as the title line, an avatar with the initials
of the From name, the stored From value as the sender line, **to**, **Cc** and
**Bcc** before their recipients, and the revision's save time as a line under
the last recipient. The
avatar, these words and the date are drawn as generated content, not document
text, so they never enter a selection, a quote or the text the AI Assistant
reads. In Work, a click in the empty page area under an email output's body puts
the caret at the end of the body's last element.
Every source email and email output draws its page from the email profile (mock-up variant A, L603): the platform font at 15 px, 28 px top and 40 px side padding, and the body in a 40 rem column. The look's font family does not reach it. Older-format emails keep the app's page. A stored source email keeps its own type. A stored email output keeps its own rules on its page or inside it, and its body type gives way (L605).
A source email shows the same look with no reply bar; a To named `[You]` shows as **to me**, any other To as **to** and its value, and a stored date shows as a line under the last recipient.
An older-format email (`document_v1`, presentation `email`) takes the same look (L594) in its read-only views, as a source email does. They show the stored date as that line. Its header is an email profile root: it draws from the document tokens and the session's look, as a source email and an email output do, not from the app's tokens (L601).
The date line starts under the sender text and is never a right-hand column, in every pane width (L595). Sender and recipient values break only between words; one word breaks inside only when it alone is wider than the line. A sender continuation starts under the sender, and a recipient continuation starts under its value, after the drawn label.
While an `output_html_v1` email is edited, an empty Cc or Bcc row shows; its
read-only views and History hide it. In Work, an empty field of an email, document or deck
output shows no mark. It keeps its row, one line of height and the hover
outline (L586). A refused output save or Assistant change shows the message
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

Every other rule, such as a `css_*`, `svg_*`, `slide_*` or `notes_*` rule, a
structure rule or `attribute_size`, shows the fallback. After a save or an
Assistant update, a deck slide whose text runs further past its frame than
before shows **Text runs past the bottom of slide {n}. Shorten it so it fits.**
as a warning; the save stands (H16). One warning names every such slide, as in
**slides 2, 3 and 5**.

An Output file that cannot be shown reads **This file can’t be shown, reload the
workspace.**

A `source_html_v1` Source renders in a sandboxed frame with no tabs and no Save.
A text selection in the frame exposes **Add to chat**, placed by the same rule as
in documents. Its chip names the source title, or the file name and revision
when the title is empty. A source that fails to
open after two automatic resets shows **This source didn’t open, please
reload.** with **Reload** (H20). Reload rebuilds only that frame.

Outputs and `source_html_v1` Sources follow the app theme through the document
tokens (H10). Stored files name the tokens only;
[doc-theme-tokens.ts](apps/app/components/candidate/cowork/doc-theme-tokens.ts)
holds the values, and the token rule also sets `color-scheme` to the theme:

| Token | Light | Dark |
| --- | --- | --- |
| `--doc-bg` | `#ffffff` | `#23211d` |
| `--doc-fg` | `#1f2633` | `#ebe9e4` |
| `--doc-muted` | `#5b6475` | `#a7a39a` |
| `--doc-rule` | `#dde1e7` | `#3a3833` |
| `--doc-surface` | `#f3f5f8` | `#2e2c27` |
| `--doc-accent` | `#1d5a43` | `#5fbf9a` |
| `--doc-accent-fill` | `#1d5a43` | `#24503f` |
| `--doc-on-accent` | `#ffffff` | `#e6f2ec` |
| `--chart-1` | `#2a78d6` | `#3987e5` |
| `--chart-2` | `#eb6834` | `#d95926` |
| `--chart-3` | `#1baf7a` | `#199e70` |
| `--chart-4` | `#eda100` | `#c98500` |
| `--chart-5` | `#e87ba4` | `#d55181` |
| `--chart-6` | `#008300` | `#008300` |

`--doc-fg`, `--doc-muted` and `--doc-accent` reach at least 5.4:1 on `--doc-bg`
and `--doc-surface`, and `--doc-on-accent` reaches 7.9:1 on `--doc-accent-fill`,
in both themes (WCAG AA).

A session whose brief carries a look (`policy.cowork_brief.look`, frozen from
`flow_config.look`, L602) replaces the three accent values in both themes for
its Outputs, Sources and older-format emails. The server checks that a look adds
no token pair that the output validator refuses
([document-looks.md](architecture/document-looks.md)). A session frozen with
the retired named accent gets the same six values (L582); the server reads that
name from the `AIW_LEGACY_DOCUMENT_ACCENT` setting. The look's optional
font family is the font of the document and spreadsheet profiles: document
Sources, older-format documents, workbooks, CSV files, and an Output whose own
stylesheet sets no font. The email profile does not draw it. A brief with an unknown look
shape blocks the workspace.

A look's optional house style (L621, L623, owner pick style B) keeps the
profile's type sizes, spacing and soft grid lines. On a document Source and
a document Output (L624, owner pick A), section headings take the accent and a 1 px accent rule, header cells take the
accent fill with on-accent text, and even body rows take the surface. On a
workbook or CSV Source, the header row takes the accent fill with bold on-accent
text, even body rows take the surface in a table without highlights, and a
body cell whose trimmed text matches a rule takes that rule's fill for the
theme or bold accent text. The frozen first column takes its row's or cell's
color and stays opaque. A document Output whose stored HTML declares a color or
background, in its stylesheet or a style attribute, draws without the house
style. Email, deck, workbook and CSV Outputs do not take it
([document-looks.md](architecture/document-looks.md) § House style).

A stored deck that cannot be shown reads **This deck can’t be shown, reload the
workspace.** in the Candidate Workspace. The employer report shows **This deck could
not be displayed. Its submitted text follows.** and then the deck's submitted text.
The two surfaces never share this copy (L199). The employer report shows every
submitted deliverable, including a plain-text one beside a deck.

### Panels and deliverables

Task → conversation → Files → active file are peer resizable panels. Their pixel
minima are 220, 320, 192, and 320. The task brief and Files sit on the canvas
without borders. The conversation and the open file float as cards: the card
surface, a 16 px radius, and the soft shadow, with 8 px gaps and an 8 px inset
from the bottom and right, also with Files collapsed. The top bar has no
divider (L609). Section labels
(Objective, Deliverables, Progress, Outputs, Sources) are 13 px semibold
sentence case in the body color. Files rows and deliverable slots have an 8 px
radius. The three-panel group has a 768 px minimum; the four-panel group has a
1100 px minimum and scrolls horizontally on narrower viewports. Task
instructions scroll independently above slots and Submit; long slot lists have
their own bounded scroll region. Separators use the shared accessible primitive
and do not emit evaluation telemetry.

Opening a file preserves the conversation and its scroll position. A Files row
or Objective link shows the file at once from the loaded workspace copy (L184).
The server still records each open; if that read fails, the pane shows the error
over the open file. Only an Output loads History. The preview
opens wide enough for prose; resizing it can draw space from the conversation
without stranding a panel or handle at zero width. Its mounting follows the open
file, not the navigator's collapsed state. Opening the file that is already open,
from the Files rail or a change card receipt, re-reads it and moves focus to its
**Close** control; with unsaved changes it only moves focus.

For a deck, the file pane opens at half the workspace width.
The candidate drags the handles for more space.

**Close** closes only the file, returns focus to its row, and leaves the
navigator open. The top-bar **Files** toggle separately opens/closes the navigator
and never resurrects a dismissed file. Switching or closing dirty Work requires
**Keep editing** or an explicit discard decision.

Each deliverable slot stacks its label, type icon, and linked basename. Seeded
drafts arrive linked. Every slot opens the shared radio dialog at any time. The
dialog lists eligible Outputs with the type icon of the Outputs list, revision,
and time, preselects the current link, and confirms with **Link**. Its title
keeps clear of the close button. One file fills one slot: a file linked
to another deliverable is listed as a disabled row with **Linked to {slot}**.
Linking replaces the prior selection and shows pending/error states. A link the
server refuses shows **This file is already linked to another deliverable.** and
re-reads the deliverables.

**Submit** is 36 px tall with a 10 px radius. It is terminal and never gated on
content, but it needs every slot linked. Do not add readiness counters, content
advice, uploads, or arbitrary file pickers.

- If a slot is unlinked, Submit opens the linking dialog for the first unlinked
  slot. Each confirm links its slot and opens the next unlinked slot; only the
  last confirm reads Submit, and it links and submits. In flight, a link step
  keeps **Link** with a spinner. The step that submits shows **Submitting…**,
  and the Submit button shows **Submitting…** with a spinner until the submit
  settles.
- Otherwise the confirmation lists mappings by basename and requires a second
  explicit submission action.
- When the server refuses a submit because a slot is unlinked, the page
  re-reads the slots and opens the linking dialog without an error. When it
  refuses two slots that hold one file, the confirmation shows the refused-link
  sentence. When it refuses a submit because a file or a link changed during
  it, the confirmation shows **The workspace request could not be completed.**,
  never the code, and Submit can run again.
- The API response decides acceptance. A selection change clears a rejection
  tied to the old projection.

The header has one server-derived live `MM:SS` countdown, updated once per
second. It is a pill on the card surface with the soft shadow; at 10 minutes it
takes the warning tint and at 5 minutes the error tint. Do not duplicate it or
add an In progress badge. Terminal sessions retain readable conversation and
previews but remove composer, restore, and linking. Unknown session states or
contradictory deliverable projections fail closed.

At 5:00 and at 1:00 left, a notice line shows under the top bar (L614): **5
minutes left. At 0:00 the task closes and submits your saved work.**, then the
same sentence for 1 minute. It reads the countdown's server-anchored deadline.
It has the error tint, a 10 px radius, and a clock icon, and it pushes the panes
down; it never covers the composer or a file. Its **Close** control hides it
until the next threshold and moves focus to the timer. The line never takes
focus. When the timer crosses 5:00 or 1:00, a polite status region announces
the line once; a line that shows when the workspace loads may not be
announced. No line shows before the deadline is anchored, without a
time limit, on a read-only workspace, or at 0:00. A person who loads the
workspace with less time left sees the matching line at once.

At the deadline the server refuses every working change, and the next
candidate read submits the last saved state; an empty deliverable stays empty
(L616). When this visit saw a `running` poll on a workspace that can change and
the progress poll then reports `timebox_state` `expired`, a dialog says **Your
saved work was submitted.** (L615). The dialog has no other text and one
action, the submitted footer's link: **View your feedback**, or **Continue** in
the self-reflection arm. The text and the action are centered (L642). It stays shut while a manual Submit runs or after it
succeeds, and for a session that was already over when the visit began. A
missing or unknown `timebox_state` blocks the workspace, as a bad deadline
does.

### Dictation

The [dictation control](apps/app/components/candidate/cowork/inline-dictation.tsx)
follows the server's effective mode. Off hides the mic. Enabled Record → Stop
transcribes into the existing unsent draft, preserving typed text. The candidate
can edit, cancel back to the typed draft, or Send; transcription never sends.

Browser-denied or unsupported microphones quietly disable the control with
**Microphone blocked in browser settings**, without a banner or layout shift.
The blocked button stays in the tab order and exposes the reason as its accessible description.
When a candidate returns to a preserved workspace after an interrupted capture or transcription, the composer accepts typing and a new recording. The typed draft stays in place.
Use supported Permissions API updates in both directions; unsupported queries
retain click-driven permission handling. An unanswered starting request times
out after 20 seconds as a retryable failure, not a blocked-permission claim.
Empty audio and provider failures preserve typed work and expose a recoverable
error. Retention and scoring exclusion follow
[the dictation boundary](architecture/candidate-runtime.md#telemetry-and-dictation).

### Workspace tour

The first-task tour appears only for a fresh session with no candidate messages
or candidate-touched outputs, determined from revision provenance. A local seen
flag is written when it appears; clearing site data can show it again only while
the session is still fresh. Resumed work must not trigger it.

The first spotlight teaches Task + Objective. The backdrop dims everything else,
absorbs outside presses, and traps focus; Skip, Done, and Esc end it. A
spotlight on a whole floating card (the open file) lights the card's own box
and corners with no halo; every other anchor gets an 8 px halo.

The tour has seven steps; no step sits on the request email (L592). The AI
Assistant step lights the composer, rings + with an accent outline, and says
**Work with the AI Assistant here. It reads only the files you attach with +.**

Two steps are do-it steps the candidate performs on one output (L183): opening
it from its own Files row, and typing in it in Work. The output is the one
linked to the email deliverable, else the first output that is not a deck.

- On those steps the dim passes the pointer through to the spotlighted anchor
  alone — four shields on the same box swallow every other press — and the
  popup drops its focus trap so the row and the editor are reachable. Esc still
  ends the tour, from inside the editor too.
- While a do-it step is up, every other file row and the preview's close
  control are inert, so neither pointer nor keyboard can move a step's anchor.
- The open step shows no Next until its file is open — the row click is the
  only way on — and then waits on Next with the file on screen. On the edit
  step the candidate types in that same open file, and Next stays disabled
  until they have typed. The edit step puts the caret at the end of the file's
  body: the text editor's text, or on an output page the last element of an
  email's body or of a document's `main`.
- Both steps use the already-loaded artifacts, so no candidate file-open
  evidence is recorded.
- The do-it steps' draft is a throwaway: from the open step on, Save and
  Ctrl/Cmd+S are held, Next carries the draft into the edit step, and leaving
  the do-it steps by any route discards it on the client, leaving the saved
  content on screen and the session as fresh as it was.

Missing artifacts omit those steps; loading failures offer Retry/Skip. The last
step spotlights the Deliverables list and Submit together, on one anchor: it
asks for a link per deliverable when selection is needed, and otherwise names
the list and asks to submit before the timer runs out.

## 9. Assessment entry and reflection

### Entry

The launch page puts the whole column on one paper sheet (L609): the card
surface, a 1 px hairline border, a 20 px radius, 760 px wide, with 56/64/48 px
padding and a 28 px gap. One hairline separates the task paragraphs from the
feedback paragraphs. Its bare 86 × 86 px logo sits with **Cornell AI-Ready
Workforce Initiative Simulation Center**. Title is 36 px, weight 500, line
height 1.2, tracking -0.02em. Approved body copy is 17 px at 1.65 line height
with label color and `gap-3` within the two paragraph groups. Keep the task
paragraphs, feedback paragraph, and four skill terms. **The AI Assistant reads
only the sources you attach. Use + or drag a file from Files.** (L350) is its
own paragraph after the paragraph that introduces the AI assistant. **Begin the
simulation** is a full-width POST button, 48 px tall with a 12 px radius. There
are no added section headings, intake fields, or consent block. The resume view
(**Welcome back**) uses the same sheet at 520 px wide with 48 px padding, and its
button matches Begin. The minimal launch view keeps its own layout.

### Unsupported browser

A browser below the Next.js minimum (Chrome and Edge 111, Firefox 111, Safari
16.4) sees only the unsupported-browser card on every route (L319). The heading
is **Your browser is too old for the study.** and the body is **Please use the
latest version of Chrome, Edge, Firefox, or Safari, and try again.** The card
uses the link-unavailable layout. An inline ES5 script in the root layout makes
the check before hydration, without the app bundle. The card carries the root
register's token values as inline literals, so it renders without the app
stylesheet, and it follows the resolved theme. Supported browsers see no change.

### Between-task reflection and bonus

Both arms use one bordered reflection card with two auto-growing boxes,
**What you did well** and **What to improve next**. Each requires 100–2,500
trimmed characters. Show `n / 100 characters minimum` from empty until the
minimum is met, and `n / 2500` from 2,000. Keep draft recovery and server-recorded
read-only answers; do not replace these with per-dimension answer boxes.

The control page has a dimension-invitation card with the exact line **If you
like, you can use these AI fluency dimensions in your reflection below.** It lists
the four process dimensions as label/subtitle rows with definition controls and
no score, band, or chip. Treatment keeps the feedback report, then **Reflect on
Task 1**, the approved reflection lead line, a Reflect navigation pill, and the
same boxes.

Below the boxes, both arms show the required five-option usefulness question in
[the assessment protocol](spec.md#between-task-conditions) on a subtle surface.
Selection uses accent fill and inverted text. No free-text comment is added.

Each page has one **Begin Task 2**; there is no between-task Submit. It is
disabled only while a save or launch runs (L282). A press checks every gap before
it saves anything. A press with a gap records nothing, shows each gap's inline
error, and moves focus to the first gap. The question's error is **Answer the
question about the feedback.** under the options. A ruby-tint alert under the
button row lists the gaps in page order after **To begin Task 2:**. After the
first press, the list follows the page as gaps close and goes away when none
remain. Recording or launch failures leave the page usable with an inline error.
Terminal reports retain their own usefulness Submit and completion-code gate.

Bonus-enabled pages place the exact approved reminder directly under the overall
score, in an attached accent-tint band with heading color and **$2 bonus** bold
and underlined. When `bonus_reminder_variant` is `keep`, the band shows the
approved keep text instead. Treatment puts it before the summary box. Control
uses the same 760 px report track and waits for scoring before opening reflection.
Its wait card is the self_reflection wait card (§4 Moves report) and uses the
shared three-step status payload. Wait cards in both arms use the narrower
672 px column. Failed scoring shows the sanitized error. When the score gate
applies, a Begin Task 2 press lists **Contact support about your Task 1
score.** first and focuses that error. Control without the bonus flag can
reflect and continue without that gate. Displayed scores keep whole-number
rounding; unrounded bonus calculations stay in the run CSV.

## 10. Change verification

UI work follows [AGENTS.md](AGENTS.md). Inspect the owning contract and shared
primitives, and present substantive wording or design options for selection. Verify layout, panel resizing, keyboard
interaction, and before/after visuals in a visible headed browser; component
tests and panel mocks do not replace that check. Update this contract when an
approved change alters its rules; do not append a release-history paragraph.
`make e2e` runs the default journeys headless in Chromium, then the journeys
tagged `cross-browser` in WebKit on their own stack start (L635). A missing
WebKit fails the run, and the message names `npx @e2e-dev/web install webkit`.
