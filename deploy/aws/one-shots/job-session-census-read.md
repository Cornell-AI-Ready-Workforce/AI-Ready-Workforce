# Job and session census

Run before status installation and before either attempt index build:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-job-session-census-read <sha>
```

The migration task uses a read-only, repeatable-read transaction. It binds each
tenant from organizations, public profiles, dispatch summaries, and the
isolated migration tenant setting. Forced row-level security stays on.
The census cannot see rows outside that registry. Each `coverage` line shows
the exact row count for registered tenants and PostgreSQL's whole-table planner
estimate, or `unknown` if unavailable. An estimate above the count can mean
some rows belong to unregistered tenants. Investigate the gap before relying
on the census. Estimates can be stale, so a match or an unknown estimate does
not prove full coverage.

Task log lines start with `job-session-census:`. They show status counts and
totals for job runs, job attempts, sessions and score runs, then the counts
below. Unknown values print as `[unrecognized]`. Each distinct value still
has its own count row, and no stored text or identifier is printed. The
read takes ACCESS SHARE only. It stops on a lock wait over 5 seconds or a
statement over 60 seconds. An error prints one fixed failure line with a
SQLSTATE instead of data. A failed run is not a census.

- Any `[unrecognized]` row for `job_runs`, `job_attempts` or `sessions`
  blocks **installation** of the checks. NOT VALID still rejects inserts
  and updates, including unrelated updates to an invalid old row. Repair
  the old statuses first and rerun the census. Score-run counts are diagnostic.
- A nonzero `duplicate_attempt_numbers` or `jobs_with_multiple_running_attempts`
  stops the attempt rules. Bring the counts to the owner. Do not renumber or
  delete attempts without the owner's decision. Status installation and
  validation do not depend on the attempt rules and can proceed if the status
  checks are clear. Dispatch does not use either index, but the revision chain
  requires successful attempt rules before dispatch or the roll.
- A nonzero `jobs_with_stale_attempt_count` also stops the attempt rules.
  It counts jobs below a stored number in `job_attempts`. The build preflight,
  final revision step, and Alembic guard check this same condition.
- `jobs_with_stale_score_attempt_count_only` counts jobs below a stored number
  in `score_runs` but not in `job_attempts`. This is a repair item, not a build
  blocker. [The attempt runbook](job-attempt-rules.md) covers both repairs.
- A nonzero `running_attempts_on_final_jobs` needs separate review. One
  orphan running attempt does not by itself violate either index. The
  [orphan repair](orphan-job-attempts.md) may be applicable.

This stage does not change the schema or data and has no reverse.
