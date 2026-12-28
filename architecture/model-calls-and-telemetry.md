# Model calls and telemetry

Status: canonical | Last verified: 2026-12-28

## Model calls

Call records store five nullable observation columns, added by migration `20261113_0001_call_metrics` (follows
`20261115_0001_score_promotions`). Four are integers; `stage` is a label. Production applies it through the guarded `deploy/aws/one-shots/llm-call-metrics.sql`,
which also holds a commented reverse. Provider-layer calls and steps scorer calls fill them:

- An Assistant attempt starts after the retry loop's ownership, deadline and hedge checks, before client and connection setup. A scorer send starts before connection setup. Both timings therefore include connection setup and the wait for response headers.
- For provider-layer calls, `latency_ms` covers every attempt and retry wait, while the two timings cover only the recorded attempt. After a retry, the two timings and `latency_ms` do not share a start.

## Operational telemetry

Staging alarms use the existing SNS topic:

- Terraform validation does not establish alarm delivery or a quiet production baseline.

Job insertion captures the current W3C trace parent in the nullable
`job_runs.trace_parent` column, outside user-supplied payloads. Each attempt
continues that trace through `job.execute`, nested `provider.call` spans, and a
`job.complete` commit span. Trace context never grants tenant authority or changes
lease, retry, cancellation, or idempotency rules. Jobs created without an active
trace start a new trace when processed. Existing queue SLO metrics cover leases.

`aiw.operation.duration` separates eligible queue wait (`job.queue`), database
driver execution (`db.query`), provider calls (`provider.call`), and total attempt
execution (`job.execute`), in seconds:

- Provider and database operations inherit the bounded job type through copied contexts, including parallel scoring calls. Shared and isolated database engines use the same SQL-free timing hooks.
- Scorer sends add samples to the worker's `provider.call` series from the release that adds this span. The staging panel "API and worker operation means" ([performance-dashboard.tf](../deploy/aws/terraform/staging/performance-dashboard.tf)) plots that series without `job.type`, so its mean shifts at that release without a latency change. A before/after comparison of `provider.call` must split by `job.type` or must not span that release.
- The collector publishes `job.type` series for every job type except the two scheduled ones, `assessment_autorevoke` and `session_timebox_sweep`. It publishes no `http.server.request.duration` series.
- Separate pool, transaction, commit, and request query-count metrics follow the [performance monitoring contract](performance-monitoring.md).
- Parallel provider durations overlap and must not be summed into wall-clock latency.
- The [scoring latency runbook](../deploy/aws/otel/README.md) defines comparison and validation steps.

Pre-batch database and load gates run before large participant batches. The
[pre-batch runbook](../deploy/aws/README.md#pre-batch-database-gate-406) defines the
commands, evidence, and thresholds, and the [load test runbook](../deploy/scale/README.md)
defines the load budgets;
`apps/api/scripts/scale_gate.py` and `scale_plans.py` implement them:

- SQL, EXPLAIN execution, and trigger times are diagnostic on shared hosts; they do not establish production capacity.

`make load-test-local` drives one-tenant arrivals, conditional workspace polling,
tool turns, saves, scoring workers, self-assessment, feedback chat for the chat group, and Task 2
launch. The driver pauses Task 2 at handoff so the timebox sweep cannot submit
it while other participants finish. Only the plan gate seeds future retries.
The load gate samples the web app, API, worker, and database containers.

Both gates pin a local Docker socket and lock the output directory through cleanup.
They verify resource ownership before removing the stack on exit or signal.
Only the load gate builds and removes API and web images.
For HTTP 202 turns, the gate joins synthetic provider calls to the matching
conversation completion by turn seed. Every participant needs a measured turn.

AWS API, app, and worker task definitions enable export to a pinned ADOT sidecar on
task-local loopback:

- The task role and its bootstrap permission boundary permit only the X-Ray write operations the exporter requires.
- Activation order: bootstrap IAM boundary and staging log group changes, then the additive job migration, then API and worker release together. These deployments are manual. The telemetry configuration and local conversion smoke do not establish live AWS ingestion.
- The data policy follows the [FastAPI telemetry configuration](https://fastapi.tiangolo.com/advanced/opentelemetry/), [AWS X-Ray exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/awsxrayexporter), and [CloudWatch EMF exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/awsemfexporter) contracts.
