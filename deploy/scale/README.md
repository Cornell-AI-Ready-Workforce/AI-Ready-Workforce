# Local load test (#406)

`make load-test-local` uses the seed and isolated Compose stack of the [pre-batch database gate](../aws/README.md#pre-batch-database-gate-406).

The load runs study-entry, workspace turns with tool calls, conditional polls, saves, scoring workers, feedback chat, and Task 2 launch.
The driver runs in the API image on Docker's host network. On Colima it reaches the published web app and API ports on the VM's loopback.
Colima supports this setup. Docker Desktop for Mac requires the host networking setting to be enabled.
After PostgreSQL becomes healthy, the load gate runs `pg_isready` from a container on the host network.
If the probe cannot reach the published database port, the gate stops before seeding or building
the API and web app images.
Docker mounts the output directory at the same absolute path in the driver.
Use a new or empty `--output` directory for each load or plan run. The gate holds an exclusive directory lock from the emptiness check through cleanup.
For a second run of the example, change `--output output/scale-25` to `--output output/scale-25-rerun`.
The output directory must be inside a directory that Docker shares with the VM. Colima shares the home directory by default.
The driver uses the invoking user's UID and GID to read the manifest and write the reports.

For 25 people and 2,000 historical sessions, run this command from the repository root.

```sh
AIW_SCALE_DB_PORT=56433 make load-test-local SCALE_ARGS='--family-manifest examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml --sessions 2000 --participants 25 --api-containers 1 --worker-containers 2 --app-containers 1 --seed 406 --output output/scale-25'
```

The gate requires a local Docker Unix socket and pins it for the run. Batch API and web origins must use loopback.
The stack has its own PostgreSQL database (`aiw_scale_gate`), network, and data volume under the Compose project `aiw-scale-<random-id>`.
The gate rejects `PGHOSTADDR`, `PGSERVICE` and `PGSERVICEFILE` before seeding or running plans.
The gate refuses existing project resources and checks ownership labels before teardown.
Before starting the driver, it requires one running PostgreSQL container and the requested counts of running worker, API and web app containers.
The gate keeps the driver ID outside the shared output directory. It removes a remaining driver by ID only if its name and ownership label match this run.
Only the load gate builds and removes the API and web images.
The load seed uses `ai_feedback_chat` for `scale-0` and scores both tasks before copying each pair.
The one pair in `scale-1` uses `ai_feedback` and has a scored Task 1 and an active Task 2 with a paused clock.
The sweep checks the paused session without submitting it.
Only the plan seed creates failed jobs and future retries to exercise the checkpoint indexes.
A future retry keeps a tenant in the worker poll loop even when no work is due.
The command binds PostgreSQL to `127.0.0.1:56433`. Omit `AIW_SCALE_DB_PORT` to select a free port.
The gate rejects ports 5432, 5433, and 55433. Docker assigns a separate loopback port to each API (8000 inside Docker) and web app (3000 inside Docker). Workers publish no ports.
PostgreSQL has 2 CPUs, 8 GiB and 901 connections. Each API has 1 CPU and 2 GiB. Each worker has 0.5 CPU and 2 GiB.
`--app-containers` sets the number of replicas of the production web app build (default 1). Each replica has 0.5 CPU and 1 GiB.
The default is three worker containers. A load run with 200 or more people requires at least three.
The example has 15 GiB in service limits. Allow extra memory for Docker, builds and the driver.
Budget about 30 to 40 minutes after startup for this example. Image builds and database seeding take additional time.

The driver assigns participants to web replicas in round-robin order. It binds the access token from the launch response to a synthetic session with cookies and a CSRF token.
Workspace reads, saves, messages, assistant turns, post-submit polls and feedback chat go through the web app's candidate proxy.
The proxy calls the API at `http://api:8000`. The driver calls the API directly for readiness, study entry, launch, preflight, submission, self-assessment writes, reflection, reaction and the Task 2 pause.
After each Task 2 launch the driver pauses its clock with that session's token.
The run fails if the pause fails. This keeps the 30-minute limit from submitting early arrivals while later jobs finish.
The local entry limit is 600 requests per minute per address per API process. Replicas do not share a rate counter.
The batch launches over 60 seconds. The seed assigns evenly spaced work periods from `--active-seconds` (default 300) to 1,200 seconds above that minimum.
Each participant finishes the current turn before submitting. `working_seconds` lists planned durations and `submission_spread_seconds` measures the time between the first and last submission attempts.

The example writes `output/scale-25/load.json`. A pass requires `passed: true`, no failures, 25 completions and server latency checks.
`app_requests_by_route` counts requests through the web app. `app_cpu_percent` gives the count, p95 and maximum across replica samples as a percentage of each replica's CPU limit.
`db_pool_wait_ms.api` and `db_pool_wait_ms.worker` each give the count, p50, p95, p99 and maximum
for `db.pool.acquire` timings. They include connection setup and checks during checkout.
The gate counts checkouts recorded between `driver_started_at` and `driver_finished_at` (Unix seconds).
Startup samples do not count.
Incomplete Compose logs, sampling errors, missing samples for any container or missing pool timings for either service fail the gate.
Neither metric has a pass threshold.
`api_requests_by_container` counts all `request_completed` events in the Compose log for each API replica,
including readiness checks. Replicas with no completed requests appear with a count of zero.
`load.json` records client latencies, correlated server latencies, route budgets, 304 shares, model overhead, transport classes, and 409 counts.
For ordinary routes through the web app, `passed: true` requires both the client p95 in `routes`
and the API p95 in `server_routes` to meet the same budget.
The client time includes the web app and transport. The server time uses API
`request_completed.latency_ms` values matched by request ID. Missing server measurements fail the gate.
Budget failures name the route and the client or server. Direct API routes with a budget use server time.
Assistant turns use client time and the model delay and overhead checks below.
Standalone batch runs exit nonzero until `passed` is true.
`scale_gate.py` passes `--allow-pending` while server-log collection remains pending, then requires a passing final report.
Expected feedback-pending responses are separate from failures; #410 conversation conflicts remain failures.
The driver reads `feedback_condition` from the debrief. Only `ai_feedback_chat` runs chat.
Both `ai_feedback` and `ai_feedback_chat` continue with reflection, reaction and Task 2.
A `steps_v1` debrief with failed cards stops the participant as `feedback_failed`.
A debrief of unknown shape stops the participant as `debrief_shape_unknown`.
A non-pending 4xx debrief read stops the participant as `feedback_withheld`, `scoring_protocol_retired`, or `debrief_read_failed`.
A 5xx or transport error on a debrief read counts as a request error, and the driver polls again until the score deadline.
Request errors, including other 409s and transport errors, lifecycle failures, incomplete workspaces, and launch spread above 60 seconds fail the load gate.
The p95 budget is 500 ms for workspace polls, artifact reads and saves, deliverable selection,
messages, feedback reads and feedback chat posts.
The p95 budget is 5 seconds for ready, entry, launch, preflight, and Task 2.
Assistant p95 overhead above 5 seconds fails. Each participant needs at least one measured completion.
Each measured turn requires exactly two model calls.
For HTTP 202 the driver measures from POST start until the matching conversation reply or change set appears.
The gate sums provider delays from API logs by turn seed. Missing measurements fail the gate.
Model delays use a capped lognormal distribution: median 26 seconds, p95 109 seconds, and cap 175 seconds per call.
Two calls run per assistant turn. `--seed` defaults to 406. Each turn's seed, synthetic delay and web app origin appear in `load.json`. Standalone API-only runs record the independently selected API origin.
The turn deadline stops retries; it does not interrupt the synthetic provider's sleeping calls.
`turn_deadline_synthetic_delay` requires HTTP 201, `kind=assistant_message`, no error code, and two measured calls whose total delay exceeds the reported deadline.
HTTP 503 with `assistant_turn_provider_unavailable` remains a failure, even after the deadline.
After an assistant-turn ReadTimeout, 502, or 504, the driver keeps polling the conversation without another POST.
Polling continues past the active window until the same request settles.
Recovery expires at POST start plus the planned delay and 275 seconds.
A matching assistant reply or change set counts as `completed_after_transport_timeout` when planned delays plus the 5-second overhead budget reach the read timeout.
HTTP 502 and 504 responses also require measured transport time of at least the read timeout.
Planned delays plus overhead below the read timeout, early HTTP 502 or 504 responses, assistant failures, stopped turns, and unsettled turns fail admission.
`load.json` and `load.md` report recovered completions separately. They do not count as request errors or enter latency budgets.
All other transport errors, 409s, and other 5xx responses remain failures.
The driver uses an HTTP pool for each participant authorization and one shared pool for requests without authorization.
The pools use a 300-second keepalive expiry, matching the production ALB.

Workers occupy real slots during synthetic scoring and feedback delays.
Each steps judge and card send of the smoke transport waits a seeded delay at the model boundary, then returns the unchanged smoke reply.
The replay does not run `StepsTransport` and writes no `llm_calls` rows, so it cannot measure changes there.
A draw depends only on `--seed`, the synthetic target, the dimension, the call kind, and the stage.
Thread order, nonce, and attempt number do not change a draw.
`--judge-delay-{median,p95,cap}-seconds` and `--card-delay-{median,p95,cap}-seconds` set the judge and card distributions.
`--worker-delay-{median,p95,cap}-seconds` sets the delay of each actual feedback provider call.
Each distribution is a capped lognormal with a 26-second median, 109-second p95, and 175-second cap by default; these are assumptions, not measured scoring percentiles.
The stack passes its checkout revision as `AIW_GIT_SHA`, because steps scoring pins the engine commit.
`load.json` records eligible score-job queue wait, configured worker slots, occupancy changes, and peak occupancy.
`score_replay` in `load.json` and `load.md` gives p50 and p95 of queue wait, judge wave, card wave, model phase, last model call to score stored, job creation to feedback served, and total.
`total` runs from job creation to the end of the final attempt, so it includes queue wait and earlier attempts.
It also records the seed, distributions, workload contract, job and attempt counts, and each job's drawn delays; prior attempts stay outside the percentiles.
Each job has two floors from its drawn delays, after its stages are summed per dimension: `max(judge) + max(card)` (cards after all judges) and `max over dimensions of (judge + card)` (each card after its own judge).
Model phase minus the floor that matches the schedule is non-model overhead; under a per-dimension schedule, the gap to the barrier floor can be negative.
Each worker container has nine slots: eight from its concurrency, and one that takes only jobs that call no model.
A final attempt that succeeds without a model call, for example one that resumes a stored score report, fails the gate as `score_job_no_model_calls`.
Another failed or partial score job, including a failed final attempt without a model call, fails the gate as `missing_worker_measurements`.
An arrival without a score job also fails the gate as `missing_worker_measurements`.
Each arrival must have exactly one score job. Extra jobs fail the gate as `unexpected_score_jobs`.
In `load.json`, `score_replay.unexpected_score_jobs` counts extra jobs in the replay, including duplicate targets.
Retries of the same job count once. A failed extra job can also lack measurements.
`score_replay.submissions_without_replay` counts distinct score jobs submitted or claimed without a replay record. These fail the gate as `missing_worker_measurements`.
`score_replay.jobs[*].incomplete_code` names the code of each incomplete job, and `score_replay.incomplete_codes` lists the codes of the incomplete jobs.
A missing arrival has no job row, so its code appears only in the report's `failures`.
`container-stats.json` samples every web app, API, worker and database container. `app-stats.json` holds the web app samples. `launch.json` measures isolated launch CPU and rows.
Workload rates and limits live in `workspace_load.py`, `scale_workload.py`, and `deploy/scale/compose.yml`; post-submit rules live in `scale_post_submit.py`.
Local smoke calls and Docker limits do not reproduce provider failures, ALB behavior, or RDS storage and burst credits.
Web telemetry is off in the rig. No telemetry sidecar shares the web app's CPU.
The driver sends no page loads or browser event batches. Launch and submit go straight to the API.
These differences can lower web app CPU use compared with production.

Each load run records whether `git status --porcelain` is empty as `worker_model_assumptions.dirty`.
Untracked files that git does not ignore also make the run dirty.
Commit every change before a run, because the compare refuses a dirty report.
First run an A/A pair: the base revision twice, with the same manifest, seed, and options.
The A/A compare deltas are the noise band; a before/after delta inside that band is not evidence.
To measure a score-job change, run the base revision, then the changed revision, with the same manifest, seed, and options:

```sh
make load-test-local SCALE_ARGS='--family-manifest /path/to/manifest.yaml --seed 406 --output output/replay-before'
make load-test-local SCALE_ARGS='--family-manifest /path/to/manifest.yaml --seed 406 --output output/replay-after'
uv run python apps/api/scripts/scale_replay_compare.py output/replay-before/load.json output/replay-after/load.json
```

The compare prints after-minus-before p50 and p95 for each phase.
`load.json` records the checkout revision at `worker_model_assumptions.revision`; the compare prints it in `Before revision:` and `After revision:` lines, accepts different revisions, and refuses a report whose revision is missing or blank.
A `Queue-order-dependent phases:` line names `queue_wait`, `time_to_feedback_served`, and `total`.
These phases change with the order in which workers claim jobs, and that order differs between runs.
The other phases are measured inside the final attempt and do not include queue wait or earlier attempts.
A second table has one row, the paired delta of `model_phase`.
Each paired sample is after minus before for one `replay_target`; the row gives the target count, the median, and the nearest-rank p95.
Read the paired row for a structural change; the phase rows subtract the percentiles of two separate runs.
It refuses a different seed, distribution, or workload contract.
The contract, at `score_replay.workload`, holds the scale options and SHA-256 hashes of `workspace_load.py`, `scale_workload.py`, `scale_artifacts.py`, `scale_latency.py`, `scale_post_submit.py`, `deploy/scale/compose.yml`, and the visible manifest directory tree.
The tree hash skips files and directories whose names start with a dot.
It also refuses incomplete evidence and different targets, stages, or drawn delays, so both runs must make the same model calls.
It refuses a report with retries: an attempt count above the job count, or a final attempt number above one.
It refuses a report from a dirty working tree and a report without a boolean `worker_model_assumptions.dirty`.
