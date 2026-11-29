# Model calls and telemetry

Status: canonical | Last verified: 2026-11-29 (L730: Gemini 4 Neon list-price estimates; Hydrogen prices both steps phases; L731: 270 s generation call limit and 1,800 s command-line wait; earlier 2026-11-23: L714: host-network load driver and per-participant pools; L708: assistant Stop signal through Valkey; score replay on general worker slots; pending-age scan apart from claim discovery; earlier 2026-11-20: L704, L705: Gemini 4 Hydrogen list-price estimates; earlier 2026-11-15: load-test score replay: model-boundary steps call delays, phase report, structural floors, compare; call metrics: first_chunk_ms, first_output_ms, cached_tokens, reasoning_tokens and stage on llm_call_records, scorer provider.call span; item 34: Assistant prompt_pack_version pinned to prompt hash; L607: bounded assistant-turn POST wait and load settlement; owned async streams; resilient Stop polling and cleanup; parse-failure cause fields; direct chat keepalive; proxy and Responses bridge limits; L606: candidate chat output budget)

## Model calls

When `model_provider` is `litellm`, the API imports LiteLLM on the main thread
during module startup, before Uvicorn serves requests. This prevents concurrent
request and access-log imports from observing a partially initialized SDK.
Other providers skip this import. Workers import LiteLLM before polling for jobs.
API and worker ECS tasks set `LITELLM_LOCAL_MODEL_COST_MAP=True` to use the
bundled pricing catalog.

API and worker startup use [litellm_keepalive.py](../apps/api/app/providers/litellm_keepalive.py) for LiteLLM's shared synchronous chat client.
Workspace Assistant streamed attempts each own an async OpenAI client.
Both paths use [tcp_keepalive.py](../apps/api/app/providers/tcp_keepalive.py) to enable TCP keepalive on the direct chat pool.
Supported platforms probe after 60 s of silence, every 30 s thereafter, with three unanswered probes allowed.
Proxy mounts retain their SDK defaults; these keepalive options apply only to direct connections.
A model that LiteLLM bridges to `/v1/responses` (today `gpt-5.3-codex`) uses LiteLLM's own HTTP handler and gets no keepalive.
No default production route uses an HTTP proxy or the Responses bridge.

