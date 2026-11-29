# Performance monitoring

Status: canonical | Last verified: 2026-10-28

## Measurements

Browser performance export requires `NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=true` at build time.
The production Dockerfile enables this build argument by default; local npm builds remain opt-in.
Server export requires `AIW_TELEMETRY_ENABLED=true` at runtime.
The existing assessment evidence stream remains separate.

The browser records workspace readiness, tab changes, file previews, save confirmations, and workbook sheet changes.
It also records assistant first response and completion, submission to results, feedback readiness, and organization dashboard readiness.
Human input gates do not count toward submission-to-results time.
The browser drops a results measurement when self-assessment or manual refresh delays the result.
Accepted submissions carry timestamps across a full page load through sessionStorage, without identifiers.
The next document consumes this handoff once, within 60 seconds.
Core Web Vitals record LCP, INP, and CLS for workspace, feedback, results, and organization pages.
Durations use seconds; CLS has no unit.
Results means the reflection page; organization means the organization dashboard.
Vitals report once per document and exclude soft navigation and back-forward-cache restoration.
They describe the first visible visit; later interactions can exceed the recorded INP or CLS.
Hidden pages cancel active duration measurements, which reduces successful samples for long waits.

`POST /api/telemetry/performance` accepts at most 20 measurements and 8 KiB per request.
It requires a same-origin JSON request and an issued assessment binding or a verified staff session.
Duration measurements cannot exceed one hour.
Completion timestamps must fall within the previous 15 minutes or the next minute.
The intake rejects unknown fields, operations, and page labels.
It exports no session, tenant, candidate, URL, artifact, prompt, or content fields.
Browser measurements remain advisory because clients supply them.

Owned browser requests carry W3C trace context through `next.proxy`, `next.upstream`, the API, and database spans.
Background polling does not inherit an unrelated user operation.
The Next.js exporter permits only bounded operational spans and removes events, links, exception text, and trace state.
Browser sampling flags cannot force collection.
Client-chosen trace IDs can affect deterministic sampling; browser telemetry is not a trusted security signal.
`next.upstream` ends when response headers arrive; `next.proxy` covers the route handler.
HTTP 304 responses count as successful reads.
Next.js error rates count server and transport failures; ordinary 4xx responses do not breach service-error alarms.
Caller aborts count as cancelled; upstream deadlines count as errors.

The app emits individual CloudWatch EMF samples for browser and Next.js durations.
These samples support p50 and p95; backend OTLP histogram summaries support counts, sums, and means.
All backend histograms export DELTA values to prevent repeated cumulative counts.
Metrics are unsampled; trace sampling defaults to 10%.
App shutdown can drop the final queued spans.

| Metric or operation | Boundary |
| --- | --- |
| `db.pool.acquire` | Public pool acquisition, including waiting, connection creation, reconnect, and pre-ping. |
| `db.query` | Driver statement execution, including database waits; excludes result fetching and commit. |
| `db.transaction` | SQLAlchemy begin through driver commit, rollback, invalidation, or pool return; includes application time. |
| `db.commit` | Driver commit round trip; excludes ORM flush. |
| `aiw.db.queries_per_request` | One observation per completed API request, including zero-query and failed requests. |

Request query counts include ASGI cleanup and awaited background work before the request returns.
Detached work after return does not change the observation.
Dimensions contain service name, route template, bounded HTTP method, and outcome.
Unmatched routes use `unmatched`; unknown methods use `OTHER`.
Failed statements mark their transaction as failed, including statements later recovered through application logic.
Database hooks export no SQL or parameters.

## Dashboard and alarms

The `aiw-staging-performance` dashboard combines browser, Next.js, API, worker, and database measurements.
Database panels use existing RDS metrics and Performance Insights counters.
They include active sessions, CPU and non-CPU load, blocked transactions, deadlocks, storage latency, and disk queue depth.
The monitoring change does not change the database tier or Performance Insights mode.

New alarms use the existing SNS topic and the owner's sensitive policy:

- Successful p95 above 1.5 times its measured baseline, with at least 20 successful samples per minute.
- Errors above 2% of completed operations, with at least 20 completed samples per minute.
- Two breaching periods within three one-minute periods.
- Missing periods do not breach; cancelled operations do not enter the error denominator.

These alarms send ALARM notifications only.
Their OK state means no eligible breach; it does not establish traffic, ingestion, or measured recovery.

Latency alarms exist only for operations with verified positive baselines.
`performance_latency_baselines_pending` names operations without configured baselines.
An empty baseline map creates no latency alarms; error alarms remain available.
Configuration validation does not establish metric ingestion or notification delivery.

## Release comparison

`apps/api/scripts/performance_baseline.py` captures CloudWatch measurements through guarded authmux access.
It preserves whole-window percentiles and per-minute p95 and sample counts.
It never averages percentile values.
Windows span three minutes through 24 hours, with whole-minute boundaries within the previous 14 days.
Windows end at least 20 minutes before capture, allowing late browser samples and ingestion to settle.
Terraform baseline export requires 100 successful samples and a positive p95 for each selected operation.

Reports record account, region, environment, workload, source, release SHA, and UTC window.
Release SHA, environment, source, and workload are operator assertions, not CloudWatch dimensions.
Verify a stable deployment before selecting a release window.
Synthetic windows require exclusive traffic; concurrent production traffic must be labeled `live`.
Comparisons require equal window lengths, matching provenance and operations, and no overlap.
Insufficient observations return a failing status rather than a performance pass.
The comparison applies the same minute-level alarm policy.

The [telemetry runbook](../deploy/aws/otel/README.md) defines bounded synthetic workload controls.
The baseline CLI provides `capture`, `compare`, and `tfvars` commands with explicit output paths.
Live baseline collection depends on traffic; local tests cannot establish a production baseline.
