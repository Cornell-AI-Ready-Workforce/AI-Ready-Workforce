# Live steps scoring

Status: canonical | Last verified: 2027-01-01

## Task 2 launch

Before the first Task 2 launch, the API requires the Task 1 reflection and reaction.
For `ai_feedback` and `ai_feedback_chat`, it also requires the `feedback_instance_served`
event. A direct launch returns HTTP 409 with `task1_feedback_pending` while the
cards are pending. The `self_reflection` group has no Task 1 cards. Its bonus
check still requires the Task 1 score when the improvement bonus is enabled.

## Transfer study exit

In both transfer-study arms, score publication queues a separate
[private feedback job](../apps/api/app/services/private_feedback.py)
for retained Task 2 work. The same transaction moves the text-free judge
checkpoints to that job. The score is available before writing starts.

The job restores the original event boundaries and checks the score run,
checkpoint hashes, packet and prior score. It writes no grades. It checks
ownership, consent and the evidence again before storing the private
report under the score run ID. A purge removes checkpoints and retained
text. A retry skips a saved report. Completion or terminal failure clears
the checkpoints. A terminal job cannot be requeued without those inputs.
No private job emits a served event or grants chat access.

The debrief stays closed. Only a recorded self-assessment releases the score state and survey URL. A ready score adds the rounded four-dimension mean, using the Task 1 rule. The self-assessment response contains no report details.

## Score history in the evidence packet

The Task 2 packet keeps the Task 1 score history. Before selecting the served
result, it checks any promotion against the same run, original result and
report pointer as a research export. An inconsistent promotion raises
`research_export_score_switch_serving_invalid`. A packet with no earlier
task reads no score history.

## Live steps_v1 scoring

The score job of a `steps_v1` session runs the [AI Fluency Scorer](../apps/api/app/services/steps_scoring.py):

