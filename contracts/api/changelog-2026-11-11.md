# API Changelog: 2026-11-11

Later changes: see [changelog.md](changelog.md).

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
