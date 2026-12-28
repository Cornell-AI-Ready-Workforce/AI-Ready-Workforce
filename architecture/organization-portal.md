# Organization portal (WS23)

Status: canonical | Last verified: 2026-12-28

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

- Production provisioning requires `AIW_API_BASE_URL` and `AIW_OPERATOR_TOKEN` (`UV_NO_SYNC=1` in a provisioned environment). Run `make create-scenario-library` once.
- `make import-authored-assessment MANIFEST=<path> AVAILABLE_TO=all|<org-slug>` registers a draft with its materials and scoring unit. The folder name sets the slug unless `SLUG` overrides it. Use an organization slug for a customized scenario.
- After human review of the draft and publication template, `make publish-authored-assessment FAMILY=<scenario-id> MANIFEST=<path>` publishes only if the local content matches the current draft. The bundle API checks the revision before applying the publication template.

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

For steps scenarios the operator catalogue reads skills from the scoring unit.
An omitted dimension list means all four skills. A draft with no unit lists none.
Adaptive Flexibility is a label on two-task scenarios. It has no numeric score.

The employer dashboard counts a completed person once per task with a current
score and once in the paired count when both tasks have scores. Each skill
uses its own observed values. Overall means and changes require all four
skills per task. A one-skill score contributes to its skill and the people
count only. When a single scenario has no scores in the selected range,
the dashboard uses its assigned scoring unit to list the skills. A subset
has no overall score columns in the weekly table. The dashboard omits
Deliverable Quality and its bands.
Mixed scenarios hide scores. Groups below five retain counts and hide
statistics. Weekly results also suppress complements that reveal a small group.
Differencing across overlapping 7/30/90-day ranges remains an owner question.

Portal server loaders live in `apps/app/lib/aiw/org-portal-loaders.ts`; their
result types are aliases in `lib/aiw/types.ts` of the generated OpenAPI schemas.
Operator tokens stay in platform-origin sessionStorage and are never serialized
into page URLs. Client pages use explicit
`/api/operator/organizations/<id>/portal-view/{staff,dashboard}` routes and
browser-side operator fetchers; no server loader accepts an operator token.
Mutation/download routes are explicit BFF paths below
`/api/operator/organizations/<id>/{scenarios,employee-uploads}`.

## Development seeds and cleanup

All seed imports require `production: false` from `GET /v1/meta/version`
before writing to the library. Seeds that assign a scenario also verify the
target organization's admin session. Smoke scripts import a separate
`smoke-<folder>-<digest>` scenario for each organization and folder content. It is
restricted to that organization, and smoke never pushes a new version of it.
An ordinary seed of a folder directly under `examples/assessments/mint-manifests`
has the name `seed-<folder>`. A seed of any other folder has the name
`seed-local-<SHA-256 of its path>`: the path from the repository root for a
folder in the checkout, the absolute path for a folder outside it. The path is
the identity, so a moved folder, or an example folder read from another
checkout, gets a new scenario. The old scenario and its assignment stay until
an operator removes them.
Internal testing checks the local database target and API before bootstrap
and verifies the admin session before writing fixture records.

Local seeders lock assignment changes by API origin and scenario ID across
checkouts. The lock treats `localhost`, `127.0.0.1` and `::1` as the same host
on the same port. Seeders verify the active assignment ID and revision and
require an active run. The lock does not coordinate other machines or manual
operator changes. The seeder sends the assignment ID with the
removal, so the API refuses it with 409 if another assignment replaced the pin.

The cleanup endpoint and CLI keep AIW Demo and the scenario library. Both refuse
cleanup if a restricted scenario references an organization selected for removal.
The runtime and owner URLs must identify the same loopback database. Accepted
targets are the demo database `aiw_demo` on port 5433, QA database `aiw` on port
55433, and ephemeral pytest databases on any explicit loopback port. Private
pytest servers use random ports.

## Organization status

Suspended and archived organizations refuse staff sign-in and new employee-link
starts. Candidates who already started can continue.

## Platform tryout (L604)

On the shared app host, the proxy rewrites `/tryout` to `/tryout/library`.
This request creates no visitor, participant or session. Each visit to a
configured `/tryout/<key>` link creates a fresh visitor ID. The app posts the
ID and key to `/v1/assessment-open-entry` and returns a 303 to the start URL.
An unknown or unconfigured key redirects to `/tryout/unavailable` with a reason.

On an organization host, `/tryout` still enters the organization's open run
directly. The proxy strips the incoming `x-aiw-org-slug` header and derives the
slug from the host. The server sends `org_slug` in the open-entry request body.
The API rejects a request containing both an organization slug and a key with 422.

The API resolves keyed entries only in the organization configured by
`AIW_OPEN_ENTRY_ORG_SLUG` (Tryout, slug `tryout`). The `recovery-day` key and
the shared API default use `organizations.open_entry_run_id`. Each practice
key matches its library slug. The nullable `scenario_assignments.tryout_key`
is unique per tenant among active assignments. The assignment's composite
foreign key keeps the run in that tenant. A missing practice mapping returns 503.

| Operator API | CLI | Effect |
|---|---|---|
| `GET /v1/operator/tryout/entries` | `aiw_ops tryout list` | Lists configured entries with active assignments. |
| `GET /v1/operator/tryout` | `aiw_ops tryout show` | Reads the shared default. |
| `POST /v1/operator/tryout` | `aiw_ops tryout set <scenario> --key <key>` | Sets the selected entry. Omitting the key selects `recovery-day`. |
| `DELETE /v1/operator/tryout/entries/{key}` | `aiw_ops tryout remove <key>` | Clears the mapping and keeps the assignment and run. |

Both writes take the organization lock and record an operator audit event.
Setting and clearing the default both record `organization_entry_replace`.
Use `--dry-run` to preview a change and `--yes` to apply it.
