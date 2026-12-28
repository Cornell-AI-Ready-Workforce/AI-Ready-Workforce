# Instruments and evidence

Status: canonical | Last verified: 2026-12-28

## Authoring and frozen instruments

Runtime stages must belong to the frozen flow. Candidate Workspace requires
assistant collaboration and rejects a switch to `assessment_no_ai`. Its
[assistant policy](../apps/api/app/policies/assistant_policy.yaml) blocks no
request: request blocking is retired, and the file holds no blocking setting
(L702). The generic_v3 assistant's
input holds no reviewer-only material (L57), so code does not read, rewrite, or
cut its output for banned phrases (L218); the legacy assistant paths keep their
leakage check.

People author every task variant, rubric and source material. No model writes assessment content.
`generate_from_authored_case` validates the authored content and mints the family. Fixture mode builds
a fixed demonstration family.

Curation edits generated/change-requested content. A published family is
updated through one activation request that carries the complete family
(authored content, flow, source packs, rubric binding):

- Launch reads the family, packs, and rubric in one consistent read (`REPEATABLE READ` on PostgreSQL). Updates never mutate a running session's frozen materials. Minting creates genuinely new families.

## Material formats

New families store their materials in the HTML formats (H34).
`flow_config.material_formats` records the choice for each family:

- No value: the family was created before H34. Its materials stay as authored,
  and reads return no value.

The [converter](../apps/api/app/content/material_conversion.py) is
deterministic. It maps each candidate-visible material:

- Data files (csv, json, workbook; H4), reviewer-only materials, the AI-use
  policy (verbatim, as in Form B), bodies already in an HTML format and other
  text files keep their bytes.
