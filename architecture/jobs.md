# Durable jobs

Status: canonical | Last verified: 2026-11-29 (L731: generation calls allow 270 s; earlier 2026-11-21: L708: reserved chat slots and shared tenant discovery; earlier 2026-11-12: a score job result read drops model confidence; slot progress renews no lease; dispatch treats an empty lease extremum as due; handler delivery-failure writes hold the job lock; terminal writes fenced on status, owner, and attempt; claims close superseded attempts; a one-shot closes older orphan attempts; superseded email attempts cannot fail a delivery; retained score failure log codes; steps call progress and liveness windows; one job per idempotency key; L539: seventeen job types, score job modules, retired summary jobs fail on claim; split from architecture.md)

## Claims, leases, and retries

[Jobs](../apps/api/app/services/jobs.py) persist generation, scoring, export, and
email work. Job states (`JobRunStatus`) are `pending`, `running`, `retrying`,
`completed`, and `failed_permanent`. Attempt states (`JobAttemptStatus`) are
`running`, `completed`, `failed`, and `interrupted`.

Submission:

- `submit_job` reads the idempotency key in the scope `<tenant_id>:<job_type>`. A known key returns its cached receipt.
- An unknown key inserts the job with `ON CONFLICT DO NOTHING` on the unique index `uq_job_runs_idempotency` (`idempotency_scope`, `idempotency_key`; rows without a key are not constrained). A concurrent submission that loses the insert returns the receipt of the job that holds the key, so one key never has two jobs.

Claims:

- Workers claim eligible pending jobs, elapsed retries, and expired leases with `FOR UPDATE SKIP LOCKED`. The claim UPDATE uses the locked job's tenant and ID without repeating readiness predicates.
- Each claim makes one UPDATE attempt. A row count other than one raises `job_claim_lost_locked_row`; the worker loop logs `worker_slot_crashed` and exits.
- Claim transactions finish before external work; finalization uses a short transaction.
- Workers claim only job types registered in the catalog. A worker skips a job of an unknown type; the job keeps its state and attempt count until a worker that knows the type claims it. This protects new job types during rolling deploys and rollbacks.
- The [claim transaction](../apps/api/app/services/job_claim.py) filters job types in SQL. In a continuous worker, the first `worker_interactive_slots` (`AIW_WORKER_INTERACTIVE_SLOTS`) slots are reserved slots. A reserved slot claims only `feedback_chat_reply` jobs: pending jobs, elapsed retries, and expired leases. The other slots are general slots. A general slot claims any registered job type. In each tenant, it claims `feedback_chat_reply` jobs first, then the oldest job.
- The default is zero reserved slots at `worker_concurrency` 1, one at 2 or 3, and two at 4 or more. Settings validation rejects a negative value. When concurrency is greater than 1, it also rejects a value equal to or greater than concurrency. A rejected value stops every process that loads settings at start-up, the API included. At concurrency 1, a valid explicit value gives zero reserved slots.
- A continuous worker runs one tenant discovery per `worker_poll_interval_seconds` (default 0.2 s) per process, and all its slots share the result. Discovery covers shared and isolated tenants, has no job-type filter, and lists at most 32 tenants. An idle slot waits until the next discovery time of the result it read. A slot that finishes a job reads the shared result at once and can claim at once.
- While the general slots are busy, each idle reserved slot runs one claim transaction for each listed tenant at each poll interval.

Transient database failures:

- Connection and timeout failures in dispatch, startup, and main-loop heartbeat writes log sanitized warnings and retry with jitter, capped at 30 seconds. A failed shared discovery raises in every slot that reads that result, and each of those slots enters this retry path.
- Continuous failures that reach `worker_heartbeat_file_stale_after_seconds` re-raise through the crash path when the failed database call returns. A long main-loop heartbeat retry blocks liveness-file refreshes and crashed-slot checks, so the health check can replace the task first.
- A successful operation resets the failure window. A committed claim records a database-response mark on its dispatch slot; a failed attempt restarts the window only if that mark is newer than the attempt's start. Heartbeat writes never reset the dispatch window. Slow connection failures without a database response stay bounded, even when each connection attempt takes minutes.
- Dispatch treats a tenant as due when its `job_dispatch_summary` row has pending jobs or running jobs whose earliest lease has expired. A row with running jobs and no earliest lease is also due: the summary trigger computes extrema before it locks the row, so a concurrent completion and claim can leave the extremum empty. A trigger change that computes extrema under the lock is pending (schema change).
- Other exceptions still terminate the slot or main loop.
- Background worker-heartbeat write failures log sanitized warnings and retry at the next heartbeat interval. Startup and main-loop heartbeat writes raise on nontransient failures or exhausted database retries. The supervisor returns the child process's nonzero exit status.

