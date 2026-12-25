# Capacity census

Run only with owner approval on an image that contains the SQL.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-capacity-census-read <sha>
```

The migrations task reports totals in `capacity-census:` notices. Use them
only if the task succeeds. It rolls back a read-only, repeatable-read
transaction. The lock timeout is 5 seconds and the statement timeout is
60 seconds. PostgreSQL displays that duration as `1min`.

Database size covers the whole database. The ten largest public tables
include indexes and TOAST in `total_bytes`. The separate `toast_bytes`
value is part of that total. The compression setting is the current default.

Row-level security stays on. The census visits tenants in organizations,
public profiles, dispatch summaries and the isolated migration setting.
Tenants outside this registry are absent from the following totals.

- Each UTC creation month shows the session count and mean stored bytes.
  The sum includes column values on sessions and public tables linked by
  tenant and session ID. It counts compressed values at their stored size.
  It excludes row and page overhead, indexes, unrelated rows and records
  linked only through other keys.
- Each UTC day shows the peak number of simultaneous sessions, including
  idle ones. A session opens at creation and closes at submission. When
  no submission time exists, active, ready and in-progress sessions count
  through the census time. Other sessions close at their last update.
  A close and a start at the same instant do not overlap.
- Score queue wait spans job creation to the first claim of attempt one.
  The p95 uses all claimed score jobs. No claims gives a null result.
- Failed calls group by requested model and recorded HTTP 4xx or 5xx code,
  or by an explicit error or failed finish reason. Calls without a persisted
  failure signal are absent. The scorer skips calls with no served model.
- The largest organization count uses employee links, unique by email
  within an organization. It includes invitations before the first launch.
