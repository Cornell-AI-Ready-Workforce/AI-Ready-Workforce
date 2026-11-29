# API Changelog: 2026-10-17

Later changes: see [changelog.md](changelog.md).

- Moves debriefs add `level`, `level_label`, `level_status`, `explanation`, and `moves` to `adaptive_flexibility_v3`.
  Each move has `move_id`, `name`, `status`, and `status_label`.
  Levels are `minimal`, `moderate`, or `strong`; no opportunities produces a null level.
  AF stays `generating` until the judge completes its hedge, repair, and fresh-resample policy.
  Judge failure serves `status: ready` with `level_status: failed`, null level and explanation, and unchanged code move statuses.
  Provider failures retry while job attempts remain. An unsaved failed level retries, then fails the job with `moves_adaptive_level_persistence_failed`.
  Records without level fields serve null `level_status`, `level`, `level_label`, `explanation`, and `moves`.
  The code count remains unchanged. The level contributes to no score.
- Task 2 fluency sections restore `prior_attempt_score` from the Task 1 served run's exact score divided by five.
  Deliverable Quality, Task 1 sections, and Adaptive Flexibility have no prior numeric score.
- Research export schema `1.4` adds `adaptive_level`, `adaptive_level_status`, `adaptive_explanation`, and `adaptive_labels` to score records.
  `adaptive_shadow.output` replaces `text` with `level` and `explanation`; labels remain available.
  Export readers accept schema 1.4. Retained evidence content remains `moves_content_v3` because its fields did not change.
