# API Changelog: 2026-10-18

Later changes: see [changelog.md](changelog.md).

- `adaptive_flexibility_v3` requires `definition` and `subtitle` in debrief responses.
  Reads use the session arm's existing Adaptive Flexibility definition and the existing `FLUENCY_DIMENSIONS` subtitle.
  Stored scores and older feedback receipts need no migration or rescoring.
