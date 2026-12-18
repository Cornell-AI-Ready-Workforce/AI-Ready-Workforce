# Live steps scoring

Status: canonical | Last verified: 2026-12-18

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
- The [card writer](../packages/aiw-scoring/src/aiw_scoring/cards_b.py) returns all cards for the unit or none. In a parallel batch a run stop takes precedence, followed by other exceptions, failed calls, then failed checks. Session order breaks ties. A failed call keeps the job eligible for its remaining attempts even when another card fails validation after its rewrite. A check failure alone or a failed call on the final attempt leaves the scored levels intact and sets `card_check.status` to `failed`.
- Checkpoint reads, writes, report finalization, and feedback publication lock the session and prior Task 1 session before the job. They use the existing running-status, lease-owner, and attempt predicate, with coherent tenant/session/job/run identities. Elapsed lease time alone adds no rejection after the runtime cap. Raw-evidence digests are rechecked before report finalization and feedback serving. These reads remain under session locks: the prior Task 1 purge marker is not checked by the ownership fence, so hashing before its lock could miss a concurrent purge. This remains a lock-cost limit. Superseded or purged inputs cannot reuse, write, or serve new feedback. Finalization requires exactly the supported dimension set across disjoint acknowledged and explicitly skipped dimensions. Every acknowledged source must still have its matching row; skips cannot hide missing or foreign provenance. Forced RLS and tenant-composite foreign keys protect the checkpoint table. Tenant migration and deletion discover it through the model tenancy registry.
- Production installs [judge-checkpoints.sql](../deploy/aws/one-shots/judge-checkpoints.sql) after assignment modes and before rolling API and worker. Its [runbook](../deploy/aws/one-shots/judge-checkpoints.md) covers the exact-head guard, atomic schema/version advance, forced RLS, and grants; PostgreSQL parity verifies equivalence with Alembic.

## Streamed judge and card send

Before go-live, four checks run on staging: provider usage of a known stalled call, to learn whether a closed stream is still billed; the LiteLLM `stream_timeout` and `request_timeout` of `nto.gemini-4-hydrogen` (judge and card) are not below 600 s, and `x-litellm-timeout` applies to a stream; the route headers `x-litellm-attempted-fallbacks`, `x-litellm-attempted-retries` and `x-litellm-response-duration-ms` are present on stream replies; gateway evidence of upstream completion for a sample of accepted streamed sends, which answers the upstream-completion adoption gate under Local scoring diagnostics.

## Local scoring diagnostics

- [Streaming](../apps/api/scripts/scoring_diagnostics/streaming.py) is a diagnostic subclass of the steps transport. Application scoring does not import it. Cards use the production streamed send.
- The client cannot prove whether the gateway synthesized a completion event. Genuine upstream completion remains an adoption gate requiring gateway evidence.
- Journals retain timing, safe model identifiers, numeric usage, failures, and structural decisions. They omit content, reasoning, quotes, notes, and error bodies.
- Full-job terminal receipts include failures and elapsed time. Valid rewritten cards count as complete. Calls avoided by B3 are a separate deterministic result.

A full job succeeds only with a validated judge and a valid card for each dimension of the unit. Jobs above 240 seconds miss the upper target; 180 seconds is preferred.
One supervised transport pair gates further repeated comparisons. Production adoption requires reliability evidence; early stream activity alone is insufficient.
