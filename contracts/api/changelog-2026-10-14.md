# API Changelog: 2026-10-14

Later changes: see [changelog.md](changelog.md).

- Research export schema `1.2` adds `pending` to `adaptive.shadow.status` and the derived `adaptive_shadow.status`.
  Code saves and serves Task 2 Adaptive Flexibility before the shadow call.
  The shadow becomes `ready` or `failed` when its write succeeds.
  It remains `pending` if the final `failed` shadow write cannot be saved.
  Transient shadow write errors retry the job only when attempts remain and no terminal card error is being rethrown.
  With a terminal card error, a shadow write error tries one `failed` shadow write and preserves the card error.
  Shadow errors never fail the score job or change served feedback.
  OpenAPI and frontend types remain unchanged because the shadow payload has no typed status enum.

- `CandidateSummaryStripReady.strengths` and `where_to_grow` are optional and default to null.
  Debrief responses omit null fields and accept stored feedback with either key absent.
- Schema `1.2` also adds `sessions.feedback_instance_content[score_run_id].ai_misses[].reason` and `attribution_reasons` in raw archives (L229).
  Each entry includes the AI miss's condition, document, quote and responsible AI ids.
  The raw projection retains the content `version`, `ai_misses` and every labelled condition's reason, keyed by condition id in `attribution_reasons`.
  Conditions with `supplied_by` retain their reasons; scoring evidence and the feedback bundle remain excluded.
  Reasons follow raw-content opt-in, retention and purge rules; score and report JSON and derived archives exclude them.
  `MovesAIMiss.reason` is optional in memory; stored records without it still validate.
  `MovesSessionRecord.attribution_reasons` defaults to an empty map and is excluded from serialized records.
  New content uses `moves_content_v3`; readers accept v1, v2 and v3.
  Historical v1/v2 hashes exclude both new fields; v3 rebuilds use the reasons from raw content.
  Model prompts, response schemas, fingerprints and the scorer version remain unchanged.
  The agent-bundle, pilot-reconstruction and moves-evidence rebuild readers accept research schemas `1.0`, `1.1` and `1.2`.
- Tip-check ledger entries retain `original_kind` and, after a repair, `repaired_original_kind` (FB-20).
  Compare these fields with the normalized `kind` and `repaired_tip.kind` to measure the model's wrong-kind rate.
