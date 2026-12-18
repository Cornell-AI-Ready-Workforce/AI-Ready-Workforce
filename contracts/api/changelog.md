# API Changelog

Last verified: 2026-12-17 (keyed tryouts; L760: ScoringUnit adds optional dimensions, and a subset unit scores with no overall; L730: model-options reports gemini-4-hydrogen as the evaluator and feedback_chat default and gemini-4-neon as the codesign default; L711/L712: session detail returns the library scenario slug; L704: model-options reports gemini-4-hydrogen as the assistant default and a required model; the SSO callback refuses a globally disabled user; SSO audit rows drop email; a score job result, an evidence packet, a public report and an interpretation breakdown drop model confidence; L544: candidate-data.zip adds feedback_chat_messages; the purge proof adds feedback_chat_messages_purged; one named scoring protocol, steps_v1: any other stored value or a missing key is retired; AdaptiveFlexibilityV3 drops moves and AdaptiveMove; typed tenant ai_policy and tenant_ai_policy_invalid; server profiles and L603 look values; activation_rubric_global and scenario_rubric_global; L567-L582: one-task arms and feedback_arm_requires_two_tasks, chat on a single sitting, reassignment at a new library version, scenario_task_count, allow_single_attempt default false, document_accent, bonus_status not_applicable; 2026-11-09 and 2026-11-08 entries moved to changelog-2026-11-09.md and changelog-2026-11-08.md; 2026-10-18, 2026-10-17 and 2026-10-16 entries moved to changelog-2026-10-18.md, changelog-2026-10-17.md and changelog-2026-10-16.md; the dry-run sessions CSV drops confidence; L539: the Task 2 report and assisted submission reads over a retired Task 1 answer; L541: reviewer profile retired_score_excluded_count; study entry refuses an open retired session; scoring_unit_required; L541: NewTaskFamilyFlowConfig accepts steps_v1 only and a retired value keeps its named code; L541: re-entry, slide-readout submit, reassignment and unscored candidate pages refuse a retired session; fairness smoke runs count retired sessions apart; L550: a single-task launch freezes ai_feedback; L539: stored score copies return 409 or score_status, pre-L539 research archives return 410; 2026-11-07 entries moved to changelog-2026-11-07.md; 2026-11-04 entries moved to changelog-2026-11-04.md; L541: aggregates count retired scores apart, launch refuses a retired family, score-completion averages, job results and candidate-data job and delivery rows leave out retired scores; 2026-11-02 entries moved to changelog-2026-11-02.md; L540: remove Practice; L539: remove the moves scorer and the legacy scorer, readers included; score version label recovery_day_v1; 2026-10-20 entries moved to changelog-2026-10-20.md; 2026-11-05 entries moved to changelog-2026-11-05.md; steps_v1 feedback chat; steps_v1 Adaptive Flexibility steps; attached sources on workspace messages; conversation turn progress; 2026-10-14 entries moved to changelog-2026-10-14.md; 2026-10-13, 2026-10-12 and 2026-10-11 entries moved to changelog-2026-10-13.md, changelog-2026-10-12.md and changelog-2026-10-11.md; operator score-version import; 2026-10-10 entries moved to changelog-2026-10-10.md; steps_v1 scoring protocol and flow_config.scoring_binding; scenario bundle import dry run and its writes; unknown flow_config keys refused on import and push; workspace format fields; scorers 0.36.0 and 1.11.0; binary and purged payload values; source_html_v1 sources and quote context items; 2026-10-06, 2026-10-04 and 2026-10-01 entries moved to changelog-2026-10-06.md, changelog-2026-10-04.md and changelog-2026-10-01.md; output_html_v1 outputs, output transactions and material_formats; research export schema 1.7)

## Unreleased - 2026-12-17

