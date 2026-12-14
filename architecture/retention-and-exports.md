# Retention and exports

Status: canonical | Last verified: 2026-12-13

[Raw-content retention](../apps/api/app/services/raw_content_retention.py) uses the
session's opt-in and retention policy:

- Embedded opted-in event bodies stay append-only; clearing referenced stores is not a promise to rewrite events. Whole-session deletion is a separate operation. Dictation does not add a participant-facing withdrawal endpoint.
- The purge sets the `text` of each `feedback_chat_messages` row of the session to an empty string; the proof reports the count as `feedback_chat_messages_purged`.
- A purge run with a failed session returns 500 `raw_content_purge_incomplete` with `purge_run_id` and `failed_session_ids`. A failed id that has a `raw_content_purged` receipt with the same `purge_run_id` committed its purge and failed its after-commit verification: its content is cleared, it was not verified, and later runs skip it.

Research exports:

- Derived exports keep their separate loader and privacy contract.
- L544: `llm_call_records` and `feedback_chat_messages` stay raw in `candidate-data.zip` and in the raw research export as research records. They keep the scorer's model responses and chat text about a retired score.

Research export schema versions (current: 1.12):

- 1.2: retained attribution reasons in raw session content, original tip kinds in the score's tip-check ledger, and the pending Adaptive Flexibility shadow state.
- 1.3: `self_assessment_responses` with event identifiers, attempt index, rating, comment, and timestamp (L308).
- 1.4: the Adaptive Flexibility level, level status, explanation, and `adaptive_labels`, the code label of each Task-1-missed move (L317).
- 1.5: `submit_source` in raw sessions, raw submissions, and derived participant context.
- 1.6: never shipped; no released export carries it.
- 1.7: `format` in raw artifact revisions. Raw `workspace_context_items.segments` can hold a source quote segment `{quote, quote_sha256, quote_verified}`, and its `context_added_to_chat` event carries `quote_verified`.
- 1.8: every derived `scores` row carries `served` and `run_mode`.
- 1.9: raw `llm_calls` rows carry `thought_heading` (L530).
- 1.10 (L539): `scores`, `reports`, `employer_analysis` and `interpretations` rows add `score_status`: `scoring_protocol_retired` for a row of a retired or missing score, null otherwise.
- 1.11 (L599/L600): records and manifest entries with `family_version` also carry `library_scenario_id`, `library_scenario_slug` and `library_version`. Content one-shots must bump `family_version`; otherwise exports label later sessions with the earlier library version. Run-level analyses must split by library revision or frozen scoring-unit label.
- 1.12 adds `paused_count` and `paused_seconds_total` to `participant_context`. An open pause ends at submission. Hidden time and time to first action exclude pauses. Raw exports keep the pause and resume events.
