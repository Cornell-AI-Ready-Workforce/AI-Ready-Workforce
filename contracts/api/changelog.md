# API Changelog

Last verified: 2027-01-01 (workspace runtime profile removed; Task 2 launch refusals, SLO probes, dashboard counts and measured skills, session scoring dimensions, keyed tryout errors, 2026-11-10 and 2026-11-11 entries moved to their dated files; keyed tryouts; L760: ScoringUnit adds optional dimensions, and a subset unit scores with no overall; L730: model-options reports gemini-4-hydrogen as the evaluator and feedback_chat default and gemini-4-neon as the codesign default; L711/L712: session detail returns the library scenario slug; L704: model-options reports gemini-4-hydrogen as the assistant default and a required model; the SSO callback refuses a globally disabled user; SSO audit rows drop email; a score job result, an evidence packet, a public report and an interpretation breakdown drop model confidence; L544: candidate-data.zip adds feedback_chat_messages; the purge proof adds feedback_chat_messages_purged; one named scoring protocol, steps_v1: any other stored value or a missing key is retired; AdaptiveFlexibilityV3 drops moves and AdaptiveMove; typed tenant ai_policy and tenant_ai_policy_invalid; server profiles and L603 look values; activation_rubric_global and scenario_rubric_global; L567-L582: one-task arms and feedback_arm_requires_two_tasks, chat on a single sitting, reassignment at a new library version, scenario_task_count, allow_single_attempt default false, document_accent, bonus_status not_applicable; 2026-11-09 and 2026-11-08 entries moved to changelog-2026-11-09.md and changelog-2026-11-08.md; 2026-10-18, 2026-10-17 and 2026-10-16 entries moved to changelog-2026-10-18.md, changelog-2026-10-17.md and changelog-2026-10-16.md; the dry-run sessions CSV drops confidence; L539: the Task 2 report and assisted submission reads over a retired Task 1 answer; L541: reviewer profile retired_score_excluded_count; study entry refuses an open retired session; scoring_unit_required; L541: NewTaskFamilyFlowConfig accepts steps_v1 only and a retired value keeps its named code; L541: re-entry, slide-readout submit, reassignment and unscored candidate pages refuse a retired session; fairness smoke runs count retired sessions apart; L550: a single-task launch freezes ai_feedback; L539: stored score copies return 409 or score_status, pre-L539 research archives return 410; 2026-11-07 entries moved to changelog-2026-11-07.md; 2026-11-04 entries moved to changelog-2026-11-04.md; L541: aggregates count retired scores apart, launch refuses a retired family, score-completion averages, job results and candidate-data job and delivery rows leave out retired scores; 2026-11-02 entries moved to changelog-2026-11-02.md; L540: remove Practice; L539: remove the moves scorer and the legacy scorer, readers included; score version label recovery_day_v1; 2026-10-20 entries moved to changelog-2026-10-20.md; 2026-11-05 entries moved to changelog-2026-11-05.md; steps_v1 feedback chat; steps_v1 Adaptive Flexibility steps; attached sources on workspace messages; conversation turn progress; 2026-10-14 entries moved to changelog-2026-10-14.md; 2026-10-13, 2026-10-12 and 2026-10-11 entries moved to changelog-2026-10-13.md, changelog-2026-10-12.md and changelog-2026-10-11.md; operator score-version import; 2026-10-10 entries moved to changelog-2026-10-10.md; steps_v1 scoring protocol and flow_config.scoring_binding; scenario bundle import dry run and its writes; unknown flow_config keys refused on import and push; workspace format fields; scorers 0.36.0 and 1.11.0; binary and purged payload values; source_html_v1 sources and quote context items; 2026-10-06, 2026-10-04 and 2026-10-01 entries moved to changelog-2026-10-06.md, changelog-2026-10-04.md and changelog-2026-10-01.md; output_html_v1 outputs, output transactions and material_formats; research export schema 1.7)

## Unreleased - 2027-01-01

- Removed `POST /v1/webhooks/resend`. Email readiness now returns
  `not_applicable` for the webhook check on all deployments.

- Breaking: removes the model mode of assessment generation. A model no longer writes task variants,
  rubrics or source materials.
  - `POST /v1/business-context/packs/{pack_id}/draft-task-family` requires a body with
    `generation_mode: authored` and `authored_content`. `variant_count` accepts 1 to 20.
  - `POST /v1/cases/{case_id}/generate` requires a body with `mode: fixture` and `template_id`.
  - Both request bodies refuse unknown fields, which include `model_override`, `reasoning_effort` and
    `thinking_budget_tokens`, with HTTP 422.
  - A model-mode job that is still in the queue fails on its next claim with `validation_error` and
    `generation_model_mode_retired`. It does not retry.
- Breaking: removes staff reads that no web page or script calls: `GET /v1/employer/dashboard`,
  `GET /v1/employer/cases`, `GET /v1/employer/cases/{case_id}`, `GET /v1/employer/reports`,
  `GET /v1/employer/reviewers/{reviewer_id}`, `GET /v1/employer/anchors/{anchor_id}` and
  `GET /v1/employer/workspace-settings`. `GET /v1/employer/reports/{session_id}`,
  `/review-queue`, `/candidates` and `/cohorts` stay.
- Breaking: removes `review_form.anchor_links` from `GET /v1/assessment-templates/{template_id}`. The files
  it named were served only by the removed anchors route.