- `POST /v1/assessment-open-entry` accepts an optional `key` on the shared host. The keys are `recovery-day`, `customer-faq`, `public-notice` and `customer-complaints`. An unconfigured key returns 503. Organization hosts still send the host-derived `org_slug` in the request body. Supplying both `key` and `org_slug` returns 422. Omitting both selects the configured shared default.
- `POST /v1/operator/tryout` accepts `key` (default `recovery-day`). Tryout responses include the key. `GET /v1/operator/tryout/entries` lists configured entries. `DELETE /v1/operator/tryout/entries/{key}` removes a link and keeps its assignment. Both writes support `dry_run`.
- `ScoringUnit`, the `scoring` section of a scenario bundle, adds the optional `dimensions` list (L760). It names the steps dimensions the unit scores: one or more of `description`, `delegation`, `discernment` and `diligence`, each once. A unit without the key scores all four, and its frozen `unit_sha256` does not change.
  The bundle import, push and check return 422 `validation_error` for an empty list, an unknown name or a repeat. They return 422 `scoring_dimensions_task2` for a unit that names fewer than four dimensions and has a Task 2, and 422 `scoring_dimension_unscored:<dimension>` for a named dimension with no scored step.
  For such a unit, the library refusals `scoring_gate_required:<gate>` and `scoring_unit_invalid` with `unit_dimension_items_minimum`, `unit_exclude_items_floor` or `unit_discernment_set_locked` apply only to the named dimensions. A library item or gate of another dimension returns 422 `scoring_item_dimension_undeclared:<item>`.
- A steps_v1 score of a unit that names fewer than four dimensions stores `overall_score` null and a `session_record` with only the named dimensions. `AssessmentDebrief` returns one `fluency_sections` entry per named dimension, `overall_score` and `overall_score_out_of_5` null and `top_tip` null; `SelfReflectionStatus.overall_score_out_of_5` is null. These fields were already nullable. The participant export leaves the other dimensions' cells and the overall cells empty.
  A fairness smoke run leaves such a score out of its overall metrics, and its `summary` adds `subset_score_excluded_count`. The operator score-version import refuses an entry whose dimensions are not those of the session's unit with `steps_record_dimensions_invalid`.

## Unreleased - 2026-11-29

- `GET /v1/meta/model-options` now reports `gemini/gemini-4-hydrogen` in the evaluator and feedback_chat entries of `defaults_by_agent`, and `gemini/gemini-4-neon` in the codesign entry (L730). `required_models` is now `gemini/gemini-4-neon` and `gemini/gemini-4-hydrogen`; it no longer lists `gemini/gemini-4-argon` or `gemini/gemini-3.8-flash`. `options` adds `gemini/gemini-4-neon`.
  The gateway key must serve `nto.gemini-4-neon` or another alias of `gemini/gemini-4-neon`; without it, the model catalog refuses with `provider_litellm_required_models_missing`.

## Unreleased - 2026-11-22

- `GET /v1/sessions/{session_id}` adds the required nullable `scenario_slug` field. The slug comes from the family's library assignment in the authenticated tenant, including removed assignments. Families without an assignment return `null`.

## Unreleased - 2026-11-19

- `GET /v1/meta/model-options` now reports `gemini/gemini-4-hydrogen` in `required_models` and in the assistant entry of `defaults_by_agent` (L704). The codesign entry stays `gemini/gemini-3.8-flash`.
  The gateway key must serve `nto.gemini-4-hydrogen`; without it, the model catalog refuses with `provider_litellm_required_models_missing`.

## Unreleased - 2026-11-12

