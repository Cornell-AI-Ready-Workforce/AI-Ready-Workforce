# Durable jobs

Status: canonical | Last verified: 2027-01-01

## Claims, leases, and retries

Claims:

- Claim transactions finish before external work; finalization uses a short transaction.
- In one tenant, a claim takes chat replies first, then research exports, then all other work, oldest first in each group.
- A worker with a concurrency above one starts one extra slot. The job and its lease heartbeat can use two threads and two database connections at once. The extra slot claims only the jobs that call no model: `send_email`, `research_export`, `session_timebox_sweep` and `assessment_autorevoke`.

The [job catalog](../apps/api/app/services/job_catalog.py) registers eighteen
[JobType records](../apps/api/app/services/job_types.py). Each record owns its
handler, steps, progress, read policies, and callbacks at named execution positions:

- The core runner in `jobs.py` owns dispatch, leases, retries, ownership checks, and job reads and writes. `job_claim.py` owns the claim transaction: the ready-job select, the lease update, and the attempt row. [Job lifecycle](../apps/api/app/services/job_lifecycle.py) owns the return to `pending`, operator requeue, the closing of attempts that lost their lease, and the attempt check for scope writes. `job_types.py` defines the adapter contract and documents failure ordering and transaction ownership.

The [private feedback job](../apps/api/app/services/private_feedback.py)
targets a completed score run. It uses a model slot. Its result contains
only the retention status. Participants cannot read the job.

Stored lifecycle states:

- Job runs accept `pending`, `running`, `retrying`, `completed`, and `failed_permanent`.
- Job attempts accept `running`, `completed`, `failed`, and `interrupted`. Attempt
  numbers are unique per tenant and job. At most one attempt per job can be
  running. A reclaim closes the old attempt before it inserts the new one.
- Sessions accept `active`, `ready`, `in_progress`, `submitted`, `scored`,
  `void`, and the legacy `completed`. Score-run status inputs are not a closed set.
- The worker dispatch trigger locks the tenant summary row before it reads the
  pending and running extrema. At READ COMMITTED these reads see job writes that
  committed during the wait. Dispatch uses the earliest stored lease expiry to
  find due running work.

Leases and ownership:

- With default settings, LiteLLM provider calls allow up to 480 s; steps transport calls allow 600 s, bounded by the remaining job time.

Retired scoring protocol:

- A stored `candidate_debrief_summary` job fails on its next claim with `validation_error` and `scoring_protocol_retired:<protocol>`, the protocol of the session's served retired row or else `legacy`. It does not retry.

Retired generation model mode:

- A stored `generate` job with no authored content and no fixture mode fails on its next claim with `validation_error` and `generation_model_mode_retired`. It does not retry.

Retired red-team and fairness jobs:

- A stored `redteam` or `fairness_smoke_run` job fails on its next claim with `validation_error` and `job_type_retired`. It does not retry. Both types stay in the catalog, because a worker never claims an unregistered type. Completed jobs and stored run rows stay readable and stay in the exports.

Failure diagnostics use `job_error_detail()` for job attempts, email
deliveries, analytics delivery errors, service experiment budget errors, and error-detail logs.

Shutdown:

- Each released job emits a structured `job_released_on_shutdown` event.

## Outbound email

AWS staging runs without an outbound email provider. Its task definitions omit
sender settings and its runtime policies grant no SES sending permission.
Email readiness reports `unconfigured` without a provider. Delivery webhooks
are `not_applicable` for all providers.

`AIW_EMAIL_PROVIDER` has no default and selects exactly one of Resend or SES.
Resend uses its provider idempotency key. SESv2 lacks an equivalent request
token, so a provider-accepted send followed by an ambiguous local commit keeps a
narrow duplicate-send risk. Local attempt fencing cannot remove that provider
limitation.