The [job catalog](../apps/api/app/services/job_catalog.py) registers seventeen
[JobType records](../apps/api/app/services/job_types.py). Each record owns its
handler, steps, progress, read policies, and callbacks at named execution positions:

- The core runner in `jobs.py` owns dispatch, leases, retries, ownership checks, and job reads and writes. `job_claim.py` owns the claim transaction: the ready-job select, the lease update, and the attempt row. [Job lifecycle](../apps/api/app/services/job_lifecycle.py) owns the return to `pending`, operator requeue, the closing of attempts that lost their lease, and the attempt check for scope writes. `job_types.py` defines the adapter contract and documents failure ordering and transaction ownership.
- `job_catalog.py` is the composition root and the only core module that imports scopes. `test_job_core_imports.py` rejects scope imports in the eight core job modules. Handlers live in scope job modules and keep the `run(job) -> dict` interface; `score_job.py` runs the setup, evaluation, and report modules.
- Evaluator factories use the typed `EvaluatorProvider` adapter. Each provider creation resolves the jobs-module factory. `job_errors.py` loads scope detail rules from `job_catalog.py` at call time.
- Scope diagnostics follow `error_class` and precede provider fields.
- Failure classification precedence: sensitive research export, runtime cap, retry exhaustion, database errors, ordered scope rules, then generic rules.
- Score failure locks SESSION before JOB and clears pending input after terminal fields, in the job transaction. Email delivery failure commits separately before terminal job fields. Superseded attempts keep diagnostics without terminal writes.
- A handler write of a delivery failure locks the job row in [job lifecycle](../apps/api/app/services/job_lifecycle.py) when its attempt is still the running attempt, then locks the delivery row, and holds both until it commits. No claim can supersede the attempt before the write lands. The runner's failure-path write checks the attempt without a second job lock, because the runner already holds it. A superseded attempt writes nothing, records no `send_email_failed` audit, and logs `job_attempt_write_refused` with `attempt_no`. A later attempt's `sent` state stays, and later provider events still apply.
- Research exports audit after the ownership check and before completed fields. Their cleanup callback runs after rollback for superseded results and completion failures. A committed archive survives a lost commit acknowledgement, without failure writes.
- A `database_timeout` during the completion write retries the write after 1, 2, and 4 s. If a transient error remains, the job keeps its attempt and lease expiry recovers it.

Leases and ownership:

- A claim is identified by job, owner, and immutable attempt number. Heartbeats renew at one third of the lease duration using that fence. A zero-row update means ownership was lost. The heartbeat stops and joins before terminal writes. Completion, failure, and retry lock the job with one statement that requires status `running`, the claim's owner, and its attempt number; release returns the job to `pending` in one conditional update with the same three conditions. A stale, released, or already finished attempt writes nothing.
- A completion retry that finds both the job and its own attempt `completed` is a lost commit acknowledgement. It counts as success before the ownership check.
- A claim marks every earlier attempt row of the job that is still `running` as `interrupted`, with `error_code` `lease_expired`. Attempt rows written before this rule can still show `running`; the one-shot [`orphan-job-attempts.sql`](../deploy/aws/one-shots/orphan-job-attempts.md) closes those of finished jobs with the same values.
- The ownership-loss event flows through the provider context, including scoring and hedge threads. LiteLLM checks it before every provider attempt, so lease loss blocks retries and later calls. A provider request already running can finish.
- Lease renewal stops at `worker_job_max_runtime_seconds` (default 1,800 seconds). This cap applies to every job type, including research exports and timebox sweeps. It is independent of slot freshness and does not force a handler to exit. It sets a separate event that blocks new provider attempts and leaves the last lease to expire.
- After the handler returns, the database ownership check still controls finalization. A completed handler can store its result after the cap if no worker reclaimed the job. A handler stopped by the cap records `job_runtime_exceeded` with sanitized detail and a terminal attempt row through the normal failure path. Superseded attempts cannot finalize.
- Blocked provider attempts log `llm_call_skipped_ownership_lost` or `llm_call_skipped_runtime_exceeded`, outside the `llm_call_failed` alarm.
- With default settings, LiteLLM provider calls allow up to 480 s; steps transport calls allow 600 s, bounded by the remaining job time; each generation codesign call allows 270 s (L731).

