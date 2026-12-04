# Organization portal (WS23)

Status: canonical | Last verified: 2026-12-03

Roles and features:

- `org_admin` and `org_staff` have Dashboard and Team access; only `org_admin` can manage teammates. They do not inherit legacy authoring rights.

Proxy 404 responses rewrite to the unmatched `/__aiw/not-found` path, which renders
the root `app/not-found.tsx` with HTTP 404. The rewritten request carries
`x-aiw-org-slug` only after a successful organization lookup. A rejected staff
cookie with no supported sign-in destination clears this header before rewriting.
Unavailable lookups and staff sessions return generic HTML with HTTP 503,
`Cache-Control: no-store`, and `Retry-After: 60`. Specific cause codes appear only
in server logs.
Session host mismatches return uncached HTML with HTTP 403 and the host's staff
sign-in destination when available.

BFF rules:

- Setup and employee-link page loaders forward the client IP with the same trusted-hop parsing as the BFF.
- The BFF reads the staff JWT from the Cookie header without wrapping the incoming NextRequest or consuming its mutation body.

Frontend routes:

- Internal setup uses API scripts or the operator portal. Development platform roots open `/operator`.

Concurrent launch claims return the winning session. A losing or failed seeded
session becomes `void`: its append-only events and their FK parents remain,
and candidate access is denied. Workspace seeding commits artifact and deliverable
events before the participant claim, so a later seed failure or claim race cannot
delete their session FK parent. The same void cleanup runs before and after
seeding. Runtime roles do not delete event history.

Scenario library:

- Production provisioning, with `AIW_API_BASE_URL` and `AIW_OPERATOR_TOKEN` exported (and `UV_NO_SYNC=1` in a provisioned environment): `make create-scenario-library`; `make import-authored-assessment MANIFEST=<path>`; human review of the materials and publication template; `make publish-family FAMILY=<family-id> MANIFEST=<path>`; `make register-scenario FAMILY=<family-id> SLUG=<manifest-folder> AVAILABLE_TO=all|<org-slug>`. `AVAILABLE_TO=<org-slug>` marks a customized scenario.

Assignment:

- Adoption only records provenance. Dedicated-tenant adoption is permanent through the product: removal still refuses non-shared tenants.
- Calibration sample selection uses the run's current family. Research runs must remain pinned to avoid missing historical copies.

The first organization-routed Tryout release requires this order. The Tryout organization and entry must exist before the API roll.

Steps 1–5 use the `aiw_ops` CLI from a separate checkout of the API commit that production runs
before the roll, so that the CLI matches the old API. Create that checkout before step 1.
Use the reviewed release checkout from step 6.

1. Before the roll, push Recovery Day revision 2 with that pinned CLI. Nothing is assigned yet.
2. From the pinned checkout, run `uv run python apps/api/scripts/aiw_ops.py --env prod call create-org -f name=Tryout -f slug=tryout -f 'allowed_email_domain=cornell.edu'`. The old API creates the organization as shared.
3. With that CLI, run `aiw_ops assign tryout recovery-day-v3 --feedback ai_feedback_chat`. The old API creates a pinned assignment.
4. Read `get-org-entry`, then `replace-org-entry` with that run as `open_entry_run_id`. Preserve the other three values.
5. Preview as employee on the Tryout organization. Confirm two tasks and no letterhead lines.
6. Apply [assignment-modes.sql](../deploy/aws/one-shots/assignment-modes.sql) with `deploy/aws/release_fast_lane.sh schema-one-shot-assignment-modes <release-sha>`, then roll API and worker, then app. Declare both retired entry-setting drops as described in [the rollout notes](../deploy/aws/one-shots/assignment-modes.md#tryout-rollout).
7. With the new CLI, run `aiw_ops unassign tryout recovery-day-v3`, then `aiw_ops tryout set recovery-day-v3 --yes`. Same-version reassignment keeps the run and entry.

Use the pinned production checkout before the roll: the new CLI sends `mode`, which the old API rejects.
The API must roll before the app because the new BFF requires the assignment's `mode` field.

Assignments, upload batches, and employee links:

- They use forced tenant RLS and composite tenant FKs. `scenario_id` on assignments and batches is a plain source identity snapshot, not a control-plane FK (migration `20260930_0003_scenario_refs`), so migration to an isolated tenant does not require library parents.
- Organization-row locks serialize assignment, removal, and upload; registration-row locks serialize availability changes with assignment.

The pure dashboard aggregator computes Task 1 and Task 2 means, the observed
share at 4+, and within-person Task 2 minus Task 1 changes:

- Differencing across overlapping 7/30/90-day ranges remains an owner question.

Portal server loaders live in `apps/app/lib/aiw/org-portal-loaders.ts`; their
result types are aliases in `lib/aiw/types.ts` of the generated OpenAPI schemas.
Operator tokens stay in platform-origin sessionStorage and are never serialized
into page URLs. Client pages use explicit
`/api/operator/organizations/<id>/portal-view/{staff,dashboard}` routes and
browser-side operator fetchers; no server loader accepts an operator token.
Mutation/download routes are explicit BFF paths below
`/api/operator/organizations/<id>/{scenarios,employee-uploads}`.

## Organization status

Platform tryout (L604):

- The confirmed organization is Tryout, slug `tryout`. It is created during the separately authorized production sequence.
