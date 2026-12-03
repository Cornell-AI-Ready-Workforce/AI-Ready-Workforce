# Recovery Day v3 scoring unit (no schema change)

Last verified: 2026-11-15

`recovery-day-unit-v3.sql` writes the Recovery Day v3 scoring unit into the Recovery Day family (L672, L679). It sets
`task_families.scoring_config` from `recovery_day_v1` to `recovery_day_v3`.
It also writes the v3 reference to `flow_config.scoring_binding` in the same UPDATE.
Only `scoring_binding.binding_sha256` changes in `flow_config`; its `id` and
`facts_sha256` stay the same. Other flow keys and family columns do not change.
A later activation of the family must send the v3 reference; the earlier one
refuses `scoring_binding_reference_mismatch`.
The unit has the label `recovery_day_v3` and unit_sha256
`27d3ba3d7b1ee38c96a4e68ba23dbadbe49e75b93cc519387ca8e75037d7b2a2`.

Launch copies the unit into the session snapshot. Sessions launched after the
commit score on the unit.

An API with the scoring unit rule refuses every new session, assignment and
publication of a family whose `scoring_config` is `{}`, with
`scoring_unit_required`. On such an image, the family launches only while it
holds the unit.

The unit literal is generated from `apps/api/scripts/build_recovery_day_unit.py`.
Do not edit it by hand. After an intended package change, the literal must
match the package bytes.

1. The live API and worker images must contain the `recovery_day_v3` pins
   and the `check_binding` rule for them. The swap then needs no roll.
2. Stop here until the owner has given the word for the swap. Then, just before
   step 3 and on the owner's word, run the read-only count:
   `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-open-pairs-read <sha>`.
   The image of `<sha>` must contain `recovery-day-open-pairs-read.sql`.
   The read accepts `20261111_0001_judge_checkpoints`,
   `20261115_0001_score_promotions`,
   `20261113_0001_call_metrics` or `20261202_0001_query_indexes`.
   Read the line `pairs_at_risk_launchable` in the task log. It counts the
   Task 1 sessions whose Task 2 can still launch. Go to step 3 when it is 0. If
   it is not 0, report the count to the owner and wait. The counts are valid
   only while the log shows `scoring_config recovery_day_v1 1`
   and `scoring_binding recovery_day_v1 1`. A Task 1
   launched between the count and step 3 is not in the count. A Task 2 launched
   on `recovery_day_v3` after its Task 1 launched on `recovery_day_v1` gets no
   Task 2 score, because its score job refuses `steps_task1_rubric_mismatch`.

3. Run
   `deploy/aws/release_fast_lane.sh schema-one-shot-recovery-day-unit-v3 <sha>`.
4. Find the `recovery-day-unit-v3` NOTICE line in the task log. It names the label,
   the unit_sha256, the byte count and the new binding_sha256.
5. Call `POST /v1/task-families/<recovery-day-family-id>/data-pack/validate`
   as a staff user of `<study-tenant-id>`. Expect `"valid": true`. If
   it refuses, stop and report the refusal. The unit has no revert one-shot.
6. After the first session launched after the commit is scored, run the
   read-only post-check in the file header. Expect 1 row: unit_scores 1 or
   more, label_after `recovery_day_v3` and `pins_equal` true. 0 rows means
   that the unit has no steps_v1 score yet.

One transaction runs the guards. A refusal names its guard and a count.

| Guard | Refuses when |
| --- | --- |
| a | The family is not on `steps_v1` with the study1 `scoring_binding` that the switch wrote. |
| b | `scoring_config` is not `recovery_day_v1`. |
| c | The sha256 of the literal bytes is not the expected unit_sha256. |
| d | Not exactly 1 family row updates. |
| e | The written row does not hold the exact v3 unit bytes and v3 binding reference. |
| f | A flow_config key other than scoring_binding changes. |

The unit has no revert one-shot: on an image with the scoring unit rule, a
family whose `scoring_config` is `{}` refuses every new session.
