# Score publication

Status: canonical | Last verified: 2026-12-03

## Mixed state

Effects on the self-reflection page in the mixed state:

- With an `idle` job, the wait card shows until it times out: no job stage
  reaches the page.

No read repairs the state. A retry within the attempt budget serves the
feedback ([steps scoring](steps-scoring.md)); after the last attempt, the
session stays in this state until a staff requeue.
[`score-publication-read.sql`](../deploy/aws/one-shots/score-publication-read.md)
counts such sessions.
