# Retention and exports

Status: canonical | Last verified: 2026-12-03

[Raw-content retention](../apps/api/app/services/raw_content_retention.py) uses the
session's opt-in and retention policy:

- Embedded opted-in event bodies stay append-only; clearing referenced stores is not a promise to rewrite events. Whole-session deletion is a separate operation. Dictation does not add a participant-facing withdrawal endpoint.

Research exports:

- Derived exports keep their separate loader and privacy contract.

Research export schema versions (current: 1.11):

- 1.2: retained attribution reasons in raw session content, original tip kinds in the score's tip-check ledger, and the pending Adaptive Flexibility shadow state.
- 1.3: `self_assessment_responses` with event identifiers, attempt index, rating, comment, and timestamp (L308).
- 1.4: the Adaptive Flexibility level, level status, explanation, and `adaptive_labels`, the code label of each Task-1-missed move (L317).
- 1.5: `submit_source` in raw sessions, raw submissions, and derived participant context.
- 1.6: never shipped; no released export carries it.
