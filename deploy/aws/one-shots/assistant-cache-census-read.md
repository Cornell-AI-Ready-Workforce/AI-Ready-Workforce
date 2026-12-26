# Assistant cache census read

Requires `20261113_0001_call_metrics` or `20261202_0001_query_indexes` and `20261209_0001_job_status_checks`, `20261209_0002_job_attempt_rules`, `20261209_0003_dispatch_summary`, `20261217_0001_tryout_keys`, `20261218_0001_result_per_run` and `20261225_0001_queue_indexes`. Read only; ends in `ROLLBACK`.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-assistant-cache-census-read <sha>
```

Rows must belong to the bound tenant, have agent `assistant`, purpose
`candidate_workspace_assistant_turn`, and a record time in the half-open last
30 days. Non-NULL `first_chunk_ms` identifies an observed streamed call. The
code always streams this purpose; the schema has no deployment timestamp.
Rows also need session id, turn id, nonnegative step index and latency.
These requirements exclude old or unlinked rows without treating missing
usage as zero. No response body is read.

Every line starts `assistant-cache-census-read:` and has this form. Percentiles
appear only when at least five valid values exist:

```text
tenant=<tenant> section=<section> group=<group> metric=<metric> n=<count> [p50=<value> p90=<value> p95=<value> max=<value>]
```

| Section | Groups | Metrics |
| --- | --- | --- |
| selection | `all` | `cohort_calls`, `included_calls`, `excluded_unobserved`, `excluded_linkage`, `params_invalid`, `mutation_result_invalid`, `window_days` |
| q0_model | `model_id_served__<model>` and `upstream_model__<model>` | `calls` |
| q0_role | `system`, `user`, `missing`, `other` | `calls` |
| q1 | `<step>__<gap>` | `calls`, `cache_null`, `cache_zero`, `cache_above_zero`, `cache_other`, `cached_tokens`, `cached_tokens_missing` |
| q2_hit_size | numeric cached-token bucket below | `calls` |
| q2_ratio | `step_later` | `cached_to_previous_prompt`, `cached_to_previous_prompt_missing` |
| q3 | `<previous-effect>__<gap>` | `calls`, `cache_null`, `cache_zero`, `cache_above_zero`, `cache_other` |
| registry | `all`, with `tenant=all` | `registered_tenants` |

`window_days` is 30. Other `selection` values are row counts. `cohort_calls`
equals included plus the two exclusion counts. Request JSON failures are
counted within included calls and affect Q0 role only.
`mutation_result_invalid` counts invalid completed edit/write result documents
in the tenant's window, including receipts not linked to a selected call.

Q0 reads only `request_params.prompt_messages[0].role`. The audit's `messages`
key is not stored: the recorder writes `prompt_messages`. Under current prompt
assembly, `system` indicates generic_v3 and `user` indicates legacy. Missing,
invalid or unrecognized role data must not be used to infer a persona.
Model ids print only when they match `^[A-Za-z0-9._/:-]{1,80}$` under C collation;
otherwise they print `other`. No model name comes from request text.

Q1 steps are `step_0` and `step_later`. A gap uses
`(created_at - latency_ms * interval '1 millisecond') - previous.created_at`.
The previous record is any assistant-purpose call in the same session inside
the window, including a record without new metrics. Records order by completion
time then internal call id. This subtraction estimates send time; it is not a
stored wire timestamp and includes retry time in the recorded latency.

Gap groups, in seconds, are `negative`, `lt15` [0,15), `15_30` [15,30),
`30_60` [30,60), `60_120` [60,120), `120_300` [120,300), `300_600` [300,600),
`600_1800` [600,1800], `gt1800` (>1800), and `no_previous`.
Negative gaps can reflect overlapping calls. No predecessor outside the
30-day window is fetched; `no_previous` does not mean the session never called
before. Exactly 30 minutes belongs to `600_1800`.

`cache_null` is unreported, `cache_zero` is reported zero, and `cache_above_zero`
is reported positive usage. `cache_other` counts negative stored values.
The reported-positive share is the exact fraction `cache_above_zero / calls`.
The read prints this numerator and denominator rather than adding a rate field
to the NOTICE contract. Nulls are never asserted to be misses. `cached_tokens`
percentiles include reported zeros and positives; missing/negative values
increment `cached_tokens_missing`.

Q2 first-call hit buckets are `1_4095`, `4096_5999`, `6000_7999`, `8000_11999`,
`12000_15999`, `16000_23999`, `24000_plus`. They include step-0 positive values
only. Later-call ratios divide cached tokens by the immediately preceding
step's prompt tokens in the same session and turn. For duplicate records of
a step, the latest completion (then call id) supplies its prompt count.
Missing/nonpositive denominators and unreported/negative cache values produce
missing ratios, never invented zeros.

Q3 groups the preceding distinct turn by its first recorded completion in the
window. Its effects are:

- `applied_mutation`: at least one completed edit/write result has `status: "applied"`.
  Applied takes precedence if the same turn also contains failed attempts.
- `only_failed_mutation`: mutations exist, and every one is terminal-failed or
  a completed recovered error with `ok: false`.
- `no_mutation`: no edit/write receipt exists in the window for that turn.
- `no_previous`: no preceding turn is visible.
- `other`: the previous turn lacks step 0, or it has only non-applied mutations
  that include a requested, invalid or unknown result.

Staged-output writes have the same applied receipt; there is no pending or
staged edit/write result shape. Only `status` and `ok` are read from results.
Compare reported-positive shares within the same gap group.

The reads keep unknown cache usage distinct and do not establish cache expiry,
provider match granularity, proxy behavior or the production deployment time.
The audit's controlled model-call probe Q4 is outside this read.

Indexes: the call scan can use its tenant index/prefix, but no tenant/time index
exists. Only scalar metadata enters session/turn sorts. Request payload filters
repeat the tenant, time, purpose, agent, observation and linkage predicates.
Call primary keys can serve the join; actual plan choices are unverified.
Included JSON is validated and converted once; only the first role survives.
Each validation/conversion parses the whole document, including unrelated
content. Q3 tools can use their tenant index prefix with time and edit/write
predicates. Failed/requested results are not parsed. Grouped joins avoid a
correlated scan for each call.

Registered tenants are bound under forced RLS. Non-printable tenant ids become
`unprintable`. A null escape anywhere in request JSON is counted as
`params_invalid`; the same guard counts invalid mutation results separately.
No JSON operation runs on an unvalidated `json` document.
Only roles, safe model ids, counts, numeric buckets and percentiles are printed.

Guard refusal uses `ACR01` and names the required revision. Missing schema has
a fixed `required schema missing` message (`ACR02` for the explicit column
check). Other failures print only `failed SQLSTATE <code>`; cancellation uses
`57014`. Discard every NOTICE from a failed run. No row changes commit.
