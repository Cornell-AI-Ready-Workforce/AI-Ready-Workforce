# Serving a stored score version

Status: canonical | Last verified: 2026-12-18

A stored score version becomes the serving score of a session in a separate operator step.
The import stores a version and never serves it ([Score versions](scoring.md#score-versions)).
Promote makes one stored version the score that every staff read shows. Reverse restores the
rows that promote replaced. Remove deletes stored versions that are not served.

Before a reverse, the preview and the write check the same records for
every selected session. The current report must identify the promoted
result. The original run must belong to the same tenant and session and
have one completed result. Both the saved report and its payload must
identify that result. The saved report and any saved view must belong to
the session being restored. If one check fails, no session changes.

## What readers show

- A promoted summary keeps the original scoring time. The prior run must have
  exactly one result for this tenant and session. Otherwise the summary read
  fails with `score_switch_prior_result_missing`.

- A requeued score job on a promoted session fails before it creates a run, because the frozen
  protocol is retired; the serving rows do not change.

## Census

`score-switch-census-read.sql` is a read-only one-shot for the Study 1 family. It holds
production ids, so it is not in the public tree; a maintainer checkout adds it to
`deploy/aws/one-shots/`. It prints counts by served protocol, frozen protocol
and stored version label, accepts `20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` and ends with `ROLLBACK`.
