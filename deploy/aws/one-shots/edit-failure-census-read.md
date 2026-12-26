# Edit failure census read

Requires `20261113_0001_call_metrics` or `20261202_0001_query_indexes` or one of `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. Read only; ends in `ROLLBACK`.
No migration or application behavior changes.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-edit-failure-census-read <sha>
```

The cohort is edit/write tool requests created in the half-open last 30 days,
using one UTC transaction clock. Each registered tenant is bound under forced
RLS. A non-printable tenant id becomes `unprintable`.

Each line starts `edit-failure-census-read:` and has:

```text
tenant=<tenant> section=<section> group=<group> metric=<metric> n=<count>
```

`selection`, group `edit` or `write`, reports `invocations` and `not_completed`.
For completed invocations it also reports `arguments_invalid`, `result_invalid`
and `entries_invalid`. Group `read` reports `result_invalid` for historical
read receipts in cohort sessions. Group `all` reports `window_days` (30).
The final line uses `tenant=all section=registry group=all` and metric
`registered_tenants`.

`outcome` reports `invocations` once per receipt, grouped as `<tool>__<outcome>`.
The outcomes are `applied`, `recovered_error`, `requested`, `failed` and `other`.
Requested and terminal-failed invocations have NULL results. Completed receipts
use these writer shapes:

- `applied`: `status: "applied"`, `changeset_id`, `summary`, `operation_count`,
  `supersedes_changeset_id`, `instruction_length` and `compiled_sha256`.
- `recovered_error`: `ok: false`, `error_code` and `message`, with optional
  contract-refusal details.

Staged-output writes use the same applied receipt. Neither edit nor write has
a pending or staged result shape. Unknown completed shapes become `other`.
Only the status, ok flag and error label are read; other result fields stay private.

`mutation` reports `invocations`, counted distinctly within each cell. Its group
joins these eleven dimensions with `__`, in this order:

| Dimension | Values |
| --- | --- |
| tool | `edit`, `write` |
| outcome | `applied` for `status: "applied"`, `recovered_error` for `ok: false`, `other` otherwise |
| error | the allowlist below; `none` for absent/null; `other` for any unknown value |
| mode | `operations`, `text`, `content`, `staged`, `neither` |
| target_format | `text`, `csv`, `json`, `workbook`, `html_text`, `binary`, `document_v1`, `deck_html_v1`, `output_html_v1`, `source_html_v1`, `purged_unknown`, `no_base`, `unresolved`, `other` |
| target_status | `active`, `read_only`, `source`, `generated_evidence`, `other` |
| read_of_base | `this_turn`, `carried`, `none` |
| grep_before | `true`, `false` |
| entries_for_path | `1`, `2_plus`, `other` for a missing/non-string path |
| old_text_bytes | `0`, `1_99`, `100_999`, `1000_9999`, `10000_plus`, `other` for absent/non-string text |
| period | `before_20261104`, `20261104_20261110`, `on_or_after_20261111` |

For example:

```text
edit-failure-census-read: tenant=tenant_a section=mutation group=edit__recovered_error__artifact_content_not_text__text__document_v1__active__none__false__1__1_99__on_or_after_20261111 metric=invocations n=12
```

Multiple entries with the same dimensions count their invocation once. One
invocation can occur in several cells, so cell counts must not be added to
estimate the total number of invocations. Failed/requested receipts are counted
in `not_completed` and do not enter mutation cells.

Mode follows compiler precedence: `operations` or `base_content_hash` selects
operations mode; otherwise `old_text` or `new_text` selects text mode, then
`content`, then `staged_output_id`. Only key presence is examined for mode.
Malformed/empty collections, edits above 100 entries, and writes above 16 entries
retain one unknown entry and increment `entries_invalid`. These are the compiler
limits; oversized arrays are not expanded.

Target format is read from the supplied base revision, with tenant and session
equality. Missing/null bases are `no_base`; supplied bases that do not resolve
are `unresolved`. The read never guesses the latest revision for a write that
omitted its base. Target status is the artifact's current status, not its
historical status at invocation time. Revision content and metadata are not read.