- Breaking: `GET /v1/reports/{session_id}`, `GET /v1/employer/reports/{session_id}`, `GET /v1/exports/{run_id}` and a new export job result drop any key of the served score that contains "confidence" and any key with the word "certainty", at any depth (DESIGN.md §7). A new interpretation view (`GET /v1/reports/{session_id}/interpretations/{view_id}`, its `interpretation_generate` job result and its `GET /v1/memory/entries` text) drops such keys from `objective_metrics`. The strip applies when a copy is made: an interpretation view, its memory entry text, and an export or `interpretation_generate` job result stored before this change are served as stored. `score_results`, `reports` and the `GET /v1/operator/candidate-data.zip` members do not change.
- Breaking: `GET /v1/evidence-packets/{packet_id}` drops each key that contains "confidence" and each key with the word "certainty", at any depth, from the packet (`score.confidence` included), for new and stored packets (DESIGN.md §7). The stored packet and the `evidence_packets` member of `GET /v1/operator/candidate-data.zip` do not change.
- Breaking: `GET /v1/jobs/{job_id}/result` and `GET /v1/operator/scenario-library/jobs/{job_id}/result` of a score job drop each key that contains "confidence" and each key with the word "certainty", at any depth, for new and stored rows, because no surface shows model confidence (DESIGN.md §7). `job_runs.result` and the `job_runs` member of `GET /v1/operator/candidate-data.zip` do not change.
- `GET /v1/auth/sso/{tenant_id}/callback` refuses a user who is disabled globally, with `auto_provision` on or off. It returns 400 `user is not an active member of this tenant`, the refusal for a disabled member, before it writes a membership or an audit row or issues a token. Before, the callback set such a user active and created a membership when the user had no membership in the tenant, and issued a token when the user had an active one. The first account link of a disabled invite user keeps its 400 `id_token email belongs to an inactive invite account; account linking is not permitted` ([identity and tenancy](../../architecture/identity-and-tenancy.md)).
- `GET /v1/audit-logs`: new `sso_auto_provision` and `sso_account_link` rows drop the `email` key from `metadata`. They identify the user by `user_id` and `linked_user_id`. When an IdP uses the email as `sub`, `user_id` and `provider_identity` (`sso:<issuer>:<sub>`) still contain the address. Stored rows do not change, so older rows keep `email`. The `AuditLog` schema does not change.
- `POST /v1/admin/policies/purge-expired` proof adds `feedback_chat_messages_purged`, the count of feedback chat messages whose text the purge cleared ([retention and exports](../../architecture/retention-and-exports.md)).
- `GET /v1/operator/candidate-data.zip` adds the member `organizations/NNNN/tables/feedback_chat_messages.jsonl` (L544).
  It holds every feedback chat row of the organization's exported sessions, raw and ordered by `id`, a retired-score session included. A purged session's rows have empty `text` and their other stored values.
  Each organization `manifest.json` adds the `tables.feedback_chat_messages` entry. The other members do not change.

## Unreleased - 2026-11-11

- DocumentLook gains optional `house_style` (closed: `cell_highlights`).
- The code names one scoring protocol, `steps_v1`. Any other stored value, or a missing `scoring_protocol` key, is retired (L539, L541).
  `AssessmentDebrief.scoring_protocol` and `SelfReflectionStatus.scoring_protocol` take `steps_v1` or null.
  `TaskFamilyFlowConfig.scoring_protocol` is a string. A stored family or snapshot without the key reads as `unset` and leaves the key out of the response. A stored explicit value is returned as stored; before, a stored `legacy` value was left out of the response.
  A request `flow_config.scoring_protocol` other than `steps_v1` returns 422 `scoring_protocol_retired` with detail `scoring_protocol_retired:<value>`, an unknown value included; before, an unknown value returned the generic `validation_error`.
  A 409 `scoring_protocol_retired` read of a stored dump without the key, or with a null or empty value, names `scoring_protocol_retired:unset`, not `:legacy`; a job whose score cannot be found names `:unset` too. A session snapshot whose `scoring_protocol` is missing or JSON null is retired with `:unset`. Any other stored value keeps its own token.
  A score job for a session frozen on an unknown value or a JSON null fails with `scoring_protocol_retired:<value>` (`:unset` for a JSON null), not `scoring_protocol_invalid`.
  A stored unknown protocol value is retired everywhere a stored `legacy` or `moves_v1` row is: 409 on a single read, `score_status` `scoring_protocol_retired` on a list or export row, and `retired_score_excluded_count` in aggregates.
  For stored `legacy`, `moves_v1` and key-less rows, HTTP statuses, `score_status`, `retired_score_excluded_count` and exported values do not change. The export schema version does not change.
