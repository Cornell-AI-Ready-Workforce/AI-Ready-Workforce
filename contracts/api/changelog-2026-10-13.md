# API Changelog: 2026-10-13

Later changes: see [changelog.md](changelog.md).

- `deliverable_roles` may map more than two slot keys, and several slot keys may share `primary` or `email`.
  Data-pack validation requires every candidate-visible deliverable slot of each attempt to be mapped, with exactly one primary and one email slot per attempt.
  A mapped slot that an attempt does not use is allowed; other mismatches return `flow_config_deliverable_roles_mismatch:<attempt>`.
  Slots that share a role must share one `deliverable_labels` value; different values return `feedback_label_conflict:<role>`.
