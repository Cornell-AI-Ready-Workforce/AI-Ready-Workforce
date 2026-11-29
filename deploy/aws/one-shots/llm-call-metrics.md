# Call metrics

Last verified: 2026-11-15

`llm-call-metrics.sql` adds four nullable integer call observations and the
nullable `stage VARCHAR(32)` label. Apply at exactly
`20261115_0001_score_promotions`, after the score-promotions migration and before
rolling API and worker:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-llm-call-metrics <sha>
```

It advances Alembic to `20261113_0001_call_metrics`. The commented reverse
requires that revision, returns to `20261115_0001_score_promotions`, and runs after
restoring the old API and worker images.
The new model columns are excluded from research and candidate data exports.
