# Unit pin census

Requires `20261113_0001_call_metrics` or
`20261202_0001_query_indexes` and `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. The transaction takes one
repeatable-read snapshot, keeps row-level security on, and ends in `ROLLBACK`.
It reads tenant by tenant from the lifecycle census registry. The statement
timeout is 300 seconds. The lock timeout is 5 seconds.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-unit-pin-census-read <sha>
```

Use the registered release image that contains this file and keep the
`unit-pin-census:` notices from the migration task log. Use the counts only
if the runner also reports `schema-one-shot: OK file=unit-pin-census-read.sql`.
Wait for the runner's result before starting a migration, deploy or other
one-shot because the census holds read locks for up to 300 seconds and a
migration waiting for those locks can block new requests.

| Notice | Fields and meaning |
| --- | --- |
| `unit` | Tenant and family, source (`family` or `frozen`), family version and status for a current family, label, unit SHA-256, rubric source, and the two stored binding and facts pins. Current hashes use the engine's canonical JSON. Frozen hashes come from the snapshot. One frozen row represents each combination of family, label, hash and binding pins. |
| `pin` | Tenant, family, source, label, and unit hash identify the corresponding unit. `file` and `pin` give the basename and SHA-256 of a package file referenced directly inside its embedded rubric. A package rubric prints its basename on the `unit` line. Its contents come from the image. Transitive pins also require the image. |
| `sessions` | Count by tenant, family, frozen label and hash, preview flag (`t` or `f`), and session status. `newest_launch` is the maximum session `created_at`. Either preview flag makes the session a preview. |
| `open` | Count by tenant, frozen label and hash for non-preview sessions. `open` counts sessions outside `scored` and `void`. `between` counts non-void Task 1 sessions with no linked, launched non-preview Task 2 in any status. Age uses session `updated_at`. The three age buckets count the union once per session: under one day, one through seven days, and over seven days. Only groups with an open or between-task session print. |
| `records` | Count of stored `steps_v1` result rows by tenant, rubric version, recorded rubric SHA-256 and run mode. `newest` is the maximum `scored_at`. Includes historical runs. |
| `revisions` | Count of stored library revisions by tenant and bundle scoring label. `newest` is the maximum revision `created_at`. |
| `tenants` | Number of distinct tenants visited. |
| `coverage` | Per tenant-owned table, the exact registered-tenant row count before section filters and the whole-table planner estimate, or `unknown` when unavailable. |

An estimate above `counted` can signal unregistered rows, but stale or
unavailable estimates cannot establish complete coverage.

Timestamps are UTC. `-` marks a missing or inapplicable value.
`no-unit` marks an absent unit. `unreadable` marks a document or unit
shape that could not be read. `unprintable` masks a value outside its pattern
or a family hash that cannot be computed. `other` masks a status or mode
outside the declared values. `none` also marks a missing run mode.
A masked group can combine several raw values, so it cannot identify one unit hash.

The census prints no participant text, email, session ID, path, unit text,
or rubric text. A label must match the steps version format and fit in
32 characters. IDs, file basenames and hashes use fixed ASCII patterns.

The open counts are an upper bound for registered tenants. They include legacy
sessions without a stored unit and do not check run closure, expiry, revocation,
protocol or current package bytes. Revisiting Task 1 feedback in a bonus run
can still compile its unit after Task 2 launches, outside these counts.
A later launch or status change can change the counts.
