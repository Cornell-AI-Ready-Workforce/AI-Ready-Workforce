# API Changelog: 2026-11-07

Later changes: see [changelog.md](changelog.md).

- The score-version version label is `recovery_day_v1` (L536). `ScoreVersionBundle` with `draft_13` returns 422 `score_version_label_unknown`. A `steps_v1` score run and result store `recovery_day_v1` as `rubric_version`, and the record as `version_label`.
- `AdaptiveFlexibilityV3` adds `steps`, a list of `AdaptiveStep` `{step_id, name}`. A `steps_v1` Task 2 card holds 0 to 2 steps that were no in Task 1 and yes in Task 2, hardest first by rubric tier (L505). Of two new nested steps, only the stronger is listed, and the next new step fills the slot (L534). `name` is the step's plain question. A `moves_v1` card leaves the field out.
- `AdaptiveFlexibilityV3` adds `steps_line`, a string or null: the sentence that names the steps in the person's voice (L533). A `steps_v1` Task 2 card always sends it, as null with no step. A `moves_v1` card leaves the field out.
- A `steps_v1` scenario's `ScenarioTask` lists `adaptive_flexibility` in `label_only_dimensions`, not in `dimensions`, as a `moves_v1` one does.
- `CandidateWorkspaceMessageCreate` adds `attached_artifact_ids`: at most 50 ids of the session's source files ([candidate runtime](../../architecture/candidate-runtime.md) § Attached sources).
  An id that is not a source of this session, or an id sent twice, returns 422 `workspace_attachment_not_source`. A `metadata` that sets `attached_artifact_ids` returns 422.
  `CandidateWorkspaceMessage` adds `attached_artifact_ids` (`[]` when none). The stored message metadata and research export message rows carry the ids under that key.
- New event `workspace_source_attached`: `{artifact_id, message_id, reattached}`, one per attached id, written in the message's transaction. It is not scoring evidence.
- A `starting_suggestion` message also accepts the new starter text "Briefly describe each attached source in 1-2 sentences". The Study 1 starter text stays accepted.
- An Assistant turn reads only the sources attached so far. A read of another source returns the tool error `source_not_attached`.
- The workspace conversation read adds turn progress ([candidate runtime](../../architecture/candidate-runtime.md) § Conversation and permissioned writes).
  `active_turn` adds the required `progress`: `{steps}`. A step is `{kind: "model", heading}` (heading null when filtered) or `{kind: "tool", label}`, with `started_at` and `ended_at` (null while it runs or when the turn ended during it).
  The new item kind `assistant_turn` shows each ended turn: `assistant_turn_id`, `request_message_id`, `started_at`, `ended_at`, `outcome` (`completed`, `stopped` or `failed`) and `steps`.
  A stop before the turn started gives a `stopped` item at the stop event's position, with `steps` `[]` and `started_at` and `ended_at` both at `cancelled_at`.
  In a stopped or failed turn, a step that ran at the end keeps `ended_at` null. A tool step shows its finished label. A model call without a record yet shows as one model step with a null heading, which its record replaces in the same place.
  Breaking: `active_turn.activity` and the item kinds `assistant_activity` and `assistant_stopped` are removed.
