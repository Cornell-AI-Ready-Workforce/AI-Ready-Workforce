# Rubric write policies (`20261110_0001_rubric_writes`)

Last verified: 2026-11-10

`rubric-write-policies.sql` requires `20261107_0001_thought_heading`. It
changes the `rubrics` INSERT, UPDATE and DELETE policies: a write needs
`owner_tenant_id` equal to `app.current_tenant_id`
([identity and tenancy](../../../architecture/identity-and-tenancy.md)). The
SELECT policy does not change, so every tenant still reads global rubrics
(`owner_tenant_id` NULL). It sets `alembic_version` to
`20261110_0001_rubric_writes`. It runs one transaction with a 5-second lock
timeout and a 60-second statement timeout. Metadata only: the brief ACCESS
EXCLUSIVE lock on `rubrics` changes no row.

Before it changes the policies, the one-shot counts the global rubrics. The task
log line `schema-one-shot: NOTICE rubric-write-policies: <n> rubrics have owner_tenant_id NULL`
gives the count. A count above 0 alone does not stop the one-shot.

The one-shot then counts the task families that reference a global rubric, as
the family rubric or as an attempt rubric. Family activation (400
`activation_rubric_global`) and scenario push (409 `scenario_rubric_global`)
refuse such a family. When the count is above 0, the one-shot changes nothing
and the stage fails with the task log line
`schema-one-shot: FAIL (rubric-write-policies: <f> task families reference one of <n> rubrics with owner_tenant_id NULL; nothing changed)`.
Stop the release and bring both counts to the owner. Do not change rubric or
family rows to make the one-shot pass. The Alembic migration runs the same
guard, so an isolated data plane refuses in the same way. The guard finds
tenants through `organizations` and the bound migration tenant, so it does not
count a family whose tenant has no `organizations` row; after the change,
activation and push still refuse such a family.

The policies bind the previous and the new images the same way. Apply the
one-shot before the roll:

```sh
deploy/aws/release_fast_lane.sh schema-one-shot-rubric-write-policies <sha>
```

Through `deploy-staging.yml`, dispatch with `schema_ack=rubric-write-policies.sql`.

To roll back, run the commented reverse. It restores the baseline write
policies and changes no row. Either image runs on either policy set, so an image
rollback does not need the reverse.
After `job-idempotency.sql`, the reverse refuses on its version guard. Run the
reverse in `job-idempotency.sql` first; that reverse needs the API and worker on
images without the job idempotency change.