Retry budgets:

- Operator requeue raises `attempt_count` to the maximum of its current value and all recorded attempt numbers for that job (`score_runs.job_attempt` and `job_attempts.attempt_no`, filtered by tenant and job in the requeue transaction). It sets `max_attempts` to the raised count plus the job type's creation budget. This grants a fresh retry budget and replaces any shutdown extensions.
- Creation budgets: `worker_max_attempts_default` for score jobs and most other types, one for chat replies, and three for segment annotations. Enqueue and requeue share these per-type defaults.
- Retry delays count attempts within the current budget, not the cumulative count. Shutdown refunds increase the budget without increasing backoff. Email retry grants preserve backoff: retry-delay calculation uses the retry budget from before the grant. Cumulative attempt numbers do not change.
- Requeued score jobs append new attempt numbers without reusing score-run rows.
- Requeue and shutdown release return a job to `pending` through `return_job_to_pending`. The session timebox sweep still resets its reused row with its own field writes (`session_timebox_sweep.py`).
- A stored `candidate_debrief_summary` job fails on its next claim with `validation_error` and `scoring_protocol_retired:<protocol>`, the protocol of the session's served retired row or else `legacy`. It does not retry.
- Database statement cancellation, operational errors, and pool timeouts use `database_timeout`. Retries use exponential backoff with a minimum 30-second base. Exhausted attempts keep the error code.

Slot liveness:

- The runner has `worker_concurrency` slots, reserved and general, and a liveness heartbeat. Every slot must make progress within `worker_heartbeat_file_stale_after_seconds` (600 s) for the main loop to refresh the liveness file.
- Job returns and completed LLM transport attempts, successful or failed, record progress for their slot. Copied context carries LiteLLM progress into scoring and hedge threads; the steps transport captures the callback on the job thread. Steps reports progress at each call end, including deadline stops; calls refused before an attempt report none. Callbacks from finished jobs cannot refresh a later job, and progress in one slot does not refresh another slot. Slot progress is in memory and feeds only the liveness file: it writes no job row and renews no lease. A superseded attempt keeps only its own slot fresh, until the transport refuses its next call with `job_ownership_lost`.
- Each database attempt stamps its slot during bounded recovery. These stamps prevent completed recovery attempts from appearing idle; they do not bound a blocking database call. They do not reset the database failure window.
- The liveness file has its own 600 s freshness window after slot freshness expires. A 600 s steps call can briefly stop file refreshes, but call-end progress resumes them before the file becomes stale. This assumes a responsive main loop, fresh other slots and no long non-call stall.
- A slot-loop failure terminates the process. A stalled main loop also makes the file stale.
- One-shot mode (`--once`) is serial and retries transient database errors. It runs its own tenant discovery for each claim and can claim any registered job type.
- Dispatch uses bounded tenant probes and status deltas, and queue latency is computed in SQL without loading the whole backlog. Pending-job claim metrics count from `next_attempt_at`, or `created_at` when unset, so released jobs exclude earlier execution time. Metrics failures do not hide job failures.

Failure diagnostics use `job_error_detail()` for job attempts, email
deliveries, analytics delivery errors, service experiment budget errors, and error-detail logs:

