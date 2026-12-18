# Scoring input and serving reads

Status: canonical | Last verified: 2026-12-18

## Input and call flow

Scoring uses a frozen instrument and evidence stream boundary. Trusted event
admission and capability manifests identify what the candidate could see and
edit. Action annotations must resolve packet-local pointers, hashes, exact
candidate excerpts, and source references. Assistant work and untrusted client
observations cannot become candidate judgment evidence.

What a stored `moves_v1` row returns, and the live feedback chat, are in [Steps feedback chat](steps-feedback-chat.md).

## Attempts and serving reads

Finalization validates complete evidence and matching session/run identities,
then atomically inserts the result, writes the report and caches, demotes the
old current run, and promotes the new one. It locks **session before job** and
checks the immutable owning attempt. A conditional `running`-state transition
also fences an already superseded run. Stale attempts cannot promote; failure
keeps the last successful current result. The failed write moves only a
`running` run, under its row lock: when a finalize commits but its caller sees
an error (a lost commit acknowledgement), the run stays completed and current
and keeps serving. The permanent-failure path uses
the same lock order.

A score result belongs to a run only when the tenant, session and run ID
all match. Serving reads also require a completed current run. A report
must name that run’s first result in result ID order. The cohort report,
employee dashboard and historical run read use the same order. A second
result with a higher ID cannot count a participant twice or change the
displayed score. A reversal still requires exactly one original result.
If a session has a result without a matching completed current run, the
serving read raises an
integrity error. A historical read can select an earlier completed run
with the same tenant and session.

Feedback copy provenance (L318, L321):

- Research exports keep the recorded string; existing receipts are not backfilled.

The employer cohort summary and its disclosure rule are in [Cohort report](cohort-report.md).