`this_turn` requires a completed read of that base at a lower step. `carried`
requires an earlier completed read in another turn of the same session. Receipt
completion must precede the mutation request; historical reads are not limited
to 30 days. A `carried` receipt is evidence of an earlier read, not proof that
the prompt included it: prompt assembly can exclude preloaded/attached reads.
`grep_before` means a completed grep at a lower step in the same turn; it does
not inspect its result or claim that the grep succeeded.

Old-text buckets count decoded UTF-8 bytes. Paths and ids are compared only
inside SQL. Period boundaries are UTC midnight on 4 and 11 November 2026, not
known production deployment times.

Arguments, results and historical read results pass `pg_input_is_valid(text,
'jsonb')` before conversion. A null escape in any unrelated key invalidates the
whole document and is counted; no JSON function runs on the original `json`.
Only structural keys, ids used for joins and old-text byte lengths are retained.
No string content, path, revision id, hash, session id or turn id is printed.

The primary scan can use the tenant prefix of
`ix_workspace_tool_invocations_session_turn`; it has no tenant/time index.
The payload side repeats the tenant, time, edit/write and completed predicates,
so early validation cannot parse other tools' receipts. Invocation primary keys
can serve the join; actual plan choices are unverified. Historical reads can use
the tenant/session prefix, and greps can use tenant/session/turn. Historical
receipt selection is materialized before JSON validation, including its cohort
session restriction. Revision and artifact primary keys can bound metadata
joins, with tenant/session predicates. JSON validation and JSONB
conversion each parse a whole document; large receipts cost CPU, detoasting and
temporary memory. Entry text is dropped before grouping.

Guard refusal uses SQLSTATE `EFR01` and names the required revision. Missing
schema has a fixed `required schema missing` message (`EFR02` for the explicit
column check). Other failures print only `failed SQLSTATE <code>`; cancellation
uses `57014`. Discard every NOTICE from a failed run. No row changes commit.

The fixed error allowlist is:

```text
artifact_content_not_document
artifact_content_not_text
artifact_content_too_large
artifact_not_visible
artifact_path_ambiguous
artifact_path_exists
artifact_path_invalid
artifact_path_not_found
artifact_read_only
artifact_selector_invalid
artifact_title_invalid
artifact_type_invalid
assistant_changeset_prepare_failed
assistant_output_policy_violation
assistant_question_invalid
assistant_todo_invalid
assistant_turn_tool_not_allowed
base_content_hash_invalid
base_revision_id_invalid
binary_envelope_invalid
changeset_arguments_invalid
changeset_content_too_large
changeset_files_too_many
deck_artifact_type
deck_contract_violation
document_block_id_duplicate
document_block_not_found
document_block_read_only
document_block_unsupported
document_content_required
document_invalid
document_operation_invalid
document_operation_schema_invalid
document_presentation_invalid
document_presentation_unsupported
document_range_invalid
document_read_only
document_transaction_no_op
duplicate_artifact_path
duplicate_edit_change
edit_change_invalid
edit_change_no_op
edit_changes_invalid
edit_file_no_op
edit_replace_all_invalid
edit_text_ambiguous
edit_text_not_found
email_draft_headers_invalid
existing_artifact_type_mismatch
format_unknown
glob_pattern_invalid
grep_path_pattern_invalid
grep_query_invalid
new_artifact_base_revision_forbidden
output_artifact_type
output_contract_violation
patch_anchor_mismatch
patch_file_invalid
patch_hunk_invalid
profile_unknown
rationale_invalid
read_range_invalid
source_html_invalid
source_not_attached
staged_output_base_revision_forbidden
staged_output_id_invalid
staged_output_integrity_invalid
staged_output_metadata_invalid
staged_output_not_staged
staged_output_not_visible
stale_base_revision
summary_invalid
supersede_pending_invalid
write_content_invalid
write_email_headers_forbidden
write_email_headers_invalid
write_file_invalid
write_file_no_op
write_file_source_invalid
write_files_invalid
```