- A failure with an exception stores the exception class and allowlisted fields: registered leading backend error codes, known table names, statement kinds, SQLSTATE codes, validation field paths and error kinds, and nonnegative `kept`/`dropped` evidence-overflow counts. Fixed failure codes and readiness checks without exceptions omit `error_class`. Missing database fields are `unknown`.
- Stored code suffixes are excluded except registered generation and segment markers. Historical validation paths keep numeric list indices of at most four ASCII digits. Other unknown path parts become `*`.
- Score retry and permanent-failure logs retain registered leading error codes and known dimension/failure pairs. Stored classification, retry policy and API error fields are unchanged.
- Exception messages, SQL parameters, input values, and arbitrary validation keys never enter candidate-bearing error diagnostics.
- Fixed feedback and experiment code fields keep registered production codes; unregistered errors store the exception class name. Registered budget-stop and `feedback_label_*` codes keep their reasons without arbitrary suffixes.
- Staff job status and result reads sanitize historical details without rewriting stored rows.
- The result read of a score job drops each key that contains "confidence" and each key with the word "certainty", at any depth, for new and stored rows: no surface shows model confidence. `job_runs.result` keeps the value, and the operator `candidate-data.zip` exports it as stored.
- Email diagnostics keep known provider HTTP statuses and error types, delivery failure codes, configuration and template checks, and template field names; unknown provider error types become `unknown`. Readiness diagnostics keep worker and stale-lease counts. Diagnostics exclude addresses, message text, template values, and secrets.

Shutdown:

- The worker supervisor handles SIGTERM and stops new claims. Job threads drain for up to 90 seconds within the ECS 120-second stop timeout. The supervisor stops the child process before it returns unfinished claims to `pending`, clears their leases, and marks unfinished attempt records `interrupted`. Earlier attempts that a claim left `running` close with `lease_expired`, so they use up no refund.
- Attempt counts stay monotonic. The first two shutdown interruptions per job increase `max_attempts` by one; later releases leave the retry limit unchanged. Attempts closed at a claim after lease expiry (`lease_expired`) do not count. Release never reuses score-run attempt numbers.
- One reclaim past `max_attempts` runs the handler to recover a crash on the last attempt. The next claim fails permanently with `retry_exhausted` before the handler runs. Exhausted score jobs also terminalize their orphan score runs. Job results and idempotency keys do not change.
- Lease release uses tenant and worker scope, with a 20-second process deadline. A failed release exits unsuccessfully; the leases expire and permit a reclaim under the same one-reclaim limit.
- Each released job emits a structured `job_released_on_shutdown` event.
- The ECS worker uses an init process to reap orphans. Dedicated Compose workers have a two-minute stop grace period.

## Outbound email

A deliberate send atomically creates an `email_deliveries` row and `send_email`
job, then returns HTTP 202. The job loads the delivery, sends through the
provider, and persists delivery state. The run-level batch locks the run and
participants, selects only participants with no delivery, rotates tokens, and
stages the whole batch in one tenant transaction. Retries cannot rotate tokens
or create eligible deliveries twice. Existing failed, bounced, or suppressed
deliveries require explicit per-participant recovery.

`AIW_EMAIL_PROVIDER` has no default and selects exactly one of Resend or SES.
Configuration errors fail before enqueue/send. Resend uses its provider
idempotency key. SESv2 lacks an equivalent request token, so a provider-accepted
send followed by an ambiguous local commit keeps a narrow duplicate-send risk.
Local attempt fencing cannot remove that provider limitation.

Resend webhooks verify the raw-body signature, deduplicate by event ID, resolve
the delivery through the narrow policy in
[Roles and row-level security](identity-and-tenancy.md#roles-and-row-level-security), and persist the event before
acknowledging it. Delivery transitions are monotonic: terminal failure, bounce,
suppression, or complaint cannot be replaced by a later benign event. SES event
ingestion is explicitly unavailable where it has not been configured.

Operator messages use stable, provider-neutral codes and correlation IDs. Raw
causes stay in structured operational logs. The no-send readiness endpoint
separates configuration, local worker/webhook health, and provider-event
availability without contacting the provider.

Implementation: [email deliveries](../apps/api/app/services/email_deliveries.py),
[assessment run invites](../apps/api/app/services/assessment_runs_invites.py) (the
run-level batch), [invite transport](../apps/api/app/services/assessment_invites.py), and
[email readiness](../apps/api/app/services/email_readiness.py).