Argon list-price estimates retain L280's fixed standard rates, regardless of date or context size. Gemini 4 Hydrogen estimates use Google's standard rates (L704), which price both steps phases since L730. Gemini 4 Neon estimates use Google's fixed standard rates (L730).
The repository override takes precedence over the bundled catalog's temporary promotional rates.
[Google's pricing table](https://ai.google.dev/gemini-api/docs/pricing) distinguishes those rates.

The configured [provider layer](../apps/api/app/providers) resolves model identity
and scoped credentials. Calls carry an
[LLMCallContext](../apps/api/app/providers/llm_call_context.py) for tenant, session,
job, score run, purpose, and cost attribution. Unsupported models, missing
configuration, malformed responses, and unavailable dependencies return explicit
errors. There is no silent provider or fixture fallback.

Assistant calls record `prompt_pack_version` from
[assistant_policy.yaml](../apps/api/app/policies/assistant_policy.yaml) in
`llm_call_records`. One label names one Assistant prompt text: from `0.3.7`,
[test_assistant_prompt_version.py](../apps/api/tests/test_assistant_prompt_version.py)
pins each label to a hash of the prompt text rendered over a fixed fixture. A
prompt change needs a new label and hash pair. Labels up to `0.3.6` are not
pinned; `0.3.6` covers several prompt texts after 2026-10-10. The hash covers
the legacy and generic_v3 reply prompts, the survey suggestion protocol, the
workspace action contract and chat budgets, the HTML contracts, request and
linked-answer framing, the simulation context, the workspace context (with its
empty, truncated-excerpt and omitted-source lines), the manifest (with its empty
label), the workspace-turn manifest JSON keys and deliverable slots, the
open-file line, the conversation history labels and truncation note, the tool
definitions, the tool-call message wire, and the continuation instruction. It
leaves out tool result and error text, the survey codebook reply, the generic_v3
experiment blocks, the memory context layer labels, the A/B parity renderer
`render_current_assessment_assistant_prompt`, the fallback literals `untitled`
and `unknown` for a file without a title, type or status, and the
missing-revision `none`.

The provider adapter owns all transport retries. The retry count is `provider_num_retries` unless `max_retries` supplies an explicit count. Each call makes at most one HTTP attempt plus that retry count. It retries timeouts, connection errors, and HTTP 408, 409, 429, and 5xx only. LiteLLM and OpenAI SDK retries are off; `x-litellm-num-retries: 0` disables gateway retries.

`QuickRetryPolicy` (L241) runs inside the same provider retry loop for feedback chat, workspace assistant calls, and the scorer's `deliverables_judge` and `deliverables_ledger` calls (L289, with their 480-second request timeout):

- It retries once for HTTP 429, HTTP 5xx (including an HTTP 504 that LiteLLM raises as a timeout), connection errors, connection resets, or remote protocol errors. The failed attempt must take less than 60 seconds.
- The default wait is uniform random jitter from 1.0 to 2.0 seconds. With a valid `Retry-After` delay of at most two seconds, jitter ranges from that delay to two seconds. An IMF-fixdate in the past sets the delay floor to zero. Delay-seconds values contain decimal digits only. Missing, invalid, or longer delays keep the default jitter.
- Client timeouts, other HTTP 4xx responses, schema failures, validation failures, and content-policy refusals do not retry. A streamed attempt retries only before its first chunk, under either retry path.
- The policy stays outside the request payload, so prompt bytes and request fingerprints do not change.

Gateway headers and logs (L239):

- Each attempt sends `x-litellm-timeout` with its request timeout in seconds, so gateway and client timeouts match. Existing transport headers are merged.
- Each attempt sends a distinct `x-litellm-call-id` as `<uuid>.<attempt>`. One `x-litellm-trace-id` groups retries and both hedge branches of a logical call. Each branch uses its own call UUID, so concurrent attempts cannot share call IDs.
- Transport headers do not change request fingerprints or normalized request parameters.
- Retry logs include the failed attempt's `elapsed_ms` (for every call), backoff, error class, attempt number, purpose, hedge role, call ID, and trace ID. Completion and failure logs include attempt counts.
- Retry and failure logs include `status_code`, known `provider_error_code`, and sanitized `error_detail` capped at 512 characters. Their `error_code` uses the HTTP status when available, otherwise a known provider code.
- Parse-failure logs also include `finish_reason`, `prompt_tokens`, `completion_tokens`, and `reasoning_tokens` when available.
- Gateway fields include `gateway_call_id`, `gateway_version`, `gateway_model_api_base`, `gateway_attempted_retries`, and `gateway_attempted_fallbacks` when available. Call IDs and versions are limited to 64 characters and model API bases to 128, in retry, failure, and completion logs. Values are stripped first; longer, empty, or NUL-containing values are dropped.
- `gateway_rate_limit_type` (from the `rate_limit_type` response header) permits only `requests`, `tokens`, and `max_parallel_requests`. `provider_error_type` (from the proxy body `type`) permits only `throttling_error`, `rate_limit_error`, `authentication_error`, `permission_error`, `invalid_request_error`, `internal_server_error`, `budget_exceeded`, `expired_key`, `auth_error`, `key_model_access_denied`, `team_model_access_denied`, `bad_request_error`, `not_found_error`, `api_error`, and `overloaded_error`.
- `retry_after` contains valid header text of at most 128 characters, or `invalid`; absent headers are omitted. Completion logs include gateway version, attempted retries, and model API base.
- These fields are logs only; stored call and trace schemas do not change.

Workspace Assistant turn calls also record the turn, request message, and step.
Tool invocation links are added after durable invocation creation and repaired
when a turn resumes. Text continuations share their originating step. The
feedback assistant and other callers leave these fields null. Production applies
migration `20261012_0001_llm_linkage` (follows `20261012_0002_llm_hedge`) through the guarded
`deploy/aws/one-shots/llm-linkage.sql`, which also holds a commented reverse.

Candidate chat defaults to 65,536 output tokens (L606), capped at the called model's output limit in LiteLLM's bundled map.
A missing model entry or output limit keeps the configured budget.

Workspace Assistant turn calls stream (L530) with `include_usage`. Each attempt passes reasoning deltas to a progress sink, then
[litellm_stream.py](../apps/api/app/providers/litellm_stream.py) rebuilds one response for the parser, cost, call record and logs.
The stored body keeps `reasoning_content`, `thinking_blocks` (one block, rebuilt), `tool_calls`, `content` and `reasoning_tokens`;
it drops `images`, tool-call `index`, choice `provider_specific_fields`, `vertex_ai_*`, `moderation` and `service_tier`.
`stream` and `stream_options` are transport keys. At the attempt's timeout the caller cancels the async task and raises
`litellm.Timeout`; retries end 35 seconds before the stale window. Streamed requests send `Connection: close`, so no
streamed connection returns to the pool. Each pump owns its client and event loop; cancellation closes its stream and client.
After the Stop event commits, the Stop endpoint writes `turn-stop:{len(tenant)}:{tenant}:{session}:{turn}` to Valkey
(in-process in dev and test). Its TTL is the longer of the 15-minute orphan window and the stale-turn window, plus 1 second. A repeated Stop writes the key again.
The stream reads this key every 0.5 seconds and checks the stored Stop state in PostgreSQL every 5 seconds. A call without
session, turn and request message IDs has no key and checks PostgreSQL every 0.5 seconds. The Valkey client has a 0.1-second
socket and connect timeout and no retry. A failed read logs `workspace_turn_stop_signal_read_failed` and checks PostgreSQL for
that tick. A failed write logs `workspace_turn_stop_signal_write_failed`; the next 5-second check finds the Stop.
A present key ends the stream and closes the socket, then the PostgreSQL check decides the outcome. A key with no stored
marker raises `workspace_turn_stop_signal_without_marker`. PostgreSQL stays the authority.
Database and pool failures in a periodic check log only the error class, and the next check runs 0.5 seconds later.
Database failures in the check after a present key propagate. Durable cancellation and other state failures still propagate.
The post-call stored-state guard remains authoritative before writes.
Cleanup failures log `provider_litellm_stream_cleanup_failed` without replacing the original result or exception.
A running system DNS lookup can outlive Stop, with no stream, client, turn slot, or pump; its result cannot start a connection.
A late caller still reads a finished stream. A stream with no upstream finish reason fails. Headers come from the
first chunk; `gateway_duration_ms` and `gateway_overhead_ms` are null. The catalog prices the usage (`litellm_calculated`);
with no usage chunk, `llm_stream_usage_missing` logs at ERROR and tokens are null.
Any response without usage is `unpriced`, with the served model as `priced_model_id`.

The sink keeps the latest thought-summary heading
([thought_heading.py](../apps/api/app/services/candidate_workspace_turn/thought_heading.py)) and writes
`{step_index, started_at, heading}` to `turn-progress:{tenant}:{session}:{turn}` on Valkey (in-process in dev and test) at call start
and on each heading change: TTL 600 seconds, socket timeout 0.5 seconds. A failed write logs `turn_progress_write_failed` and the turn
continues. The call record stores the last heading in `thought_heading`. Logs never carry heading or reasoning text.

Call records store five nullable observation columns, added by migration `20261113_0001_call_metrics` (follows
`20261115_0001_score_promotions`). Four are integers; `stage` is a label. Production applies it through the guarded `deploy/aws/one-shots/llm-call-metrics.sql`,
which also holds a commented reverse. Provider-layer calls and steps scorer calls fill them:

- `first_chunk_ms` is the rounded monotonic time in milliseconds from the start of the recorded attempt to its first stream chunk. For the Assistant, a chunk of any kind that LiteLLM yields counts, including a role-only chunk. LiteLLM drops an upstream usage-only chunk before the pump sees it. For the scorer, the first chunk is the first SSE `data:` line; SSE comment lines (heartbeats) do not count.
- `first_output_ms` uses the same start and ends at the first nonempty reply-text delta or tool-call argument delta. Reasoning deltas, role-only deltas and tool-name-only deltas do not count. On a reasoning model the interval includes the reasoning phase, so `first_output_ms` is not time to first token. A stream with no qualifying delta leaves it NULL. Scorer streams carry no tool calls; there the end is the first nonempty `content` delta.
- `cached_tokens` is the provider-reported `usage.prompt_tokens_details.cached_tokens`.
- `reasoning_tokens` is the provider-reported `usage.completion_tokens_details.reasoning_tokens`. When the nested value is missing, it falls back to top-level `usage.reasoning_tokens`.
- An Assistant attempt starts after the retry loop's ownership, deadline and hedge checks, before client and connection setup. A scorer send starts before connection setup. Both timings therefore include connection setup and the wait for response headers.
- The Assistant pump records each chunk on receipt, before the queue and the progress sink. A slow heading write cannot delay either timing. Scorer timings are taken when the parser reads the line.
- Timing state resets for each retry attempt. An earlier failed attempt never enters the stored timings. Each scorer HTTP attempt that names its model, including a stall resend, writes its own row with its own timings. A header stall names no model and writes no row.
- For provider-layer calls, `latency_ms` covers every attempt and retry wait, while the two timings cover only the recorded attempt. After a retry, the two timings and `latency_ms` do not share a start.
- Streamed Assistant calls read both token fields after iteration ends, from the last retained item of LiteLLM's `stream.chunks` that carries usage. LiteLLM strips upstream usage from the chunks it yields and yields its own synthesized usage at the end. The retained items keep the upstream usage values in LiteLLM's `Usage` shape. LiteLLM's rebuilt response can fill a missing `reasoning_tokens` with a synthesized zero or a local count of the reasoning text. The rebuilt response still supplies `prompt_tokens`, `completion_tokens`, `total_tokens`, cost and the stored body. The stored body's `reasoning_tokens` can therefore differ from the column. Non-streamed provider calls read the response usage. Scorer calls read the usage of the reply envelope.
- A value the provider does not report stays NULL. A reported zero stays zero, with one exception. On Assistant calls, LiteLLM's `Usage` drops a top-level `reasoning_tokens` of 0 when no nested value is reported, so that shape stores NULL on the streamed and the non-streamed path. The scorer reads the raw usage and stores 0 for the same shape. Non-streamed calls, including a scorer reply that is not an event stream, leave both timings NULL. Existing rows are not backfilled and keep NULL.
- Pricing and stored response bodies do not change. Scorer pricing still reads only the nested `completion_tokens_details.reasoning_tokens`, and scorer rows keep an empty `raw_response_body`.
- The `llm_call_completed` log carries `first_chunk_ms`, `first_output_ms`, `cached_tokens` and, as `reported_reasoning_tokens`, the column's reasoning value. It omits each one that is NULL. Its existing `reasoning_tokens` key keeps its source: the nested usage of the response, which is the rebuilt response for a streamed call.
- The scorer `steps_judge_call` log uses the same split: `reasoning_tokens` keeps the nested value and `reported_reasoning_tokens` holds the column's value. It also carries `first_chunk_ms` and `cached_tokens`. It does not carry `first_output_ms`; its existing `first_content_ms` key, from the same parser time, is unchanged.
- The five columns carry `info={"export": False}`. The raw research export, its record schemas and `candidate-data.zip` leave them out.

Scorer rows store the engine stage in the nullable `VARCHAR(32)` column `stage`: `initial`, `repair` or `fresh` for judge
calls, and `initial` or `rewrite` for card calls. Transport and rate-limit retries inside a stage keep that stage's name.
`stage` is NULL for non-scorer calls and when no engine row matches the call's nonce. Scorer `request_params` keep the
keys they had before: `route`, `reasoning_effort`, `timeout_seconds`, `http_status` and `reasoning_tokens`.
Scorer `request_params.reasoning_tokens` keeps the nested
`completion_tokens_details.reasoning_tokens` value that pricing reads. It is `null` when only top-level
`usage.reasoning_tokens` is reported, while the `reasoning_tokens` column holds that top-level value.

Generation retries have one owner: the durable job. Its provider HTTP call has
no nested retry loop; the generation path has its own bounded timeout and
attempt/backoff policy. Each serial codesign call has a 270 s limit by default
(`generation_request_timeout_seconds`), so two serial calls stay under the 600 s slot freshness window (L731).
The generation command-line tools wait up to 1,800 s for a generate job, which covers three job attempts and their retry delays.
Model synthesis failures can retry; deterministic
blueprint, context, and authored-content failures are permanent. Provider
readiness exercises a bounded real request, not merely a catalog lookup.

## Operational telemetry

Exception logging:

- A process-wide record factory, installed by `app.main` and the worker entry, sanitizes exception chains and nested exception-group members before handlers run. Each exception keeps file, line, and function frames plus allowlisted diagnostics; source lines, raw messages, and notes are excluded. Uvicorn exception records use this path. Exception-group members use hierarchical paths such as `1.1`. The factory writes sanitized `exc_text` and clears `exc_info`.
- `app.main` does not replace process or thread exception hooks. The worker replaces an uncaught-exception hook only when it is still the interpreter default.
- The `_run_child` and `_release_claims` blocks log failures and exit with status 1, so multiprocessing prints no raw traceback.
- Request events stay JSON. Scripts that import `app.main` keep uncaught error messages. Static parser and startup configuration errors keep actionable text.

Database limits on API requests:

- GET requests to progress, conversation, artifact-list, assessment-debrief, self-assessment, and scoring-job paths, including staff requests, use a five-second statement timeout. The timeout resets at transaction end; other requests keep the 30-second default.
- A 5xx or a transport failure on the debrief, reflection, scoring-job, or self-assessment read, or on the loader's session lookup after a scoring-job 404, returns a retryable error. On `/feedback` it carries the generic not-ready text. The feedback and reflection views keep their last good snapshot and keep polling under their cap.
- Pool exhaustion, statement cancellation, and lock timeouts return 503 with `Retry-After: 1`. Only GET and HEAD responses carry `retryable: true`. Stable codes are `database_pool_timeout`, `database_statement_timeout`, and `database_lock_timeout`. Each failure emits one structured event without SQL or parameters; statement cancellations use `database_query_canceled`, other events use their error code.
- Readiness uses its own two-thread limiter and one-connection pool with pre-ping, a 0.5-second pool timeout, and two-second connection and statement timeouts. Its PostgreSQL connections enable TCP keepalives and a three-second timeout for unacknowledged transmissions. Unauthenticated probes bypass the request threadpool and still check database and signing-key availability.

Staging alarms use the existing SNS topic:

- Per-target 5xx counts alarm at 20 per minute. Target response p95 alarms above five seconds for three consecutive minutes, each with at least 100 requests in that target group. API statement/lock timeouts and pool exhaustion alarm at five per minute.
- `alb-idle-timeout-504` uses `HTTPCode_ELB_504_Count` summed over 300 seconds, with a threshold above zero and missing data treated as non-breaching. It covers requests that reach the 300-second ALB idle timeout. After its start claim commits, an unfinished assistant turn returns 202 when the 60-second POST wait expires (L607).
- Event alarms send only ALARM notifications. Condition alarms keep OK notifications for health, task shortfall, resource use, latency, ALB 5xx rate, and pending age.
- The worker publishes `AIW/JobQueue/OldestPendingAge` in seconds every 60 seconds across every dispatch tenant. This scan is separate from the claim discovery and has no 32-tenant cap. It measures time since `coalesce(next_attempt_at, created_at)` for supported pending or retrying jobs, excluding execution time and scheduled retry backoff. Future eligibility times and empty queues report zero. The undimensioned pending-age alarm uses the maximum across tenants and workers, triggers above 180 seconds, and treats missing data as breaching. Collection failures publish no datapoint. `assessment_autorevoke` keeps its telemetry job type.
- Terraform validation does not establish alarm delivery or a quiet production baseline.

FastAPI's native OpenTelemetry integration supplies request duration metrics and
request spans. `AIW_TELEMETRY_ENABLED` defaults to false; ambient `OTEL_*` variables
do not activate application export. API and worker processes own their SDK
providers and close them on shutdown. Export uses HTTP/protobuf to
`AIW_TELEMETRY_OTLP_ENDPOINT` (default `http://127.0.0.1:4318`), with bounded queues,
2-second exporter timeouts, and a parent-based 10% root sampling rate configured
by `AIW_TELEMETRY_SAMPLE_RATIO`. Metrics are not sampled. Health probes are excluded.

The export boundary permits route templates, HTTP method/status, bounded job
type, operation, and outcome. Resources contain service name, release version,
and environment. Bodies, raw URLs, query strings, headers, tokens, candidate and
tenant identifiers, span events, links, trace state, and exception prose are
excluded before serialization. Log export and metric exemplars are disabled.
This operational stream is separate from candidate visibility and interaction
events used for assessment evidence.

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
- Each steps scorer gateway send, including a stall resend, records one `provider.call` span and duration with `operation`, `job.type` and `outcome`. It sets `job.type` to `score` instead of inheriting it. The span covers connection, request, response headers and the full stream read.
- A scorer transport failure, timeout, stall, stream protocol error or non-2xx reply records `outcome=error`. The engine still receives the same reply or failure. A refusal before a send (lost ownership, exceeded job runtime, or an earlier 401 or 403) records no span.
- Scorer sends add samples to the worker's `provider.call` series from the release that adds this span. The staging panel "API and worker operation means" ([performance-dashboard.tf](../deploy/aws/terraform/staging/performance-dashboard.tf)) plots that series without `job.type`, so its mean shifts at that release without a latency change. A before/after comparison of `provider.call` must split by `job.type` or must not span that release.
- Database spans require a valid, recording parent. Queries without that parent still record duration and outcome metrics.
- Queue wait starts at creation, scheduled retry eligibility, or expired lease eligibility, and is recorded only after a successful claim. Retry backoff is excluded.
- Database timing excludes pool checkout, result fetching, and transaction commit.
- Separate pool, transaction, commit, and request query-count metrics follow the [performance monitoring contract](performance-monitoring.md).
- Parallel provider durations overlap and must not be summed into wall-clock latency.
- The [scoring latency runbook](../deploy/aws/otel/README.md) defines comparison and validation steps.

Pre-batch database and load gates run before large participant batches. The
[pre-batch runbook](../deploy/aws/README.md#pre-batch-database-gate-406) defines the
commands, evidence, and thresholds, and the [load test runbook](../deploy/scale/README.md)
defines the load budgets;
`apps/api/scripts/scale_gate.py` and `scale_plans.py` implement them:

- `make db-scale-gate` captures runtime-role SQL from the production family's study-entry, two-task, scoring, feedback, and staff paths. It replays every captured `app.*` setting, explains reads in custom and forced-generic modes, and executes writes once. All EXPLAIN executions use rolled-back transactions. Each operation starts with a cold routing cache and a fixed cache clock; routing SQL stays counted.
- Every session count except 2,000 requires a baseline. Admission comparison requires 2,000 and 20,000 sessions, with equal statement counts.
- Participant peak node work at 20k must not exceed twice the 2k value in the same plan mode. Node work is `max(Actual Rows, Rows Removed by Filter, Rows Removed by Index Recheck) × Actual Loops`. Bitmap Index Scan nodes and allowlisted bounded relations are excluded from this comparison; shared-block gates still cover index traversal. Repaired participant reads also check result equality and cross-tenant denial under forced RLS.
- Write admission measures transaction-local `seq_scan`, `seq_tup_read`, and `idx_tup_fetch` deltas around each EXPLAIN in its rolled-back transaction. AFTER-trigger work is measured only when replay changes rows. Outside `BOUNDED_SCANS`, sequential scans fail, and each counter's 20k delta must not exceed twice its 2k delta.
- The plan gate compares top-node shared hit plus read blocks by route, SQL hash, source, and plan mode. It fails above twice the 2k baseline, with an 8-block floor, or above 1,000 blocks per statement. Participant routes require matching SQL hashes. For a changed staff SQL hash, the baseline is the largest same-source 2k statement in the same plan mode; a new source fails.
- ModifyTable input buffers follow the 2x rule with an 8-block floor. Exclusive buffers may grow to `max(2 × baseline, baseline + 64 blocks)`. Input-subtree buffers are capped at the root total, so overlapping InitPlan or CTE children use the total rule. The 1,000-block ceiling still applies.
- The staff run, session, and cohort routes keep explicit row-work and scan exceptions; their statement-count ceilings and cross-size invariance stay mandatory. The staff buffer exemption permits at most 11 shared hit and read blocks per seeded session in the staff token's tenant.
- SQL, EXPLAIN execution, and trigger times are diagnostic on shared hosts; they do not establish production capacity.
- The scale test stays opt-in through `AIW_SCALE_DB_URL`. Plans mode requires fresh passing evidence after pytest; skipped or deselected tests cannot pass using old reports. Disposable-target and runtime-tenancy checks stay active under Python optimization. Pending standalone batch reports exit nonzero unless the orchestrator explicitly permits pending status.
- Lifecycle failures report the measured route; status mismatches also report the HTTP method and the actual and expected status.

`make load-test-local` drives one-tenant arrivals, conditional workspace polling,
tool turns, saves, scoring workers, feedback chat, self-assessment, and Task 2
launch. It samples the API, worker, and database containers:

- The load gate runs its driver from the API image on Docker's host network. On Colima, the driver reaches the published loopback API ports inside the VM.
- Each participant authorization gets its own HTTP pool. Requests without authorization share one pool.
- Ordinary-route p95 budgets use request-ID-correlated server latency; missing measurements fail admission.
- The driver uses a fixed seed and records each turn's planned delay, observed delay, and independently selected API origin.
- `turn_deadline_synthetic_delay` requires HTTP 201, `kind=assistant_message`, no error code, and two measured calls whose total delay exceeds the reported deadline.
- After an assistant-turn HTTP 202, ReadTimeout, HTTP 502, or HTTP 504, the driver continues conditional conversation polling without repeating the POST (L607). Settlement continues past the active window and expires at POST start plus planned model delays plus 275 seconds. A successful accepted turn records `completed_after_acceptance`.
- A matching reply or change set counts as `completed_after_transport_timeout` only when planned delays plus the five-second overhead budget reach the read timeout. HTTP 502 and 504 also require measured transport time of at least the read timeout. Recovered completions are reported separately in JSON and Markdown, outside request errors and latency budgets.
- Shorter delays, early 502/504 responses, failed, stopped, or unsettled turns, and all other transport or HTTP errors remain failures.
- Worker scoring occupies real leased general slots. Each stack worker runs at concurrency 8 with the default two reserved chat slots, so six slots can run score jobs. Each steps judge and card send of the smoke transport waits a seeded delay at the model boundary, then returns the unchanged smoke reply. The replay does not run `StepsTransport` or write `llm_calls` rows; it cannot measure changes there. The draw depends only on the seed, the stable synthetic target, the dimension, the call kind, and the stage; thread order, nonce, and attempt number do not change it. Judge, card, and feedback calls have separate capped-lognormal distributions. Each defaults to a 26-second median, 109-second p95, and 175-second cap; these are assumptions, not measured percentiles. The stack passes its checkout revision as `AIW_GIT_SHA`, because steps scoring pins the engine commit.
- `score_replay` in `load.json` and `load.md` gives p50 and p95 for queue wait, judge wave, card wave, model phase, last model call to score stored, job creation to feedback served, and total. `total` runs from job creation to the end of the final attempt. It also gives job and attempt counts and each job's drawn delays. The final attempt enters the percentiles; prior attempts stay recorded. Reports also include configured slots, occupancy changes, and replay seeds. `worker_slots.configured` counts all eight slots of each worker, reserved slots included. A final attempt that succeeds without a model call fails the gate as `score_job_no_model_calls`. Another failed or partial score job, or a synthetic arrival without one, fails the gate as missing worker evidence.
- Each job has two structural floors from its drawn delays, after its stages are summed per dimension: `max(judge) + max(card)` (cards after all judges) and `max over dimensions of (judge + card)` (each card after its own judge). Floors exclude local work and retry backoff. The report gives the measured model phase minus each floor. The gap to the floor that matches the schedule is non-model overhead; under a per-dimension schedule, the gap to the barrier floor can be negative.
- `scale_replay_compare.py` prints after-minus-before p50 and p95 for each phase of two `load.json` reports. It refuses reports with a different seed, workload contract, or distribution, different targets, stages, or drawn delays, or incomplete evidence. It prints each report's `worker_model_assumptions.revision` and refuses a report without one. It also refuses reports with retries or from a dirty working tree. It names the queue-order-dependent phases and prints the paired per-target delta of the model phase; the paired delta shows a structural change. An A/A pair of one revision gives the noise band.
- Both commands write aggregate reports and remove their disposable stacks and project API images on exit or signal.

AWS API, app, and worker task definitions enable export to a pinned ADOT sidecar on
task-local loopback:

- The collector sends traces to X-Ray. CloudWatch Embedded Metric Format records go through the ECS log driver into the encrypted `/aiw/staging/telemetry` group (1,096-day retention, like every `/aiw/staging/*` group; L398), namespace `AIW/Service`. Metric dimensions exclude release versions and identifiers.
- The collector has a 256 MiB memory limit and is nonessential. ECS starts it before the application and stops it after application draining. Export failures are logged and must not stop request or job execution.
- The task role and its bootstrap permission boundary permit only the X-Ray write operations the exporter requires.
- Activation order: bootstrap IAM boundary and staging log group changes, then the additive job migration, then API and worker release together. These deployments are manual. The telemetry configuration and local conversion smoke do not establish live AWS ingestion.
- The data policy follows the [FastAPI telemetry configuration](https://fastapi.tiangolo.com/advanced/opentelemetry/), [AWS X-Ray exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/awsxrayexporter), and [CloudWatch EMF exporter](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/awsemfexporter) contracts.