- `AdaptiveFlexibilityV3` drops the `moves` field, and the `AdaptiveMove` schema is removed. No writer has set them since L539.
  The `moves_adaptive_level_failed` example leaves `apps/api/fixtures/api_examples.json`.
- `PUT /v1/admin/tenant/config` types `ai_policy` as `TenantAIPolicy`, a closed object with four optional keys.
  The keys are `model_provider` (`litellm` or `smoke`), `model_id` (up to 200 characters, not empty after trimming whitespace), `reasoning_effort` (`low`, `medium`, `high` or `xhigh`) and `thinking_budget_tokens` (integer, 1 to 128000).
  An unknown or mistyped key returns 422 `validation_error` before any write. The `prompt_pack_version` key is removed.
  A stored `ai_policy` that fails `TenantAIPolicy` stops model calls for that tenant with `tenant_ai_policy_invalid`; no default replaces it.
  A stored `ai_policy` that is not an object fails every read through `TenantConfig` (`GET` and `PUT /v1/admin/tenant/config`, model calls) with `tenant_ai_policy_invalid`. SSO, portal access and tier routing load the row without `TenantConfig` and do not read `ai_policy`. The error names the tenant, the declared keys and a count of unknown keys, never a stored value.

- Stored family reads normalize the configured retired accent into look values, so new launches retain their colors.
  Reverts accept the alias in stored revisions and keep bundle authoring defaults for omitted settings.
  New authoring still rejects `document_accent`.

## Unreleased - 2026-11-10

- `TaskFamilyFlowConfig.look` adds required light/dark accent palettes and an optional `font_family` within a closed look schema.
  New authoring rejects `document_accent` with `use flow_config.look`; bundle failures use 422 `bundle_invalid`.
  Session detail exposes `policy.cowork_brief.look`; its snapshot reader translates the configured retired accent to the original six values.

- Workspace artifact and revision responses add required `profile`: `document`, `email`, `spreadsheet`, `deck`, or null.
  List, detail, save, history, restore and stale-revision responses use the same server mapping.
  Unknown HTML profile markers return 409 `profile_unknown`. Purged content-dependent profiles return null.

- L569, L574: a run with one task, of a one-task family or a Task-1-only run of a two-task family, takes the fixed arms `ai_feedback` and `ai_feedback_chat` only. `POST /v1/operator/organizations/{organization_id}/scenarios` and `POST /v1/assessment-runs` return 409 `feedback_arm_requires_two_tasks` for `self_reflection` or `randomized` on such a run, before any write.
  `POST /v1/assessment-runs` with no `policy` on a run of one task returns this 409, because the default policy is `randomized`.
  `PATCH /v1/assessment-runs/{run_id}` returns the same 409 before any write when it sets `feedback_condition` or `condition_assignment` to an arm the run cannot take. A patch that sets neither field is never refused.
  The error code `feedback_chat_requires_two_tasks` is removed. A single-attempt launch keeps `ai_feedback_chat` and freezes `ai_feedback` for any other arm (L550).
- L574-L576: the feedback chat serves a single sitting (`attempt_role` `single`) as it serves Task 1. Its first `suggestion_chips` entry is "What can I do better next time I work with AI?".
  The first `POST /v1/assessment-sessions/{session_id}/feedback-reaction` of a single sitting closes the chat in its transaction; a pending reply fails with `closed`.
- L581: operator scenario assignment after a removal, at a library version other than the removed assignment's `source_version`, makes a new copy and run with the requested arm. The old copy, run, sessions and links do not change.
  The error code `scenario_version_changed` is removed. At the same version the reused run still needs its arm (409 `scenario_arm_changed`).
- L570: `OrgDashboardResponse` adds `scenario_task_count`, 1, 2 or null, on `GET /v1/org-portal/dashboard` and the operator portal-view dashboard. It is set when the active assignment and every employee row of the scenario filter have that task count.
  It is null for `all` and when the versions of one scenario have different task counts.
