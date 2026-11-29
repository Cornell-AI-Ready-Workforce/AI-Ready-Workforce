# LLM thought heading (`20261107_0001_thought_heading`)

Last verified: 2026-11-15

`llm-thought-heading.sql` requires `20261104_0001_hot_json_columns`. It adds the
nullable `llm_call_records.thought_heading` column (L530,
[model calls](../../../architecture/model-calls-and-telemetry.md)) and sets
`alembic_version` to `20261107_0001_thought_heading`. It runs one transaction
with a 5-second lock timeout and a 60-second statement timeout. Metadata only:
the brief ACCESS EXCLUSIVE lock scans no rows.

Apply it before the roll. The previous API and worker never read or write the
column.

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-llm-thought-heading <sha>
```

Through `deploy-staging.yml`, dispatch with `schema_ack=llm-thought-heading.sql`.
To roll back, roll the API and worker back first, then run the commented reverse.

