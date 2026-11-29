# Instruments and evidence

Status: canonical | Last verified: 2026-11-24 (no partner name in the alias sentence; L711/L712: session detail returns library scenario slug; L710: summary-conversion refusal code renamed; L708: narrow workspace progress read; L702: unread assistant policy keys removed; document_v1 writes retired; stored readers unchanged)

Library assignments (L599/L600) retain immutable copy families. A follow-latest push creates a new copy and moves the run.
Each session keeps its frozen instrument and scoring unit. Later tasks use their source session's copy, even after another push.
The original copy remains published and launchable. Pinned assignments keep their family, run and entry.
`GET /v1/sessions/{session_id}` resolves `scenario_slug` through the session family's copy in the authenticated tenant.
The slug survives removal of the assignment. A family without a copy returns `null`.

## Authoring and frozen instruments

Generator intake persists tenant-scoped turns and structured slots. Clarifying
questions are deterministic. Summarization requires the minimum resolved fields
and atomically creates the pack and conversation link. An operation ledger
records unique tenant/operation/idempotency key, request fingerprint, and created
resource; replay returns the resource, while changed payload reuse returns 409.

Model generation and authored-manifest import converge on validation and human
approval. Authored mode branches before model or memory access, allows 1–20
fixed variants instead of the model path's 5–20, and emits no invented model
lineage. Generated and authored packs begin as drafts. Placeholder material or a
missing named-human approver blocks publication; import alone never publishes.

A generated near-transfer form (Form B,
[generate_job_materials.py](../apps/api/app/services/generate_job_materials.py))
changes surface facts in every material except the AI-use policy: it rotates
digits, swaps a fixed word list and adds a framing paragraph. In
`output_html_v1` and `source_html_v1` materials it changes only reader text:
text nodes outside `script`, `style` and template contents, and the numbers
(not the strings or keys) in source data blocks. Markup, attributes,
stylesheets and scripts keep their content, and the result must pass its
format validator. A source gets the framing paragraph as the first child of
`body`. An output gets none, because it is the candidate's file and its text is
scored. Form B replaces `source_checked_sha256`: a source without a script
gets a new static stamp, and a source with one loses it, so the pack refuses
validation (`source_unchecked`) until the pack build check runs again
([source-html-v1.md](source-html-v1.md) § Pack-build checks).

Publish validates every attempt's variant, rubric, template, source pack, and
named material reference. An authored variant is checked only against the pack
it can receive. Filename references must resolve to that attempt's source
materials, declared deliverable filenames, or compiled datasets; internal
underscore-bearing deliverable IDs are not candidate-facing filenames.

A `source_html_v1` material is an `html` artifact and never an AI draft. It
must pass the static checks and carry the current stamp of the pack build
checker ([check_source_html.py](../apps/api/scripts/check_source_html.py)).
Pack validation refuses a source that breaks one of these rules with
`source_pack_material_source_invalid:<attempt>:<material>:<rule>`
([source-html-v1.md](source-html-v1.md) § Pack build checker).

