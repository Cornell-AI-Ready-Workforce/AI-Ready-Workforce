# Cohort report

Status: canonical | Last verified: 2026-11-11 (moved from scoring-lifecycle.md; text unchanged).

`GET /v1/analytics/cohort-report` serves the employer cohort summary. Without
`run_id` it covers every non-preview session in the caller's tenant. With
`run_id` it covers only sessions launched from that run's participant rows, and
`invited` counts only that run's participants. A run outside the caller's
tenant returns 404. A group under five scored people is suppressed.

Guarantee: no sum or difference of published aggregates gives the scores or
bands of a population of 1 to 4 scored people. A population is the set of
people that unit, role, run and scope membership can single out. Per-value
counts (score buckets, bands) inside a published population of 5 or more are
published by design, even when a count is 1 to 4. Population sizes (funnel
stages, n) are not protected values.

A reader can add and subtract any published unit, role and all-units
aggregate, from the tenant-wide report and from every run report. The report
gives each scored person a signature per attribute: the published aggregates
that count that person. Bands count every scored person; a dimension counts the
people scored on it. Every person with one signature receives the same weight
in any combination, so each signature class must hold 0 or at least 5 people.
Every request computes the disclosure for all scopes from the whole tenant.
Candidate groups at the floor are added in a fixed order: runs oldest first,
then tenant-wide; in each scope units, then roles, then the total. A candidate
that would leave a class of 1 to 4 stays suppressed. The rows of an attempt
group must share one run; a group across runs is an integrity error (409).

The guarantee covers responses computed from the same data. A new score can
change what any report discloses, including an older run's report when the
score is in that run. Responses already downloaded cannot be withdrawn.

Deliverable Quality band counts (`strong`, `developing`, `focus`,
`not_yet_observed`) count each scored person once, from the final attempt's
current score. A `steps_v1` score has no band and counts as `not_yet_observed`.
A retired current score counts as no score (L541): the cohort report and both
dashboard views leave it out of every score number and band count, and the
disclosure check does not count it as a scored person. The cohort report carries the counts on each
reported unit and role group, and on the all-units total when the
combination rule above discloses it. The organization dashboard carries Task 1 and Task 2 counts in
`deliverable_quality_bands`, under the same five-observation, five-completion
rule as its task means, and `mixed_scenarios` with no counts when the group
spans scenarios. Above the floor every count is disclosed, including zero.

A session's cohort status reads score available ([score publication](scoring-lifecycle.md#score-publication)).

Implementation: [cohort report](../apps/api/app/services/cohort_report.py).
