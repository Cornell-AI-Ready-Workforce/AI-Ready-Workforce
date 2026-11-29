# Score promotions

Last verified: 2026-11-15

`score-promotions.sql` adds the `score_promotions` table. The table holds one
row for each session whose serving score an operator promoted: the run that
served before, the promoted run, and the saved report and view that a reverse
restores. It is under forced RLS with four tenant policies. Apply at exactly
`20261111_0001_judge_checkpoints`, before `schema-one-shot-llm-call-metrics`
and before rolling API and worker:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-score-promotions <sha>
```

It advances Alembic to `20261115_0001_score_promotions`. A second run refuses
and changes nothing.

The commented reverse requires exactly `20261115_0001_score_promotions`, drops
the table and returns to `20261111_0001_judge_checkpoints`. Before the reverse:
reverse every promoted session through the score-version route, reverse call
metrics if it was applied, and restore the old API and worker images. The drop
deletes the saved records, so a session that is still promoted can no longer
be reversed.
