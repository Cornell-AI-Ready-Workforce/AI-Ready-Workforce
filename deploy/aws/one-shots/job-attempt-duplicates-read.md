# Duplicate job attempt numbers

If the [census](job-session-census-read.md) reports a nonzero
`duplicate_attempt_numbers`, run this optional read on the reviewed release SHA.
It accepts only the query indexes revision (`20261202_0001_query_indexes`) or
the status checks revision (`20261209_0001_job_status_checks`).

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-job-attempt-duplicates-read <sha>
```

Give the counts to the owner before any repair. Duplicate numbers block the
[attempt rules](job-attempt-rules.md). Do not delete or renumber attempts
without the owner's decision.

The task uses one read-only, repeatable-read transaction under forced row-level
security. It binds each tenant from organizations, public profiles, dispatch
summaries and the isolated migration tenant setting. Check the census coverage
first. Both reads exclude unregistered tenants and take separate snapshots.
The task takes ACCESS SHARE locks only. It sets a 5-second lock timeout and a
60-second statement timeout. It ends with `ROLLBACK` and needs no reverse.

Each SQL notice starts with `job-attempt-duplicates:`. The task prints only
counts with fixed labels, UTC months and recognized categories. Unknown values
print as `[unrecognized]`. On failure the runner reports
`job-attempt-duplicates: failed SQLSTATE <code>` once. Discard a failed run.

- `duplicate_groups` counts tenant, job and attempt number combinations with
  more than one row. It corresponds to the census's `duplicate_attempt_numbers`.
  `rows_in_groups` includes the first row of each group. `jobs_affected` and
  `tenants_affected` count distinct jobs and tenants.
- `job_type`, `job_status`, `group_size` (2, 3, 4+) and `attempt_no` (1, 2, 3+)
  count groups. `attempt_statuses` sorts the statuses in each group and keeps
  repetitions, such as `completed+completed`.
- `first_month` uses the earliest `started_at` in UTC. `gap` measures the time
  between the earliest and latest starts. The four ranges start at zero,
  1 second, 1 minute and 1 hour. Each includes its lower bound.
- `exact_copies` counts groups whose rows agree on all columns except `id`,
  `started_at` and `completed_at`. This includes comparing `status`,
  `error_code` and `error_detail` before masking.
- `matching_score_run` counts groups with at least one score run for the same
  tenant, job and attempt number. `multiple_matching_score_runs` counts groups
  with more than one match. The unique constraint on score runs should keep
  this at zero. `job_has_score_run` counts groups with a score run on the job
  at any attempt number.
- `sessions_affected` and `session_status` count distinct sessions targeted by
  affected jobs within the same tenant (`target_type = 'session'`). Several jobs
  can target one session.
- `attempt_count` counts affected jobs above, equal to or below the number of
  distinct `attempt_no` values on that job, including numbers used once.
  The census's stale-counter check compares the counter with the highest number.

Totals and all three counter comparisons print even at zero. Other breakdowns
show only categories present in the snapshot.
