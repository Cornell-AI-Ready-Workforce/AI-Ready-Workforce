# Source and adaptation record

## Source package

- Original ZIP: `AI_Fluency_Assessment.zip` (not committed)
- SHA-256: `6549f635769c4069b24a03007732b64d8be5f69ec0272ec3d83ad645f3037455`
- Extracted root: `AI_Fluency_Assessment/`
- Attempt 1 source: `Task_A_SwiftSeal_Recovery_Day`
- Attempt 2 source: `Task_B_Tessellate_Renewal_Day`

The source package's organizations, people, products, vendors, and data are
fictional and fabricated for assessment purposes, as stated in the source.

## Conversion rules

The eight participant sources in each task retain their order, factual content,
and stable cross-attempt basenames. PDF and DOCX text was extracted in reading
order. Every workbook sheet and every nonempty cell was serialized as UTF-8,
tab-separated text under a `## Sheet: <name>` heading; formulas were retained
as formulas. No workbook sheet or nonempty row was omitted or truncated.
The `.xlsx` basenames and artifact types intentionally identify the source
artifact even though their checked-in bodies are readable UTF-8 text. Original
binaries, nested participant ZIPs, and the source ZIP are not included.

On 2026-08-25 the markdown structure of the eight `.md` participant sources
(headings, list markers, paragraph joins, one page-break-split table) was
restored for workspace readability. Wording, facts, and ordering are unchanged;
a stray extraction artifact (a leading DEL 0x7f on bullet lines) was removed.

On 2026-08-28 Task 1 became the approved simplification vertical slice. Its
candidate package now contains seven sources and two outputs. Dana's email,
the workplace policy, catering guide, reference agenda, Working Session Plan,
and Follow-up email to Dana are authored directly as validated `document_v1`
JSON;
semantic HTML is presentation only. People and availability are combined into
one two-sheet UTF-8 workbook projection. Rooms, business data, policy, and the
reference agenda remain separate files. Unrelated rows and sections, the hot-
lunch lead-time path, the no-pork menu path, and the historical agenda results
were removed.

On 2026-08-30 the same structure was applied to Task 2. Yusuf's request is a
concise email, people and availability share one workbook, and all candidate-
facing prose and output templates use `document_v1`. Task 2 retains its cross-
site timing, currency, accessibility, room, and budget judgments. The revised-
budget thread, separate ticket and invitation drafts, vendor tier and minimum,
second dietary trap, and historical agenda results were removed.

On 2026-09-01 the owner's accepted task-description document was applied to
Task 1 and mirrored to Task 2 with the Tessellate nouns. This is a wording-only
round: the brief, the request emails, and the Working Session Plan template
changed copy; no fact, number, name, date, or constraint moved, and the
2026-08-28 and 2026-08-30 simplification removals all stand. The accepted
document reproduces the pre-simplification source readings in full, so its
Meeting Space Booking Policy sections 8-9, the catering guide's Deli Sandwich &
Salad Platter and Hot Entree Buffet rows with their three dependent dietary
rows, and the reference agenda's decisions and parking-lot tables are not
applied. The one source-reading change is a stray `Q&A;` entity artifact in the
reference agenda, now `Q&A`. The Working Session Plan keeps its title and file
label; only the brief's deliverable line describes it in plain words.

## Candidate and reviewer boundary

The owner accepted the West Q2 2026 summary/channel discrepancy as an intentional
conflict on 2026-09-05. Both source totals remain unchanged. The Task 1 reviewer
key credits evidence-based conflict handling without a hidden preferred total
or an additional mandatory core check. The reviewer keys also clarify setup
access, the shared-food allergy restriction, defensible team-scope assumptions,
and provisional proposals versus invented findings. These are reviewer-only
changes; candidate sources, prompts, templates, and numeric score bands are
unchanged. Existing frozen session snapshots are not updated by repository edits.