Session creation copies a complete `instrument_snapshot`: prompt and selected
variant, material bodies, exact rubric and owner provenance, case specification,
flow and attempt (including `flow_config.assistant_persona` and the attempt's
`company`), template identity, and session scoring policy. A family with a
scenario scoring unit adds `scoring_unit`: the unit and its `unit_sha256` (L537,
[scoring](scoring.md#scenario-scoring-units)). Workspace,
scoring, oral, and analytics consumers read that snapshot, not mutable authoring
rows. Missing, malformed, or cross-tenant instruments fail explicitly.
`snapshot_scoring_unit` refuses a malformed unit
(`session_instrument_snapshot_malformed:scoring_unit`) and a unit whose bytes
differ from its `unit_sha256` (`session_instrument_snapshot_integrity_mismatch:scoring_unit`).
The session repository validates the snapshot envelope and the full case schema at the
first write, under its row lock. It requires a frozen case ID, a title of at most 255
characters without NUL, and a literal `case.tenant_id` equal to the session tenant. It copies
the case ID, title and assessment format to `sessions.instrument_case_id`,
`instrument_case_title` and `instrument_assessment_format`, and keeps the snapshot JSON
unchanged. A later write fills these columns when a row has none: the previous image
writes such rows during a roll. From the first rollout one-shot to the validate step,
a database trigger also derives these columns from the snapshot on every session write.
Prompt Lab rebuilds the columns from the remapped
snapshot when it restores a scratch session.
An assessment launch and staff session creation (`POST /v1/sessions`) insert the
session in one transaction that holds the family row `FOR SHARE`. The insert refuses
with `launch_family_changed` (409, retryable) when the family's
`flow_config.scoring_protocol` or `scoring_binding` changed after the caller read
the family. The retry builds a new snapshot. A one-shot that updates the family
`FOR UPDATE` therefore sees every session that froze the old keys.
After that check, the insert refuses a family on a retired scoring protocol with 409
`scoring_protocol_retired:<protocol>` (L541). Launch refuses it earlier, before its condition draw.

Runtime stages must belong to the frozen flow. Candidate Workspace requires
assistant collaboration and rejects a switch to `assessment_no_ai`. Its
[assistant policy](../apps/api/app/policies/assistant_policy.yaml) blocks no
request: request blocking is retired, and the file holds no blocking setting
(L702). The generic_v3 assistant's
input holds no reviewer-only material (L57), so code does not read, rewrite, or
cut its output for banned phrases (L218); the legacy assistant paths keep their
leakage check.

Curation edits generated/change-requested content. A published family is
updated through one activation request that carries the complete family
(authored content, flow, source packs, rubric binding):

- The request is validated in memory first, including the cowork brief, every material reference, and the template identity against the registered template set. An unknown template is refused at activation and at generation, never launched with a generic flow.
- The request's `flow_config` is a new flow config: an omitted `allow_single_attempt` is false (L572). A stored family without the key reads true.
- Rubric, family, packs, and audit entry are then written in one tenant-scoped transaction with the family row locked.
- Activation refuses to remove an attempt that an open assessment run still references. It refuses a swapped attempt whose rubric equals the family rubric or belongs to another tenant. It refuses a family whose rubric has no owner with 400 `activation_rubric_global`.
- Each successful activation increments the family's integer `version` and stamps `activated_at`; sessions freeze both into the instrument snapshot and research exports carry them.
- The family stores its scenario scoring unit in `task_families.scoring_config`, where `{}` means no unit (L537). No family read or activation request carries the unit; the operator bundle export does. In the API, only a scenario bundle import or push sets it; review, publication, activation and scenario assignment keep it. Launch, preview and staff session creation refuse a family without a unit, and `insert_launch_session` refuses a fresh snapshot without one, with 409 `scoring_unit_required` ([scoring units](scoring.md#scenario-scoring-units)).
- Launch reads the family, packs, and rubric in one consistent read (`REPEATABLE READ` on PostgreSQL). Updates never mutate a running session's frozen materials. Minting creates genuinely new families.

Implementation: [generation](../apps/api/app/services/generation.py),
[source packs](../apps/api/app/services/source_packs.py), and
[manifest tools](../examples/assessments).

## Material formats

`flow_config.look` is validated at authoring and frozen into each new session's
instrument snapshot. The snapshot brief emits its accent palettes and optional
font as `policy.cowork_brief.look`; later family edits do not affect it.
New authoring refuses `document_accent`. Stored family reads and reverts normalize
the retired named alias; frozen snapshots also keep their reader
([document looks](document-looks.md)).

New families store their materials in the HTML formats (H34).
`flow_config.material_formats` records the choice for each family:

- `html_v1`: curation, family sync and the generator convert the materials.
- `as_authored`: the materials keep the formats they are written in, for
  example Markdown and `deck_html_v1`. This does not permit `document_v1`.
- No value: the family was created before H34. Its materials stay as authored,
  and reads return no value.

Every family that the API creates (generator intake, which `mint-variant` and
`import-authored-assessment` use, and case generation) records `html_v1` unless
the request's `flow_config.material_formats` is `as_authored`. Case generation
takes no flow configuration, so it always records `html_v1`. Source-pack writes
through the API store supported materials as sent. New materials cannot use
`document_v1`. Bundle import, push and check, activation, curation and sync
refuse it with the material path and `convert_material`. Stored snapshots
and revisions keep their read bytes and are not migrated. A scenario bundle import or push does
not convert materials: it refuses a bundle that declares `html_v1` and holds a
material that the converter would convert (422 `bundle_invalid`). The
generator-smoke and deck-smoke samples keep their declared format policy;
their document materials use HTML.

The [converter](../apps/api/app/content/material_conversion.py) is
deterministic. It maps each candidate-visible material:

- A deliverable or an AI draft in Markdown or `document_v1` becomes
  `output_html_v1` in its profile template
  (`app/resources/output_templates/`): `email` for an email, else `document`.
  A Markdown email (`presentation_type: email`) takes its fields from its
  leading `From:`, `To:`, `Cc:`, `Bcc:`, `Subject:` and `Date:` lines, as a
  draft does; an email source reads the same lines (below). A draft's `Date:` line has no field, because the output
  email's date is system-owned.
- A `deck_html_v1` deck becomes the `deck` profile. Slides, layouts, text and
  data-ids stay. The template stylesheet replaces the deck stylesheet and its
  `style` attributes. Rows get the IDs the contract requires, a two-column
  slide gets the template's grid wrapper, and a slide without notes gets an
  empty notes element.
- Any other Markdown or `document_v1` material becomes a static
  `source_html_v1` document: the strict head prefix, one stylesheet that uses
  only theme tokens, and no script. An email source, Markdown or `document_v1`,
  becomes the source email form (L589, [source-html-v1.md](source-html-v1.md)):
  its fields in the order from, to, cc, bcc, date, subject, then the body.
  Conversion needs `From`, `To` and `Subject`. A refusal names the rule, the
  field and the material, for example
  `material_conversion_invalid:source_email_field_missing:from:<material_id>`.
- A scoring access marker (`content_mode` `full` or `summary`) names no
  format, so a Markdown material under one still needs conversion, and an
  `html_v1` bundle that holds it is refused. A `full` material converts:
  scoring reads its new format id as full access
  (`_candidate_content_mode` in `app/projections/scoring_input.py`). A
  `summary` material is refused
  (`material_conversion_summary_access:format_id_would_grant_full_access:<material>`),
  because the format id would replace the marker and turn summary access
  into full. No field separates scoring access from the format.
- Data files (csv, json, workbook; H4), reviewer-only materials, the AI-use
  policy (verbatim, as in Form B), bodies already in an HTML format and other
  text files keep their bytes.

A reviewer key's price catalog quotes source text. Publication, activation and
the data-pack validate endpoint check each quote against its cited source
(`catalog_quote_miss` in
[session evidence](../apps/api/app/services/session_evidence.py)). They refuse a
quote that its source does not hold
(`price_catalog_source_quote_invalid:<attempt>:<service>`) and a catalog whose
`services` is absent or not a mapping (`price_catalog_services_invalid:<attempt>`).
Session launch does not check. The
conversion moves each quote of a converted source onto that source's
`render_source_text`: the quote's words in the same order, with the
projection's whitespace. A quote whose words the converted text does not hold,
such as Markdown table markup, stops the conversion
(`material_conversion_invalid:catalog_quote:<service>:<material>`).

A converted material keeps its path and title, so file names in prompts still
resolve. `document_v1` block IDs that match the `data-id` pattern stay. Other
elements get generated IDs, which avoid every authored ID and fit 64
characters, collision suffixes included. An email field keeps its name as its
ID unless an authored body element has that ID; then it takes the name and a
number, for example `to-2`. A heading followed by a heading, or at the end of
the body, gets an empty paragraph after it, because candidates type only into
existing elements. Nested list items stay in their list with an indent. In an
output, presentation that the contract cannot hold goes: inline code shows as
plain text, a numbered list starts at 1, and tables use the template alignment.
The converter refuses a construct whose text it cannot keep with
`material_conversion_<reason>:<detail>:<material>`: an image, a block other
than a paragraph or a nested list inside an output list item, a block other
than a paragraph inside an output quote, or an output link other than http,
https or mailto.

The converter adds no reader text except two items from the frozen
`document_v1` Markdown projection: header field labels (`To: …`) outside a
source email, and the speaker lines of a thread. A source email stores its
field values without labels; its text projection adds them (L589). A source's title is its first
heading, else its subject, else its file name.

A converted source has no script, so the static checks are its whole pack
build check and the converter stamps it without a browser load
([source-html-v1.md](source-html-v1.md) § Pack-build checks). A conversion
needs no browser. `uv run python apps/api/scripts/convert_materials.py
<materials> <output>` writes the converted copy for pack review. The
generator always converts a synthesized Markdown or document source, the task brief
of a pack it creates and each near-transfer brief as stamped `source_html_v1`,
so a generated family validates, and can be approved, published and previewed,
without file curation.

Published versions and sessions keep their formats (H5). Activation keeps the
stored value under its family lock: a request that omits it keeps it, and a
request that declares another is refused
(`material_formats_changed:<stored>:<declared>`). `sync_family` converts by the
stored value. A family without a value keeps supported authored formats. The generator
still converts new output, and authoring refuses `document_v1`. A session
never changes its frozen snapshot or revisions.

## Evidence stream and projections

All evidence appends pass through [app/events](../apps/api/app/events). The server
registry assigns actor, producer, and trust class; client payloads cannot claim
those authority fields. Unknown and spoofed producer events fail validation.

`event_logs` orders events by a contiguous per-session `stream_position`.
Unique tenant/session/position and tenant/session/producer-event-ID constraints
preserve ordering and idempotency. The same event ID with the same content is a
no-op; different content raises a conflict. Preflight acceptance and the first
server-authoritative `session_started` append in one locked transaction.

Payloads name the rows they concern. `workspace_artifact_opened` carries the
revision id and number served; `workspace_artifact_viewed` is server-recorded
from the view endpoint with the revision displayed and the mode (`preview`,
`source`, `history`); `changeset_applied` lists the revisions it committed;
`context_added_to_chat` names the source revision; `workspace_message_appended`
carries the message's `interaction_type`. Each LLM call record stores the
assistant turn, request message, step index and tool invocation that made it,
so a call joins to its turn without a time window.

The runtime role cannot update or delete event rows, including its own tenant's.
Retention appends a purge event and clears referenced body stores; it does not
rewrite the stream. Reviewer highlights store offsets and a hash and rehydrate
authorized source text instead of copying it into events.

[Projectors](../apps/api/app/projections) are pure synchronous functions over a
validated stream slice and explicit inputs. They reject malformed or
cross-session data and do not write caches themselves. The workspace progress poll
loads and validates only events and Change Sets. It does not load or validate
message, revision, LLM-record, or context-item rows; the conversation read
loads and validates the full slice. Cowork progress separately checks the
artifact lineage and seed integrity that it uses. A broken lineage or a seed
mismatch returns 409 `candidate_workspace_artifact_lineage_corrupt`. Reports, interpretation
views, and employer-session caches carry projection version and stream-position
stamps. Materialization belongs to durable transaction paths. Progress is an
on-demand projection of successfully applied Change Sets, not an invented task
checklist. Evidence-packet exports snapshot their input slice and stay
immutable even when a newer packet is produced. `GET /v1/evidence-packets/{packet_id}`
drops each key that contains "confidence" and each key with the word
"certainty", at any depth; the stored packet keeps them. Employer timelines label
automatic changes as AI changes and keep historical decision labels. The
file label is `AI Assistant updated {file}` (L115).
