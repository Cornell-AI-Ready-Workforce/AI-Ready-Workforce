# API Changelog: 2026-11-09

Later changes: see [changelog.md](changelog.md).

- Breaking: `GET /v1/dry-run-metrics/sessions.csv` drops the `confidence` column, because no surface shows model confidence (DESIGN.md §7). `has_human_review`, `has_appeal` and `score_status` each move one column to the left.
- L541: `EmployerReviewerProfileResponse` adds the required field `retired_score_excluded_count`. `dim_bias` leaves out a reviewed session whose served score is retired, and the field counts those sessions.
- L539: `GET /v1/employer/reports/{session_id}` and the assisted modes of `GET /v1/submissions/{submission_id}` of a Task 2 whose Task 1 score is retired return 200, not 409. They serve no Task 1 score, and the report's `evidence_summary.attempt_2_delta_count` is 0.
- L541: `POST /v1/assessment-study-entry` returns 409 `scoring_protocol_retired:<protocol>` when it resumes an open session frozen on a retired protocol. It refuses before an expired journey freezes the session and before any write.
