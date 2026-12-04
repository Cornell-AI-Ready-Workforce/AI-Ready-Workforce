# Document looks

Status: canonical | Last verified: 2026-12-03

`flow_config.look` supplies scenario colors, an optional font family and an
optional house style. It does
not change content, format validation, text projections or scoring. File profiles
remain a separate drawing contract ([workspace-formats.md](workspace-formats.md)).

## House style

The house style keeps the platform's type sizes, spacing and soft grid lines
(owner pick: style B). It draws on source documents (document profile,
source frame), on document Outputs (L624, owner pick A: same as source files)
and on source workbooks and csv files (spreadsheet profile):

## Frozen session values

The snapshot reader does not mutate an existing snapshot or emit the retired
name. Older frozen snapshots retain their alias and resolve it at read time.
The alias is not an authoring option or a named-accent registry.

## Frontend

Backend and frontend changes ship together. A frontend from before this change
cannot read `brief.look`.
