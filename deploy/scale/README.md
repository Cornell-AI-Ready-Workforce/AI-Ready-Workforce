# Local load test (#406)

`make load-test-local` uses the seed and isolated Compose stack of the [pre-batch database gate](../aws/README.md#pre-batch-database-gate-406).

The load runs study-entry, workspace turns with tool calls, conditional polls, saves, scoring workers, feedback chat, and Task 2 launch.
The driver runs in the API image on Docker's host network. On Colima it reaches the published API ports on the VM's loopback.
Docker mounts the output directory at the same absolute path in the driver.
The output directory must be inside a directory that Docker shares with the VM. Colima shares the home directory by default.
The driver uses the invoking user's UID and GID to read the manifest and write the reports.
`load.json` records client latencies, correlated server latencies, route budgets, 304 shares, model overhead, transport classes, and 409 counts.
Ordinary-route budgets use server `request_completed.latency_ms` values matched by request ID; missing measurements fail admission.
Standalone batch runs exit nonzero until `passed` is true.
`scale_gate.py` passes `--allow-pending` while server-log collection remains pending, then requires a passing final report.
Expected feedback-pending responses are separate from failures; #410 conversation conflicts remain failures.
A `steps_v1` debrief with failed cards stops the participant as `feedback_failed`.
A debrief of unknown shape stops the participant as `debrief_shape_unknown`.
A non-pending 4xx debrief read stops the participant as `feedback_withheld`, `scoring_protocol_retired`, or `debrief_read_failed`.
A 5xx or transport error on a debrief read counts as a request error, and the driver polls again until the score deadline.
Request errors, including other 409s and transport errors, lifecycle failures, incomplete workspaces, and launch spread above 60 seconds fail the load gate.
The p95 budget is 500 ms for workspace polls, saves, and feedback reads.
The p95 budget is 5 seconds for ready, entry, launch, preflight, and Task 2.
Assistant p95 overhead above 5 seconds fails. Each turn requires exactly two model calls.
Model delays use a capped lognormal distribution: median 26 seconds, p95 109 seconds, and cap 175 seconds per call.
Two calls run per assistant turn. `--seed` defaults to 406; each turn's seed, synthetic delay, and independently selected API origin appear in `load.json`.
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
Each worker container has eight slots.
A final attempt that succeeds without a model call, for example one that resumes a stored score report, fails the gate as `score_job_no_model_calls`.
Another failed or partial score job, including a failed final attempt without a model call, fails the gate as `missing_worker_measurements`.
An arrival without a score job also fails the gate as `missing_worker_measurements`.
`score_replay.jobs[*].incomplete_code` names the code of each incomplete job, and `score_replay.incomplete_codes` lists the codes of the incomplete jobs.
A missing arrival has no job row, so its code appears only in the report's `failures`.
`container-stats.json` samples every API, worker, and database container; `launch.json` measures isolated launch CPU and rows.
Workload rates and limits live in `workspace_load.py`, `scale_workload.py`, and `deploy/scale/compose.yml`; post-submit rules live in `scale_post_submit.py`.
Local smoke calls and Docker limits do not reproduce provider failures, ALB behavior, or RDS storage and burst credits.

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
