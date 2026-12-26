[`library-org-read.sql`](library-org-read.sql): read only. First output:
`library-org-read: library organizations <n>`. Counts runs, non-preview
participants, non-preview sessions by status, `between_tasks_scored`, and
`between_tasks_open` (`attempt_index = 1`, no launched Task 2).
Accepts `20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` and `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`.