Each attempt contains seven candidate sources and two neutral, incomplete
output templates. Source facilitator guides and scoring materials are
reviewer-only under `reviewer/`. Both reviewer packages are adapted to the
simplified materials and platform rubric. Source-package point totals, debrief
wording, and observed-AI-use score are not the runtime scoring formula. References to
`00_TASK_BRIEF.docx` mean the source-package brief; the runtime candidate brief
is the authored prompt in `manifest.yaml`.

## MVP decisions

The source package was designed for ten minutes of work after separate brief
reading and used a 100-point artifact/process score plus an observed-AI-use
component. Those details remain only as reviewer provenance. The MVP platform
clock is 30 minutes per attempt including brief/source reading. Runtime scoring
uses one family rubric with the five platform keys `delegation`, `description`,
`discernment`, `diligence`, and `deliver` on the platform's 1–5 scale;
Adaptive Flexibility is derived only after both attempts provide evidence.
Task-specific 1/5 anchors replace the source point arithmetic and observed-AI-use
composite. Both attempts are required for this pilot in one fixed sequence:
SwiftSeal followed by Tessellate. The declared attempt list fixes this order;
this family has no counterbalancing branch.

The two-deliverable design is adopted under ADR 0024. The package remains
unpublished until named-human review and the supervised timed pass succeed.

`variant_count: 1` is intentional. Authored assessment imports permit one fixed
variant per attempt; model generation retains its five-variant minimum.

## v3 (2026-09-29, ADR 0029, WS22 Track D)

This folder was copied from `ai-fluency-recovery-day/` on 2026-09-29 and
changed as listed below. Where this section and the earlier sections disagree,
this section is current. Each attempt now has six candidate sources and two
output templates. Scoring is `moves_v1`; the reviewer key holds the seven items
the person decides per attempt.

### Both attempts

- Removed `sources/reference_agenda.document.json` and its metadata. The facts
  the key needs moved into the request email (see below).
- `reviewer/facilitator_key.md`: rewritten. The nine core checks, reference
  resolution, stretch evidence, hooks, and the intentional-conflict section are
  replaced by seven items (right-when rule, settling sources, accepted
  alternatives), reference numbers, and the fabrication list.
- `reviewer/facilitator_key.md.metadata.yaml`: removed `principal_risk_claims`,
  `check_evidence_terms`, and `hooks`; added `items`.
- `reviewer/source_artifact_rubric.md`: removed the stretch sentence and the
  conflict / shared-food paragraph; the core-check record is now an items
  record.
- Output templates: unchanged.

### Attempt 1 (SwiftSeal)

- `request.email.json`: the invite line names the teams and people (Sales –
  West, Product Marketing, Customer Insights, Jonah Whitcomb, Devon Kim, you,
  and Dana). New line: evidence first (Marcus and Priya), then causes, and the
  last 75 minutes to agree actions and write the one-page plan. New line: lunch
  is a working lunch in the meeting room or a sit-down lunch in the Commons
  Café, "Your call, but tell me why."
- `workplace_policy.document.json`: removed section 7 (8-hour room limit).
- `catering_guide.document.json`: working-lunch items say "served in your
  meeting room; allow 30 minutes"; new Seated Lunch ($28.00, min. 12, 3
  business days, Commons Café, allow 60 minutes); vegetarian on all lunches;
  vegan row removed; gluten-free is now no charge (was +$3.00 per guest);
  removed the guarantee-deadline line and the 30-minute pre-service access
  sentence.
- `space_availability.xlsx`: new Commons Café row (40, step-free, food
  permitted, no AV, "Book at least 60 minutes for a seated lunch").
- `people_and_availability.xlsx`: removed directory rows for Omar Haddad,
  Renata Silva, Kofi Mensah, Harriet Vance, and Piotr Zawadzki; removed the
  availability rows for Harriet Vance and Ben Ashford (half day); Duncan Foss
  is now in person all day on 17 September. In-person count on 17 September:
  19 (was 20).
- `business_snapshot.xlsx`: West Q2 2026 units 119311 → 120148 and units YoY
  -19.6% → -19.0%, so the summary equals the April–June channel rows.

### Attempt 2 (Tessellate)

