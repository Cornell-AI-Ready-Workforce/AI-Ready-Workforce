# Scoring latency

Set these variables on the API and worker processes connected to an OTLP collector:

```sh
export AIW_TELEMETRY_ENABLED=true
export AIW_TELEMETRY_OTLP_ENDPOINT=http://127.0.0.1:4318
export AIW_TELEMETRY_SAMPLE_RATIO=1
```

Use full trace sampling for bounded synthetic runs. The normal default is 0.1.
Deploy the matching ADOT configuration, including its request query-count declaration.
Local code changes do not activate a new release or prove live CloudWatch ingestion.

Filter `aiw.operation.duration` by `job.type=score` and `service.name=aiw-worker`.
CloudWatch has no `job.type` series for the scheduled jobs `assessment_autorevoke` and `session_timebox_sweep`, and no `http.server.request.duration` series.
Read request latency from the `request_completed` lines in the API log.
Durations use seconds. Histograms export DELTA count, sum, and latency buckets through 600 seconds.

| Operation | Measurement | Boundary |
| --- | --- | --- |
| `job.queue` | Time eligible for a worker | Created to claim; retries start at `next_attempt_at`; reclaimed jobs start at lease expiry |
| `db.query` | Driver execution per database statement | Includes database lock waits; excludes application pool checkout, row fetching, and commit |
| `db.pool.acquire` | Pool acquisition | Includes waiting, connection creation, reconnect, and pre-ping |
| `db.transaction` | SQLAlchemy transaction lifetime | Begin through commit, rollback, invalidation, or pool return; includes application time |
| `db.commit` | Driver commit round trip | Excludes ORM flush |
| `provider.call` | Time inside each provider call | Includes the provider transport; application-side work outside the call is excluded |
| `job.execute` | Scoring attempt execution | Includes scoring preparation, database work, and provider calls |
| `job.complete` | Successful result commit | Separate from the scoring executor |

`outcome=error` records failed operations. Queue measurements describe claimed jobs only;
use existing backlog and lease metrics for jobs still waiting.
Retries create separate attempt measurements. Scheduled backoff is not worker congestion.
API submission traces link to worker spans through the stored W3C trace parent.
Provider and database spans inherit scoring labels across copied thread contexts.
SQL, parameters, candidate identifiers, prompt text, response text, and exception prose are not exported.

`aiw.db.queries_per_request` counts driver executions per completed API request, including failed statements and zero-query requests.
Dimensions contain service name, route template, bounded HTTP method, and outcome.
The [performance monitoring contract](../../../architecture/performance-monitoring.md) defines browser metrics, alarms, and release comparisons.

Compare the same synthetic assessment, data size, concurrency, model, and provider settings across runs.
Capture request-to-result wall time separately from worker attempt time.
Inspect each trace for overlapping calls and application work between spans.
Do not subtract percentile values or add parallel provider durations to estimate an unexplained remainder.

The existing GET-only load pilot does not invoke scoring and cannot measure provider latency.
Use the normal scoring submission flow with a synthetic candidate for provider-inclusive measurements.
No provider-inclusive benchmark or production deployment runs automatically from this setup.

## 100 active workspaces, simultaneous submissions

`apps/api/scripts/workspace_load.py` uses 100 independent candidate sessions in one synthetic tenant.
Each session reads artifacts, conversation, progress, and one editable artifact every five seconds.
Each cycle saves a new revision in the artifact's resolved format with optimistic concurrency checks.
After five minutes, all participants pass scoring preflight and submit through a shared barrier.
The driver polls each returned scoring job until completion, failure, or the 15-minute deadline.
Workspace activity covers API reads and saves; it excludes browser rendering and assistant chat calls.

Initial gates:

- Every workspace request succeeds, and every scoring job completes.
- Read, save, and submission p95 each stay below 500 ms.
- Client submission start times span at most one second; network arrival times can differ.
- Every scoring result completes within 900 seconds of submission.

These budgets define the first benchmark. They are not measured capacity or production service guarantees.
Preparation failure aborts the submission barrier. A scoring failure leaves other jobs running and fails the report.
The driver does not retry failed writes or cancel submitted jobs.

The manifest contains exactly 100 entries with distinct session IDs, candidate tokens, and artifact IDs:

```json
[
  {
    "session_id": "<active assessment session UUID>",
    "token": "<candidate access token>",
    "artifact_id": "<editable artifact UUID>",
    "save_contents": ["<approved synthetic revision A>", "<approved synthetic revision B>"]
  }
]
```

Each candidate needs a fresh active assessment session with acknowledged preflight and every required deliverable selected.
The session policy must enable `direct_edit_capability_version=1.0`.
The artifact format must be `text`, `csv`, `json`, `html_text`, `document_v1`, or `output_html_v1`.
Any other format fails the participant with `scale_artifact_format_unsupported:<format>`.
A `document_v1` save replaces the text of the first paragraph or list item with the manifest text.
An `output_html_v1` save replaces the first body paragraph with the manifest text.
Both revisions must differ from each other and the initial content. Each can contain at most 200,000 characters.
Candidate tokens must remain valid through the full run. The scoring worker must be healthy.
Use the same published instrument, model, worker settings, and database size for comparisons.
Existing `assessment_run_smoke.py` demonstrates participant creation, launch, preflight acknowledgement, and deliverable selection.

Store the token manifest under ignored `output/` with mode 600. From the repository root:

```sh
chmod 600 output/workspace-load/participants.json
mise exec -- uv run python apps/api/scripts/workspace_load.py \
  --mode score-burst --participants 100 \
  --base-url https://YOUR-SYNTHETIC-STAGING-API \
  --manifest output/workspace-load/participants.json \
  --output output/workspace-load/report.json
```

The score burst uses 100 participants, five active minutes and five-second activity and polling intervals.
Batch mode accepts only loopback origins.
Run a fresh one-participant manifest with `--participants 1` for the initial end-to-end check.
Repository policy requires a supervised end-to-end pass and owner sign-off before scaling simulation fleets.
This setup does not provision participants, deploy telemetry, or execute a live-provider fleet automatically.

The aggregate report contains UTC start/end times, request latency, submission spread, scoring completion latency, and bounded failure counts.
It excludes tokens, session IDs, artifact content, and response bodies.
Use a dedicated environment without other scoring traffic; tenant identifiers are excluded from telemetry.
Within the report's time window, compare `job.queue`, `db.query`, and `provider.call` in worker traces.
The HTTP report alone cannot separate those components; the API and workers must export telemetry.

Driver verification:

```sh
AIW_TEST_REQUIRE_DB=1 mise exec -- uv run --extra dev pytest \
  apps/api/tests/test_workspace_load.py -q
```

Loopback tests check concurrent authentication, the submission barrier, failures, deadlines, and sanitized reports.
The real-API contract test saves a revision, submits an assessment, and verifies its pending scoring job in disposable PostgreSQL.
It does not run a provider or establish 100-participant capacity.

## Telemetry verification

```sh
AIW_TEST_REQUIRE_DB=1 mise exec -- uv run --extra dev pytest \
  apps/api/tests/test_telemetry.py \
  apps/api/tests/test_telemetry_database_diagnostics.py \
  apps/api/tests/test_database_engine_policy.py \
  apps/api/tests/test_phase_2a_1_worker_principal.py -q
```

These tests use disposable PostgreSQL databases and a local OTLP collector.
They verify exported data, parent-child traces, threaded scoring labels, database failures,
disabled export, and queue timing for pending, retrying, and reclaimed jobs.
