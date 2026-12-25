## Job lifecycle rules

Run on the reviewed release SHA before rolling API and worker:

1. [Census](job-session-census-read.md), `schema-one-shot-job-session-census-read`.
   Resolve any coverage gap and repair invalid statuses before installing checks.
   A nonzero duplicate-number or multiple-running-attempt count stops the attempt rules.
   Give the counts to the owner for a repair decision. Status installation and
   validation can still proceed when the status checks are clear.
   If `duplicate_attempt_numbers` is nonzero, optionally run the
   [duplicate attempt read](job-attempt-duplicates-read.md),
   `schema-one-shot-job-attempt-duplicates-read`, for the repair decision.
   The [duplicate attempt repair](job-attempt-duplicates-repair.md),
   `schema-one-shot-job-attempt-duplicates-repair`, renumbers them. Run it only
   with owner approval, after the read and before the first index build.
   Repeat both reads and confirm zero duplicate groups.
2. [Install status checks](job-status-checks.md), `schema-one-shot-job-status-checks`.
3. Validate, `schema-one-shot-job-status-validate`.
4. [Attempt rules](job-attempt-rules.md). Build with
   `schema-one-shot-job-attempt-index-number` and `schema-one-shot-job-attempt-index-running`,
   then use `schema-one-shot-job-attempt-rules` to confirm validity and advance the revision.
5. [Install and repair the dispatch summary](job-dispatch-summary-lock.md),
   `schema-one-shot-job-dispatch-summary-lock`. This one-shot requires
   `20261209_0002_job_attempt_rules`. It cannot run at the status revision even
   though the dispatch function does not use the indexes.
6. Roll API and worker. Acknowledge `job-dispatch-summary-lock.sql` when the rollout requires a schema acknowledgment.

The three runbooks list recovery and reverse steps. Restore the previous
dispatcher before reversing the trigger.