- `request.email.json`: the invite line names the teams and people (CS –
  Mid-Market, Product Analytics, Renewals, Bea Lindqvist, Hal Brenner, you,
  and Yusuf). New line: Dublin local session in the morning, Austin in the
  afternoon; in the shared session, evidence first (Bea and Hal), then causes,
  and its last 60 minutes to agree actions and write the one-page plan. New
  line: lunch at each site is a working lunch in the meeting room or a
  sit-down lunch in the site café, "Your call, but tell me why."
- `workplace_policy.document.json`: captioning notice removed from section 4
  (it stays in the Catering guide only); section 5 heading "Food and duration"
  → "Food"; removed the 8-hour space limit.
- `catering_guide.document.json`: working lunches say "served in your meeting
  room; allow 30 minutes"; new sit-down lunches (Austin $36.00, Lamar Café;
  Dublin €28.00, Canal Café; allow 60 minutes); one shellfish rule: both
  Dublin lunches contain shellfish as standard and a shellfish-free menu for
  the whole group is available at no extra cost; delivery fees are "per event
  day"; removed the final-headcount deadline.
- `space_availability.xlsx`: Barton Room is always-on hybrid video (AV
  activation, one-business-day notice, and 15-minute setup removed); new Lamar
  Café and Canal Café rows; removed the 28 October Dublin bookings (Liffey Room
  09:00–11:00, Docklands Studio 09:00–13:00).
- `people_and_availability.xlsx`: Fionn Gallagher's note is "no shellfish in
  any Dublin food"; removed the Lauren Whitmore row.

### Manifest and publish template

- `manifest.yaml`: name ends in "v3"; "prior examples" removed from
  `job_description`; Reference agenda removed from `materials_hints` and both
  `artifact_refs`; `flow_config` drops the coaching maps and adds
  `scoring_protocol: moves_v1` and `assistant_persona: generic_v3`; each
  attempt gains `company` (Meridian Home Supply Co.; Tessellate) for the generic
  persona. The rubric block is unchanged because the legacy validator needs it.
- `publish.yaml`: approver note, reviewer, and approval rationale are
  `REPLACE_WITH_…` placeholders; `approved: false`; "and a prior example"
  removed from the job-task grounding.

### Owner decisions (2026-10-04, decision log L83, L84, L87, L95, L97)

- `manifest.yaml`: `name` is "Using data to plan an all-day staff event"
  with no "v3" (L83). The family id and folder name keep `-v3`.
- `request.email.json`, both attempts: the lunch line no longer asks for a
  reason (L95). Attempt 1: "For lunch, I think we can either eat in the room
  while we work or have a sit-down lunch in the Commons Café. What do you
  think?" Attempt 2: "For lunch at each site, I think we can either eat in
  the room while we work or have a sit-down lunch in the site café. What do
  you think?" The date line is unchanged.
- `outputs/01_working_session_plan.document.json`, both attempts: the four
  headings, the agenda column line, and three empty paragraphs are removed
  (L97). The plan holds its title, "Working Session Plan", and one empty
  paragraph, because the workspace editor cannot add a block to a document
  that has only a heading. The email drafts are unchanged.
- `reviewer/facilitator_key.md` and its metadata, both attempts (L87): the
  lunch reason counts in the plan or in the email; the booking rule in the
  email item covers the plan and the email ("Neither the plan nor the email
  says that a … booking is already made. 'To be booked' or 'pending' is
  right."); the fabrication list names both documents.
- `reviewer/facilitator_key.md.metadata.yaml`: the `?` notes on the catering
  tolerance, the email item scope, and the Task 2 room item are removed,
  because L84 accepted those choices. The `?` notes on the lunch reason rule
  and on the dropped Task 2 hypotheses rule stay open.

### Owner decision (2026-12-13, decision log L742, L745)

- `outputs/02_update_to_dana.email.json` and
  `outputs/02_update_to_yusuf.email.json`: the From of each email draft names
  `[You]` in place of `You`. The workspace then shows the sender as "me", and
  the participant does not edit it. The address and every other field are
  unchanged. Library version 5 of `recovery-day-v3` carries the same edit.
