# API Changelog: 2026-11-10

Later changes: see [changelog.md](changelog.md).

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
