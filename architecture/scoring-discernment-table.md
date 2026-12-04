# Discernment from a candidates table

Status: canonical | Last verified: 2026-12-03

## Items and level

`dis_8`, `dis_9`, `dis_10` and gate `dis_11` do not score on this engine. The issue evidence
(`dis_things`, `dis_final`) stays in the answer. `dis_13` keeps its draft 13 meaning, rule and
wording for every session scored on draft 13 or L630; `dis_14` is a separate id so that stored
cards and one export key never mix two meanings. The prompt text calls the hand-edit field
"item 13"; that label is prompt text.

## Recovery Day unit

The family swap (the one-shot `recovery-day-unit-v3.sql`, L679) writes the unit and
the v3 reference to `flow_config.scoring_binding` in one UPDATE. The reference keeps the id `study1`
and its `facts_sha256`; only `binding_sha256` changes. See [scoring](scoring.md).