- The job scores the dimensions of the session's frozen unit: all four, or the subset its `dimensions` key names (L760). The packet header order is `session_dimension_order` with the other dimensions left out. A dimension outside the unit gets no judge call, no checkpoint and no card, and the record holds only the unit's dimensions. A subset record stores no overall score, so the report, the receipt, the feedback chat and the self-reflection status show none, and the report has no top tip. A subset session with a Task 2 fails with `steps_dimension_subset_task2`.
- A retry reuses matching dimensions and judges only missing ones. Cards start only after every dimension of the unit is present. Binding, version, payload, or source mismatches emit a content-free `steps_checkpoint_refused` code, remove the refused row under the ownership fence, and judge that dimension afresh. Successful reuse logs dimension, original run/attempt, current run, and binding digest. This explicit replacement supersedes the earlier immutable-mismatch design.
- The [skill writers](../packages/aiw-scoring/src/aiw_scoring/cards_b.py) run in parallel. Each writer uses the same fixed score evidence. [Local checks](scoring.md#reviewing-the-cards) retain valid lines. Both the score job and `private_feedback` store levels and the failed dimension keys immediately for check failures. Checks alone never retry a job.
- A failed writer call uses remaining job attempts. On the last attempt or when a card reaches the job deadline, keep finished cards and mark unfinished skills as failed. With no finished writer, retry while attempts remain. On exhaustion the score job serves levels with a failed check and the private job fails without storing a report. Authentication and TLS failures still stop the writer run. Provider telemetry uses the owning job type.
- Checkpoint reads, writes, report finalization, and feedback publication lock the session and prior Task 1 session before the job. They use the existing running-status, lease-owner, and attempt predicate, with coherent tenant/session/job/run identities. Elapsed lease time alone adds no rejection after the runtime cap. Raw-evidence digests are rechecked before report finalization and feedback serving. These reads remain under session locks: the prior Task 1 purge marker is not checked by the ownership fence, so hashing before its lock could miss a concurrent purge. This remains a lock-cost limit. Superseded or purged inputs cannot reuse, write, or serve new feedback. Finalization requires exactly the supported dimension set across disjoint acknowledged and explicitly skipped dimensions. Every acknowledged source must still have its matching row; skips cannot hide missing or foreign provenance. Forced RLS and tenant-composite foreign keys protect the checkpoint table. Tenant migration and deletion discover it through the model tenancy registry.
- Production installs [judge-checkpoints.sql](../deploy/aws/one-shots/judge-checkpoints.sql) after assignment modes and before rolling API and worker. Its [runbook](../deploy/aws/one-shots/judge-checkpoints.md) covers the exact-head guard, atomic schema/version advance, forced RLS, and grants; PostgreSQL parity verifies equivalence with Alembic.

## Streamed judge and card send

Each `steps_judge_call` line keeps the response body's `model_served` and the
gateway's `x-litellm-model-id` header as `litellm_model_id`. The latter is null
when absent. Each attempt retains its own deployment ID even if the stream breaks
after the headers arrive. The lab journal keeps the header under its wire name.
Neither field changes scoring or billing.

Before go-live, four checks run on staging: provider usage of a known stalled call, to learn whether a closed stream is still billed; the LiteLLM `stream_timeout` and `request_timeout` of `nto.gemini-4-hydrogen` (judge and card) are not below 600 s, and `x-litellm-timeout` applies to a stream; the route headers `x-litellm-attempted-fallbacks`, `x-litellm-attempted-retries` and `x-litellm-response-duration-ms` are present on stream replies; gateway evidence of upstream completion for a sample of accepted streamed sends, which answers the upstream-completion adoption gate under Local scoring diagnostics.

## Judge replay

[`replay_gate.py run`](../packages/aiw-scoring/scripts/replay_gate.py) tests
validation, repair and level calculation when the original judge requests stay
unchanged. It also measures drift behind the recorded lab route. Changes to
the judge prompt, rubric, facts or packet that alter a stored request cause
exit 2 before any model call. The replay uses the lab transport and saved model.
It cannot test changes to `STEPS_JUDGE_ROUTE` or `steps_transport.py`.

The private baseline must contain `replay-paths.json`. Its `source_run`,
`additional_run`, `official_run`, `reliability_run`, `routing_run` and
`credentials_dir` entries name directories relative to `--lab`.
The sample of 160 takes the first 80 sessions per task in SHA-256 order of
`sim-gate-v1:` followed by the session ID. The three baseline tables must cover
exactly this sample. Their settings file supplies the limits.

`--check` rebuilds the official requests with an empty nonce and checks the
stored hashes before any gateway access. A mismatch stops the run. The paid
`--out` mode repeats these checks, then sends one pilot request per dimension
through the lab route at the recorded reasoning effort. All four must succeed
before the remaining requests start. Up to 128 calls can run at once. Keep
the shared gateway free for active study cohorts.

The private run folder holds the manifest, call journal, accepted answers,
candidate levels and receipt. An interrupted run resumes in that folder only
with matching code, inputs, route and baseline. The gate saves each answer
before it records acceptance in the journal. Each saved answer must match
one accepted call by session, dimension and nonce. If either record is missing
or the records disagree, the gate refuses to resume. Twenty failed cells stop queued
work. Any missing cell prevents a verdict. A live replay exits 0 within the
limits and 1 outside them. A refused or incomplete run exits 2. A failed replay
must block release, but the release script does not check the receipt yet.
The offline `compare` command remains advisory.

## Local scoring diagnostics

- [Streaming](../apps/api/scripts/scoring_diagnostics/streaming.py) is a diagnostic subclass of the steps transport. Application scoring does not import it. Cards use the production streamed send.
- The client cannot prove whether the gateway synthesized a completion event. Genuine upstream completion remains an adoption gate requiring gateway evidence.
- Journals retain timing, safe model identifiers, numeric usage, failures, and structural decisions. They omit content, reasoning, quotes, notes, and error bodies.
- Full-job terminal receipts include failures and elapsed time. Valid rewritten cards count as complete. Calls avoided by B3 are a separate deterministic result.

A full job succeeds only with a validated judge and a valid card for each dimension of the unit. Jobs above 240 seconds miss the upper target; 180 seconds is preferred.
One supervised transport pair gates further repeated comparisons. Production adoption requires reliability evidence; early stream activity alone is insufficient.

## Local persona runs

[The persona runner](../apps/api/scripts/persona_run/command.py) reads the same bundle digest as
`scenarios check`. It compiles the scoring unit and selects the tiered steps in the declared dimensions.
The weak persona plans easy steps. The average persona adds medium steps. The strong persona plans all steps.
The runner reads `task-summary.json` from the bundle's parent directory and checks its bundle digest.
The player gets a neutral task summary, planned and unplanned acts, and the workspace clock.
Before sending an action, the player checks the reply against the current files, card, open revisions
and deliverable slots. A malformed or refused decision gets one retry with a fixed refusal code.
A separate review gets the task facts, item questions, file inventory and workspace trace. The trace
identifies opened and edited revisions, selection changes and submitted files. It stays in memory.
The review sees neither the plan nor the score. Both Codex calls use `xhigh`. The review gets one retry
for a malformed reply. It must give exactly one answer per selected item, with a value of `yes`, `no`
or `cannot_assess`.

The runner uses an existing loopback API and worker. It creates synthetic QA sessions, drives the candidate
workspace and submits to the stack's scorer. A slot with several eligible files requires an explicit choice.
The runner reads the served score from the derived research export and the model calls from the raw research
export. It checks each archive's run ID, kind and file hash, then verifies the scored sessions, dimensions,
rubric, binding and facts. Only a judge answer of `yes` or `no`
counts as a chance. For a planned miss, the review distinguishes a skipped act from an observed act without
credit. Uncertain reviews stay unresolved.

A supervised run covers one person. After owner sign-off, a full run covers four strong, two average and two
weak people per task, split equally between terse and wordy styles. A finding means no strong person earned
an item despite at least one chance, or both weak people earned an unplanned item. Two further strong people
can retest the first finding. The runner prints the number of items without a chance alongside the status.
The runner writes results beside the bundle. A supervised run writes `participant-check.single.json`.
The fleet writes `participant-check.json`. When a complete fleet result exists, a failed rerun writes
`participant-check.failed.json` and a failed follow-up writes `participant-check.follow-up.json`.
Both leave the complete result intact. Repeating a failed fleet or follow-up reuses complete people
from the matching result. A changed digest invalidates the result.
Findings are diagnostic and never block import or release.
