# Latency censuses

[`latency-census-read.sql`](latency-census-read.sql): assistant turns, calls and
tools. Read only; ends in `ROLLBACK`. Accepts `20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or one of `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. Run:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-latency-census-read <sha>
```

Tool outcomes add `recovered_error` for completed receipts with `result.ok=false`.
Error labels use `error_code`, else `result.error_code`, through the fixed set.
Tool results that cannot convert to JSONB have `result_invalid` counts by tool.
Their result keys are skipped; the read retains the stored status and counts an unknown error as `other`.
`failed_before_last` includes both terminal and recoverable failures before the
last mutation. `cached_field_present` counts JSON numbers, including zero;
`cached_field_null` counts explicit nulls. Missing keys, strings and booleans
count in `cached_tokens_missing`. Argument sizes count stored JSON bytes.

Assistant `reasoning_tokens` measurements read the stored response body.
`reasoning_tokens_zero` counts calls whose body reasoning value is numeric zero.
The body value can be LiteLLM's: a synthesized zero or a nonzero estimate cannot
be distinguished from a provider-reported value. The `reasoning_tokens` column
added in revision `20261113_0001_call_metrics` is the reliable source for later
rows; this census continues to read the body.

[`scoring-latency-census-read.sql`](scoring-latency-census-read.sql): scorer
calls, score jobs and feedback replies. Read only; ends in `ROLLBACK`. Accepts
`20261111_0001_judge_checkpoints`,
`20261115_0001_score_promotions`,
`20261113_0001_call_metrics` or `20261202_0001_query_indexes` or one of `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. Run:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-scoring-latency-census-read <sha>
```

Scorer HTTP counts include all stored calls by purpose. Only `steps_cards`
calls with dimension `review` form the `steps_cards_review` group in
`scorer_call` and `scorer_run`. Each run with a review contributes its review
count to that distribution. `over_one_call` counts runs with multiple reviews.
The `steps_cards` distribution and `over_four_calls` count writers only.
Replies that name no model appear only in `steps_judge_call` logs because
`_record_calls` skips them. Feedback call counts include all purposes linked
to both the reply id and its session.

First-claim wait uses the earliest attempt 1 per job across all history, then
keeps claims inside the window. Eligibility is job creation time, as score
submission sets it. Retry wait cannot be recovered after claims replace the
timestamps; `queue_wait_retry_unavailable` counts those attempts. Pending age
uses `coalesce(next_attempt_at, created_at)`, as `AIW/JobQueue/OldestPendingAge`
does. Attempts use `started_at` as creation time.

Each census captures its own last-30-day window in UTC under forced RLS.
NOTICE prefixes match the filename without `.sql`. Lines report window bounds,
then `tenant=<tenant> section=<section> group=<group> metric=<metric> n=<count>`,
then the registered tenant count. At least five valid measurements add p50,
p90, p95 and max to three decimals. Times are milliseconds; throughput is
completion tokens per second. Missing measurements have `_missing` counts.
The SQL headers list JSON reads, index costs and fixed error behavior.
