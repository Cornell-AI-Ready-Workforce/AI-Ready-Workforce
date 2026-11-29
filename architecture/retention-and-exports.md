# Retention and exports

Status: canonical | Last verified: 2026-11-12 (L544: `candidate-data.zip` reads `feedback_chat_messages`, a purged session's rows with empty text; the purge clears feedback chat text, and chat reads and writes check the purge marker under the session row lock; one named scoring protocol: any stored protocol other than steps_v1, or none, is retired; W6a: one purge transaction per session, a failed session or run audit write returns 500 `raw_content_purge_incomplete`, purge and submit or save order, repair of a session purged without its event; L599/L600/L604: assignment modes, adoption, library provenance and organization-routed tryout; L544: model call records and feedback chat messages stay raw in both exports; L539: candidate-data.zip score copies, export objects, and zip and derived research export views of a session without a served `steps_v1` score, research archives without `schema_version` return 410; L539: export schema 1.10, `score_status`, retired rows without scores or payload, removed `scores` columns, retired feedback receipts, operator `candidate-data.zip` retired rows, job results and delivery events, completions fail closed; L536 names in the 1.8 `steps_v1` row; export schema 1.9: raw `llm_calls.thought_heading`)

[Raw-content retention](../apps/api/app/services/raw_content_retention.py) uses the
session's opt-in and retention policy:

- Purge appends `raw_content_purged`, clears referenced final-response, deliverable, oral, dictation, model-call, and workspace body stores and the feedback content store (served feedback bodies and moves evidence), and keeps hashes and purge metadata.
- The purge sets the `text` of each `feedback_chat_messages` row of the session to an empty string. The row keeps its id, role, status, `created_at` and `llm_call_id`. The event and receipt report the count in `cleared.feedback_chat_messages` and add the `content_stores` entry `{store: feedback_chat_messages, key: <session id>, field: text}`; the proof reports `feedback_chat_messages_purged`.
- [The purge](../apps/api/app/services/raw_content_purge.py) runs one transaction per session. It locks the session row first, then reads and clears the stores, sets the session's `raw_content_purged_at` marker, appends `raw_content_purged`, and adds a `raw_content_purged` audit receipt for the session. They commit together. A failure rolls back that session only, and the run continues with the next session. The run logs each failed session with its id and exception class, never the exception text. The run's `purge_expired` audit row holds the proofs of the committed sessions, `failed_session_ids`, `failed_error_types` and `incomplete`. A run with a failed session returns 500 `raw_content_purge_incomplete` with `purge_run_id`, `failed_session_ids` and `audit_recorded`. If the run audit row write fails, the run logs the run id and exception class and returns the same 500 with `audit_recorded: false`, also when no session failed; otherwise `audit_recorded` is `true`. A failed id that has a `raw_content_purged` receipt with the same `purge_run_id` committed its purge and failed its after-commit verification: its content is cleared, it was not verified, and later runs skip it. A purge and a void serialize on the session row lock; the session ends `void` with its content cleared. A purge and a submit also serialize on the session row lock. Submit first: the purge clears the submitted content. Purge first: the waiting submit then writes `final_response`, so the session holds the marker and retained content; the next run clears that content and writes a second event and receipt. A workspace save locks the session row too. A save that commits first leaves a revision that the purge clears. A save that waits for the purge reads a cleared current revision and is refused, so it leaves no new content: a text save and a document transaction with `artifact_content_type_unsupported`, a deck transaction with `deck_html_invalid:html_input`, an output transaction with `output_html_invalid:html_input`, and a restore with `artifact_content_purged`.
- Repair rule: a session with the marker and no `raw_content_purged` event (a purge interrupted before W6a) gets its event and receipt on the next run. The counts and `content_stores` report only what that run cleared, so a session with nothing left reports zeros. A session with the marker, the event and no retained content is skipped, so a second run writes no second event or receipt. A session purged before the purge cleared chat text holds the marker, the event and chat text; the next run clears the text and writes a second event and receipt. A session purged before W6a that has its event but no audit receipt is complete under this rule and gets no receipt. A dry run changes no retained content, writes no event and no receipt, writes the run audit row, and does not report repairs; its feedback count locks the session row `FOR UPDATE` until the read closes.
- The default retention is 1,095 days; a configured retention-floor date can postpone purge.
- Embedded opted-in event bodies stay append-only; clearing referenced stores is not a promise to rewrite events. Whole-session deletion is a separate operation. Dictation does not add a participant-facing withdrawal endpoint.
- A purged session's served feedback body is unavailable afterwards (410); its instance metadata and export rows remain.
- After a purge, the candidate feedback chat read and message POST return the same 410. They check the purge marker under the session row lock, so a POST that waited on the purge's lock stores no message. The reply worker reads the served feedback and the chat history under the session row lock and releases the lock before the model call. A purge that commits first fails the reply with `provider_error` before any model call. A purge that commits during the model call fails the reply with `provider_error` when the worker locks the session row again, and the reply stores no text. The staff transcript read returns the messages with empty text. The raw and derived research exports write the chat rows as stored, with empty `text`, and `build_audit_packet.py` renders them as empty message bodies.
- A purge clears stored moves content (`moves_content_v1` to `moves_content_v3`) with the other feedback content; the feedback count of the purge leaves it out. Stored score rows of any protocol other than `steps_v1` stay unchanged, and reads of them return 409 `scoring_protocol_retired:<protocol>` ([scoring](scoring.md)).

Research exports:

- Run-scoped raw exports are token-free, checksummed archives. Builders validate scope and stage record classes on disk session by session.
- Research export POSTs queue `research_export` jobs for raw or derived archives; a POST reuses an active job for the same run and kind. Workers write ZIPs through the tenant storage writer with its KMS settings, and hash and upload raw archives as streams. Temporary files close after building, including on failure. Superseded attempts remove their object without a success audit.
- Job status and download reads require the same tenant and assessment run. Downloads stream stored objects and close them on completion or disconnect. Tenant downloads append an audit record with the job ID and archive hash.
- Archives expire 24 hours after job completion (L341); downloads then return HTTP 410 `research_export_expired`. A completed job result without `schema_version` names an archive built before L539 cut retired scores from exports; its download also returns 410 `research_export_expired`. S3 uploads carry `aiw-retention=research-export` for one-day lifecycle expiration.
- Local QA uses a shared filesystem root through `AIW_OBJECT_STORAGE_BACKEND=local` and `AIW_OBJECT_STORAGE_LOCAL_ROOT` (L342). Disabled or unknown storage refuses submission with `research_export_storage_unavailable`; incomplete downloads return `research_export_not_ready`.
- Derived exports keep their separate loader and privacy contract.
- Both archives carry `schema/events.json` (generated from the event registry and the scoring allowlist), `schema/records.json` (columns and join keys per record class), and a `README.md`. The manifest records the exporter identity and a per-session digest over the events in stream order.
- Assessment-run export audits store the archive hash.

The session case columns and `reports.score_result_id` copy JSON that exports already carry.
Research exports, `schema/records.json` and the operator `candidate-data.zip` leave them out
(`info={"export": False}`), so the export schema does not change.

Research export schema versions (current: 1.11):

- 1.1: derived archive classes `score_runs`, `calibration_scores`, and `calibration_adjudications`; score records keep their dimension and trigger evidence.
- 1.2: retained attribution reasons in raw session content, original tip kinds in the score's tip-check ledger, and the pending Adaptive Flexibility shadow state.
- 1.3: `self_assessment_responses` with event identifiers, attempt index, rating, comment, and timestamp (L308).
- 1.4: the Adaptive Flexibility level, level status, explanation, and `adaptive_labels`, the code label of each Task-1-missed move (L317).
- 1.5: `submit_source` in raw sessions, raw submissions, and derived participant context.
- 1.6: never shipped; no released export carries it.
- 1.7: `format` in raw artifact revisions. Raw `workspace_context_items.segments` can hold a source quote segment `{quote, quote_sha256, quote_verified}`, and its `context_added_to_chat` event carries `quote_verified`. [Output HTML v1](output-html-v1.md) adds no export column. It adds values to existing columns: `output_html_v1` in revision `format` and in the save event `format`, `text_node_id` context segments on output revisions, and `flow_config.material_formats` in `sessions.instrument_snapshot` when the family sets it.
- 1.8: every derived `scores` row carries `served` and `run_mode`. `served` is true when the row's score run is current and completed, so reports read that row; a session has at most one served row. `run_mode` copies `score_runs.mode`; an imported score version has `lab_import` and `served` false. A `steps_v1` row (AI Fluency Scorer, version label `recovery_day_v1`) exports its `session_record` as stored: `version_label`, `lab_run_id`, `order_rule`, `dimension_order`, `packet_sha256`, `entry_sha256`, `pins`, and per dimension `level`, `lower_bound`, `yes`, `medium_or_hard`, `hard`, `item_statuses`, `faults`, and `cannot_assess` (item and reason only). A steps record with any other key, such as answer text, fails the export with `scores` unavailable. Derived exports drop each key that contains "confidence" and each key with the word "certainty" (`certainty`, `levelCertainty`); the rubric dimension `uncertainty_handling` stays.
- 1.9: raw `llm_calls` rows carry `thought_heading`, the last usable thought-summary heading of a Workspace Assistant turn call (L530, [model calls](model-calls-and-telemetry.md)); other calls and calls without a heading have null. A purge sets it to null with the raw response body. Streamed calls have null `gateway_duration_ms`: on a stream the gateway header times only its wait for response headers.
- 1.10 (L539): `scores`, `reports`, `employer_analysis` and `interpretations` rows add `score_status`: `scoring_protocol_retired` for a row of a retired or missing score, null otherwise. A retired `scores` row keeps `scoring_protocol`, `model_id`, `rubric_version`, `score_result_id`, `score_run_id`, `scored_at`, `scorer_version`, `session_id` and `task_family_version`, and sends null `session_record`, `scored_primary_dimensions`, `dimension_scores`, `needs_human_review`, `objective_metrics`, `overall_score` and `trigger_codes`. A retired `reports` row, and an `employer_analysis` or `interpretations` row of a session without a served `steps_v1` score, sends a null `payload` and `score_status` `scoring_protocol_retired`. In raw `sessions.feedback_instance_content`, a retired feedback receipt (a debrief with no `scoring_protocol` or with `moves_v1`) exports only `scoring_protocol` and `score_status`, and a stored moves content entry exports only `version` and `score_status`. A `steps_v1` receipt is unchanged. The `scores` columns `adaptive_feedback_pair`, `dimension_evidence`, `trigger_evidence`, `move_inventory_version`, `move_rule_version`, `adaptive_shadow`, `adaptive_level`, `adaptive_level_status`, `adaptive_explanation`, `adaptive_labels`, `adaptive_unknown_move_ids`, `adaptive_numerator`, `adaptive_assessed_denominator` and `adaptive_denominator_with_unknown` are removed.
- 1.11 (L599/L600): records and manifest entries with `family_version` also carry `library_scenario_id`, `library_scenario_slug` and `library_version`.
  One tenant-scoped join of `scenario_copies` and its original assignment resolves each session's family.
  `library_version` is null when the snapshot family version differs from the recorded copy version. Unassigned families have all three values null.
  Content one-shots must bump `family_version`; otherwise exports label later sessions with the earlier library version.
  Adopted families can therefore identify their library scenario while older sessions retain a null library revision. Existing family fields keep their meaning.
  Run-level analyses must split by library revision or frozen scoring-unit label. The operator `candidate-data.zip` contract does not change.

Raw `artifact_revisions` rows also carry the revision `format` column ([workspace formats](workspace-formats.md)). A purge clears the body and keeps `format`.

Raw `workspace_context_items` rows can hold a source quote segment `{quote, quote_sha256, quote_verified}` ([source HTML v1](source-html-v1.md)). The export writes segments as stored. A purge sets `quote` to null in pending, removed and consumed items alike, keeps `quote_sha256` and `quote_verified`, and counts the items in `context_quotes_purged`.

The agent-bundle, pilot-reconstruction and browser evidence readback readers accept export schemas 1.0 to 1.11.
From 1.8 the agent-bundle reader and the browser evidence readback use only served score rows: two served rows for one session refuse `served_score_ambiguous` and a `served` value that is not a bool refuses `served_flag_invalid`; older exports keep the last-row rule of the agent bundle.
The agent-bundle and pilot-reconstruction readers verify every listed checksum, including the schema files and README.
Pilot reconstruction matches session identities and records differing event digests in each affected session's completeness entry instead of rejecting the pair.

The operator-only `candidate-data.zip` deliberately includes direct candidate
identity and authorized raw records across the complete organization registry.
Its explicit table inventory and credential-column denylist exclude bearer
tokens, token hashes, signing keys, passwords, and unrelated staff records.
It uses the same dedicated-tenant ID/slug reachability rule as organization and
activity reads. The deployment's own dedicated tenant is included in the
archive layout and formats; any other dedicated tenant makes the export unavailable.
Unreachable tenant data or failed object reads fail the entire request rather
than creating an apparently complete partial archive. Success and failure are
audited on the global operator ledger. Tenant staff and candidate credentials
cannot call that endpoint.

L539 ([retired score rows](../apps/api/app/services/retired_score_exports.py)):
`score_runs`, `score_results`, `job_runs`, `reports`, `employer_session_views`,
`interpretation_views`, `analytics/analytics_score_completions` and
`analytics/analytics_delivery_events` add `score_status` as their last column: `scoring_protocol_retired` for a row of a
retired or missing score, null otherwise. A retired `score_results` row keeps
`id`, `tenant_id`, `session_id`, `score_run_id`, `scoring_protocol`,
`scorer_version`, `rubric_version`, `task_family_version`, `model_id`,
`scored_at`, `tool_version_at_decision` and `notice_delivered_at`, and sends
every other column as null. A `score_runs` row is retired with its
`score_results` row and keeps every column. A `job_runs` row is retired by the
rule of `GET /v1/jobs/{job_id}/result` ([scoring](scoring.md)); it sends a null `result_payload`. A retired `reports` row, and an
`employer_session_views` or `interpretation_views` row of a session without a served
`steps_v1` score, sends a null `payload` and `score_status` `scoring_protocol_retired`. An `analytics_score_completions` row is
live only when its cohort, `scorer_version` and `rubric_version` match an
exported `steps_v1` `score_results` row. Every other completion row is retired
and sends null `overall_score` and `needs_human_review`. The
`analytics_delivery_events` row of a retired completion keeps its delivery
columns and sends the same two values as null in its `payload`.
`sessions.feedback_instance_content` follows the export schema 1.10 rule.
The stored copies of a score follow the rule of their reads ([scoring](scoring.md)) and add `score_status` as their last column. A retired `fairness_smoke_runs` row sends a null `summary`, an `evidence_packets` row a null `packet`, a `session_memory_digests` row null `summary_text`, `facts_json` and `risk_signals`, and a `memory_entries` row null `text_content` and `metadata_json`. A `memory_chunks` row follows its entry and sends null `text_content`, `fts_document` and `embedding`. The `object_storage/exports/{run_id}/` files of a run whose `bundle.json` names a retired or missing `score_results` row, or that has no readable `bundle.json`, are left out; the manifest lists their paths in `retired_export_objects`, and `candidate_export_object_count` counts the files kept.
L544: `llm_call_records` and `feedback_chat_messages` stay raw in `candidate-data.zip` and in the raw research export as research records. They keep the scorer's model responses and chat text about a retired score. `candidate-data.zip` exports a purged session's `feedback_chat_messages` rows with the empty `text` the purge left and their other stored values.

Implementation: [research exports](../apps/api/app/services/research_exports.py),
[operator research exports](../apps/api/app/services/platform_operator_research_exports.py),
and [tenant export](../apps/api/app/services/tenant_export.py).
