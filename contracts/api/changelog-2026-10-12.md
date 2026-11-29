# API Changelog: 2026-10-12

Later changes: see [changelog-2026-10-13.md](changelog-2026-10-13.md).

- `MovesContentReference.version` accepts `moves_content_v1` and `moves_content_v2`; new content uses `moves_content_v2`.
  New instrument snapshots use `1.1`, and feedback bundles use `feedback_v2`.
  Versioned legacy readers derive the pilot labels without rewriting stored content, references, or issued exports.
  New and partially populated label records retain strict validation.
- `TaskFamilyFlowConfig` adds `deliverable_labels`, keyed by deliverable slot, and `primary_source_label`.
  Activation and launch require all three feedback labels for `generic_v3` or `moves_v1` families.
  Missing or blank labels return `feedback_label_required:<label>` through the existing validation error response.
- Authored feedback labels start with a lowercase character; an uppercase first letter returns `feedback_label_case:<key>` at activation and launch.
- Authored feedback labels contain no `{` or `}`; such a label returns `feedback_label_braces:<key>` at activation and launch.