- L572: `NewTaskFamilyFlowConfig.allow_single_attempt` defaults to false. A bundle manifest, an activation request or an intake draft that omits it stores false. A stored `TaskFamilyFlowConfig` without the key still reads true.
- L582: `TaskFamilyFlowConfig` adds `document_accent`: the one retired accent name, or absent. Bundle import, push and check refuse another value. The session snapshot freezes it, and the session read sends it as `policy.cowork_brief.document_accent` only when it is set.
- L567: on the study run, `GET /v1/assessment-sessions/{session_id}/debrief` of a single sitting (`attempt_role` `single`) of a one-task family sends the configured study exit in `completion_redirect_url` or `completion_code` once the feedback reaction is recorded, as a Task 2 debrief does.
  A Task-1-only run of a two-task family keeps the platform-minted `completion_code` and no redirect. The task count comes from the session's frozen snapshot, so a later activation does not change it.
- L571: on a one-task run with the improvement bonus on, the run CSV sets `bonus_status` to `not_applicable` on every row; the columns do not change.
- `POST /v1/task-families/{task_family_id}/activate` returns 400 `activation_rubric_global` for a family whose rubric has no owner (`owner_tenant_id` NULL), before any write.
  `POST /v1/operator/scenario-library/scenarios/{scenario_id}/push` and `/revert` return 409 `scenario_rubric_global` for such a scenario, before any write and also on a dry run. A global rubric is shared by every tenant.

## Unreleased - 2026-11-09

See [changelog-2026-11-09.md](changelog-2026-11-09.md).

## Unreleased - 2026-11-08

See [changelog-2026-11-08.md](changelog-2026-11-08.md).

## Unreleased - 2026-11-07

See [changelog-2026-11-07.md](changelog-2026-11-07.md).

## Unreleased - 2026-11-05

See [changelog-2026-11-05.md](changelog-2026-11-05.md).

## Unreleased - 2026-11-04

See [changelog-2026-11-04.md](changelog-2026-11-04.md).

## Unreleased - 2026-11-02

See [changelog-2026-11-02.md](changelog-2026-11-02.md).

## Unreleased - 2026-10-20

See [changelog-2026-10-20.md](changelog-2026-10-20.md).

## Unreleased - 2026-10-18

See [changelog-2026-10-18.md](changelog-2026-10-18.md).

## Unreleased - 2026-10-17

See [changelog-2026-10-17.md](changelog-2026-10-17.md).

## Unreleased - 2026-10-16

See [changelog-2026-10-16.md](changelog-2026-10-16.md).

## Unreleased - 2026-10-14

See [changelog-2026-10-14.md](changelog-2026-10-14.md).

## Unreleased - 2026-10-13

See [changelog-2026-10-13.md](changelog-2026-10-13.md).

## Unreleased - 2026-10-12

See [changelog-2026-10-12.md](changelog-2026-10-12.md).

## Unreleased - 2026-10-11

See [changelog-2026-10-11.md](changelog-2026-10-11.md).

## Unreleased - 2026-10-10

See [changelog-2026-10-10.md](changelog-2026-10-10.md).

Migration note: revision identifiers before `20260811_0001` below are retained
only as historical changelog evidence. OE-1 replaced that chain with the single
irreversible disposable-database baseline `20260811_0001`; old revisions are no
longer addressable upgrade targets.

## Unreleased - 2026-10-06

See [changelog-2026-10-06.md](changelog-2026-10-06.md).

## Unreleased - 2026-10-04

See [changelog-2026-10-04.md](changelog-2026-10-04.md).

## Unreleased - 2026-10-01

See [changelog-2026-10-01.md](changelog-2026-10-01.md).

## 0.7.0 - 2026-07-29

See [changelog-0.7.md](changelog-0.7.md).

## 0.6.0 and earlier

See [changelog-0.6-and-earlier.md](changelog-0.6-and-earlier.md).
