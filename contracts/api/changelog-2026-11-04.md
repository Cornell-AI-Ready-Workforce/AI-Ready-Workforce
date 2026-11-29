# API Changelog: 2026-11-04

Later changes: see [changelog.md](changelog.md).

- Workspace artifact and revision payloads add three required fields: `format`, `format_editable` and `read_only` ([workspace formats](../../architecture/workspace-formats.md) § API).
  `format` is one of `text`, `csv`, `json`, `workbook`, `html_text`, `binary`, `document_v1`, `deck_html_v1` or `purged_unknown`.
  A stale-revision 409 carries the three fields in `current_revision`.
- A revision whose `metadata.content_mode` names no known format returns 409 `format_unknown` on reads and writes, never a server error.
- Binary and purged bodies change payload values ([workspace formats](../../architecture/workspace-formats.md) § Approved byte changes).
  A binary deliverable's `content_markdown` is `[binary file: N bytes]` and its `content_json` is `{}`.
  A purged deliverable submits `""`, not `null`. The Assistant `grep` result shows the size line for a binary file.
- `scorer_version` on new legacy score runs is `0.36.0`. Revision evidence of decks and document_v1 bodies is the submission Markdown, not raw HTML or block JSON ([workspace formats](../../architecture/workspace-formats.md) § Approved byte changes).
- `MovesSessionRecord.scorer_version` adds `1.11.0`, the new default. Moves evidence keeps JSON numbers, booleans and keys, email fields, thread speakers and table rows.
  Stored records keep their version; a rebuild of a 1.10.0 or earlier record keeps the earlier text.
- The `research_feedback_instance` example shows `scorer_version` `0.36.0`.
- `format` adds `source_html_v1`, a read-only source ([source HTML v1](../../architecture/source-html-v1.md)). Its `format_editable` is false and `read_only` is true.
  A save or restore of a source returns 409 `artifact_read_only`, whatever the artifact status.
- `POST /v1/sessions/{session_id}/workspace/context` accepts a quote segment `{quote, quote_sha256}` for a `source_html_v1` revision, in place of `text_node_id` and UTF-16 offsets.
  The quote holds 1 to 4,000 characters. The server normalizes it and checks the hash; a mismatch or a quote segment on another format returns 409 `candidate_workspace_context_range_invalid`.
  Responses return the normalized quote. A request with `quote_verified` returns 422.
- Session creation refuses a `source_html_v1` pack material that fails the static checks or its stamp with 409 `source_pack_material_source_invalid:<attempt>:<material>:<rule>`.
- `POST /v1/admin/policies/purge-expired` proof adds `context_quotes_purged`, the count of context items whose source quote text the purge cleared.
- Research export schema `1.7`. Raw `artifact_revisions` rows add `format`. Raw `workspace_context_items.segments` can hold a source quote segment `{quote, quote_sha256, quote_verified}`, and the `context_added_to_chat` event carries `quote_verified`.
  Schema 1.6 never shipped. The agent-bundle, pilot-reconstruction, Moves rebuild and WS27 corpus readers accept 1.0 to 1.7.
  `output_html_v1` adds no export column. Its values appear in revision `format`, the save event `format`, context segments on output revisions and `instrument_snapshot.flow_config.material_formats`.
- `POST /v1/operator/scenario-library/scenarios/import` takes `dry_run` (default false).
  A dry run runs every import check and the build and returns 200. It creates no scenario, revision, idempotency record or success audit row.
  A refused dry run writes the same denied audit row as a refused push or revert. API-key use is recorded as for any authenticated call.
  A dry run returns the same refusals as the import, including 409 for a taken slug or a reused `Idempotency-Key`.
  The response adds `dry_run`. `scenario_id` is null in a dry run, unless the same key already imported the same body.
  The idempotency fingerprint leaves `dry_run` out, so a dry run and the import that follows use one key.
- Bundle import and push refuse unknown `flow_config` keys and unknown attempt keys with 422 `bundle_invalid`.
  A revert rebuilds a stored revision without this check, because a revision stored before it can hold such keys; every other check runs.
- `format` adds `output_html_v1`, an editable HTML document, email or deck ([output HTML v1](../../architecture/output-html-v1.md)). Its `format_editable` is true.
- `POST /v1/sessions/{session_id}/workspace/artifacts/{artifact_id}/revisions` accepts `CandidateWorkspaceOutputTransactionCreate` for `output_html_v1` files.
  The body is `{schema_version: "output_transaction_v1", base_revision_id, ops, client_save_id?}` with 1–200 operations: `set_text`, `set_font` (`family`, `size` 10–96, `weight` 100–900 in steps of 100), `insert_sibling`, `delete_element`, `insert_row` and `delete_row`.
  Idempotency, stale-base 409 and no-op refusal follow deck transactions.
  A refusal returns 409 `CandidateWorkspaceOutputRefusalResponse`: `error_code: output_html_invalid`, `detail: output_html_invalid:<rule>`, `rule`, `element_id`, `op_kind`, `rule_detail` and `hint`.
  Output files refuse text saves (`artifact_type_unsupported`) and deck transactions (`artifact_content_type_unsupported`).
- `TaskFamilyFlowConfig` adds optional `material_formats` (`html_v1` or `as_authored`): creation sets `html_v1`, activation keeps it.
- Source-pack create and PATCH canonicalize `output_html_v1` material and return 400 `output_html_invalid:<rule>:<material id>` for invalid material.
- Scenario bundle import and push canonicalize `output_html_v1` material; an invalid one returns 422 `bundle_invalid` with `output_html_invalid:<rule>`.
- Scenario bundle import and push refuse a bundle whose `flow_config.material_formats` is `html_v1` and that holds a candidate-visible Markdown, `document_v1` or `deck_html_v1` material, with 422 `bundle_invalid`. Bundles do not convert materials.