- Breaking: removes `POST /v1/source-packs/mock`. `POST /v1/source-packs` creates a pack.
- Breaking: removes the red-team, fairness and release-gate routes, which no web page or client calls:
  `POST` and `GET /v1/redteam/runs`, `GET /v1/redteam/runs/{run_id}`, `POST` and
  `GET /v1/fairness/smoke-runs`, `GET /v1/fairness/smoke-runs/{run_id}`,
  `GET` and `PUT /v1/release-gates/{gate_id}/snapshot`.
  - Stored runs stay in the database. `GET /v1/operator/candidate-data.zip` holds only the runs that target
    one session. `GET /v1/jobs/{job_id}/result` still serves stored job results. It returns HTTP 409 for a
    fairness result that holds a retired score.
  - A `redteam` or `fairness_smoke_run` job that is still in the queue fails on its next claim with
    `validation_error` and `job_type_retired`. It does not retry.
- `GET /v1/meta/version` includes the required boolean `production` from the API runtime mode.
- `POST /v1/dev/organizations/cleanup` preserves the scenario library and returns HTTP 409 for an unsafe database target or a restricted scenario whose recipient would be removed.
- `DELETE /v1/operator/organizations/{organization_id}/scenarios/{scenario_id}` accepts the optional query
  parameter `assignment_id`. If another assignment is active, the route returns HTTP 409 with
  `scenario_assignment_changed` and removes nothing.

## Unreleased - 2026-12-25

- `POST /v1/assessment-launch` returns HTTP 409 with `task1_feedback_pending`
  when a direct Task 2 launch in `ai_feedback` or `ai_feedback_chat` precedes
  publication of the Task 1 cards. The `self_reflection` group has no Task 1 cards.
  All four Task 2 launch refusals now put the same code in `error_code`,
  `detail` and `error_detail`. For `self_reflection_required`,
  `feedback_reaction_required` and `score_pending`, this replaces `conflict`
  in `error_code`. Clients can still read the original code from `detail`.
- Breaking: removes `GET /v1/sessions/{session_id}/workspace/runtime-profile` and the schemas
  `CandidateRuntimeProfile` and `CandidateRuntimeProfileResourceLimits`. The route now returns 404.
  The Assistant has no shell tool on any deployment, and `AIW_SESSION_EXECUTOR_BACKEND` is no longer read.

## Unreleased - 2026-12-24

- `GET /v1/slo/probes` removes the score drift check from `probes`.
  Clients that check for a fixed set of keys must now expect `database`,
  `audit_chain`, `memory_eval`, `queue_runtime` and `evaluator_conformance_artifacts`.

## Unreleased - 2026-12-19

- Breaking dashboard response change for organization and operator portal views.
  Replace `deliverable_quality_bands` with `people_scored` counts for `task_1`,
  `task_2` and `both`. The dimension list omits `deliver`. A single scenario
  without current scores lists the skills from its assigned unit.
  Adaptive Flexibility stays unavailable. Update the API and app together.
- Scenario tasks list measured skills from the steps unit, including skill subsets.

## Unreleased - 2026-12-17

- `GET /v1/sessions/{session_id}` adds the required nullable field `scoring_dimensions`. The frozen unit determines which dimensions appear, in delegation, description, discernment, diligence order. A unit without a dimensions list returns all four. A session without a unit returns null.
- `POST /v1/assessment-open-entry` returns 503 with `error_code` set to `scenario_unavailable` when a shared tryout key has no configured run. Other service failures keep their existing error codes.

- `POST /v1/assessment-open-entry` accepts an optional `key` on the shared host. The keys are `recovery-day`, `customer-faq`, `public-notice` and `customer-complaints`. An unconfigured key returns 503. Organization hosts still send the host-derived `org_slug` in the request body. Supplying both `key` and `org_slug` returns 422. Omitting both selects the configured shared default.
- `POST /v1/operator/tryout` accepts `key` (default `recovery-day`). Tryout responses include the key. `GET /v1/operator/tryout/entries` lists configured entries. `DELETE /v1/operator/tryout/entries/{key}` removes a link and keeps its assignment. Both writes support `dry_run`.
- `ScoringUnit`, the `scoring` section of a scenario bundle, adds the optional `dimensions` list (L760). It names the steps dimensions the unit scores: one or more of `description`, `delegation`, `discernment` and `diligence`, each once. A unit without the key scores all four, and its frozen `unit_sha256` does not change.
  The bundle import, push and check return 422 `validation_error` for an empty list, an unknown name or a repeat. They return 422 `scoring_dimensions_task2` for a unit that names fewer than four dimensions and has a Task 2, and 422 `scoring_dimension_unscored:<dimension>` for a named dimension with no scored step.
  For such a unit, the library refusals `scoring_gate_required:<gate>` and `scoring_unit_invalid` with `unit_dimension_items_minimum`, `unit_exclude_items_floor` or `unit_discernment_set_locked` apply only to the named dimensions. An item or gate of another dimension returns 422 `scoring_item_dimension_undeclared:<item>`, whether it comes from the library choice, a unit without a library choice or a judged item row.
- A steps_v1 score of a unit that names fewer than four dimensions stores `overall_score` null and a `session_record` with only the named dimensions. `AssessmentDebrief` returns one `fluency_sections` entry per named dimension, `overall_score` and `overall_score_out_of_5` null and `top_tip` null; `SelfReflectionStatus.overall_score_out_of_5` is null. These fields were already nullable. The participant export leaves the other dimensions' cells and the overall cells empty.
  A fairness smoke run leaves such a score out of its overall metrics, and its `summary` adds `subset_score_excluded_count`.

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

See [changelog-2026-11-11.md](changelog-2026-11-11.md).

## Unreleased - 2026-11-10

See [changelog-2026-11-10.md](changelog-2026-11-10.md).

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
