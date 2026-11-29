# API Changelog: 2026-11-05

Later changes: see [changelog.md](changelog.md).

- The chat arm accepts `steps_v1` families. Assignment and launch return 409 `feedback_chat_requires_moves_v1` only for a family that is neither `moves_v1` nor `steps_v1`, and `feedback_chat_requires_two_tasks` for a single-task family. A randomized two-task `steps_v1` run draws all three arms.
- `feedback_chat_reply_delivered.move_ids` and `feedback_chat_label_flagged.move_id` accept `steps_v1` step ids such as `dil_6`. A `steps_v1` flag never sets `plan_item_id`.
- A record read that fails in the reply job writes `feedback_chat_reply_failed` with `failure_code` `feedback_chat_bundle_unavailable`, not `provider_error`.
- `scoring_protocol` adds `steps_v1`, the draft 13 steps scorer, on `TaskFamilyFlowConfig`, `AssessmentDebrief` and `SelfReflectionStatus`.
- `TaskFamilyFlowConfig` adds `scoring_binding`: `{id, binding_sha256, facts_sha256}`. Each sha is 64 lowercase hex characters, and no other key is accepted.
  A `steps_v1` flow config requires it (`flow_config_scoring_binding_required`). A `legacy` or `moves_v1` flow config refuses it (`flow_config_scoring_binding_unexpected`).
  A flow config without a binding serializes as before.
- New `POST /v1/operator/organizations/{organization_id}/score-versions/import` with a required `dry_run` query parameter. The body is a `ScoreVersionBundle` (format `aiw-score-versions/1`, version label `draft_13`, source `lab_import`).
  It returns `ScoreVersionImportResponse`: counts of `new`, `unchanged`, `conflict` and `refused`, and one outcome with a code for each session.
  Each new session gets a completed `lab_import` score run that is never current, and a `steps_v1` result. Served reads do not change.
  A bundle-level failure returns 422 with a `score_version_*` code. A body over 2 MB returns 413 `bundle_too_large`, and a body that is not UTF-8 returns 422 `bundle_not_utf8`.
  A real run with a refused or conflicting session returns 409 `ScoreVersionImportRefusedResponse` (`score_version_import_refused`, the error fields, counts and outcomes) and writes nothing. A dry run writes nothing.
  `StepsPins.model_route` holds at most 128 characters.
