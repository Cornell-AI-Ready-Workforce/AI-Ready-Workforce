# Organization portal (WS23)

Status: canonical | Last verified: 2026-11-24 (the Tryout release steps no longer name a private checkout path; one named scoring protocol: any stored protocol other than steps_v1, or none, is retired; L541: adoption and the tryout routes refuse a retired family; W8: the legacy member update takes the disable locks, last_org_admin check, auth_version bump and setup-link revocation, and refuses self-disable and disabling the last legacy admin; L599/L600/L604: assignment modes, adoption, library provenance and organization-routed tryout; L569, L574: a one-task family or run takes ai_feedback or ai_feedback_chat, feedback_arm_requires_two_tasks on assignment, run creation and arm updates; L570: dashboard scenario_task_count from the active assignment and employee rows; L572: bundle allow_single_attempt default false; L581: reassignment at a new library version makes a new copy and run; an employee upload refuses a family that launch would refuse, also when it skips every row; L550: a fixed self_reflection arm on a single-task scenario launches as ai_feedback; L541: reassignment checks the reused copy; L541: dashboard counts retired scores apart, assignment refuses a retired family; L539: dashboard scores from steps_v1 only; chat arm on steps_v1 families; scenario check, import dry run writes, revert of stored revisions)

Password portals are shared-tier only. Setup inspection/completion, sign-in, staff
management, employee uploads and links, and scenario assignment reject any
non-`shared` tier with 409 `isolated_tenant_unsupported` before writes, without
fallback or partial behavior. The server resolves the tier from the authoritative
registry after credential or operator verification and holds that registry tier
stable during writes.

Staff credentials and accounts:

- New organizations use password authentication and exact allowed-email domains. Credentials belong to memberships and use Argon2id (64 MiB, three passes, four lanes).
- Setup links contain 256-bit random tokens; only SHA-256 digests are stored. Links expire after seven days.
- Setup URLs require `AIW_APP_BASE_URL`: `app.<base>` becomes `<slug>.<base>`, `localhost` and `127.0.0.1` use `<slug>.localhost`, and `test` and `testserver` use `<slug>.test`, keeping protocol and port. A missing or unsupported origin fails with 503; there is no fallback host.
- Membership-first locks serialize setup consumption, reset, and disable.
- Password completion, disable, and every organization status change increment `auth_version`. Every staff JWT request, including SSO, resolves active identity, membership, current role, version, and organization status before tenant scope is installed. Authentication-store failures return 503.
- Self-disable returns 409 `cannot_disable_self`. Disabling the last active `org_admin` returns 409 `last_org_admin`, including on operator requests. Disable transactions lock the organization row for key share, then active admin memberships in ID order, then the target membership, so concurrent disables keep one active admin.
- The legacy member update (`PATCH /v1/team/members/{membership_id}`, legacy `admin` role) uses the same locks and the same `last_org_admin` check, and refuses to disable or demote the last active `org_admin`. A disable through it also increments `auth_version` and revokes open setup links. A re-enable sets only `is_active`; tokens and setup links from before the disable stay refused. After a re-enable the member's staff state is `active` when it has a password, and `expired` when it has no password, because the disable revoked its setup links. The update writes only role, active state, and `updated_at`. It refuses a disable of the caller's own membership with the staff-portal 409 `cannot_disable_self`. It also locks the active legacy `admin` memberships in ID order and refuses to disable the last one with 409 `last_org_admin`. A demotion of the last legacy `admin` is not refused.
- Unknown, disabled, and passwordless accounts verify a fixed dummy Argon2id hash with the same parameters. Each account lookup performs one verification.
- The development bootstrap token route creates missing staff memberships and identities, audits the mint, and signs within one transaction. It reuses an existing active membership only when the requested role matches, without changing identity or membership state. Role mismatches and disabled accounts return 409. The route rejects production requests even when the bootstrap flag is enabled; runtime guards also require the flag to be off in production.

Roles and features:

- `org_admin` and `org_staff` have Dashboard and Team access; only `org_admin` can manage teammates. They do not inherit legacy authoring rights.
- Operator organization staff counts match the staff endpoint: portal memberships with user records, including pending, expired, and disabled accounts, excluding legacy roles.
- Dev cleanup removes setup tokens before memberships, including when it prunes extra demo staff.
- Existing organizations keep their stored API feature configuration; new password organizations receive only `dashboard` and `team`. Hidden features return 404 from API dependencies, proxy checks, and server loaders.
- Legacy feature checks and session reads accept draft configurations so admins can restore active status. Portal sign-in, setup, and portal reads require active configuration.

Signed-out organization requests use the public organization lookup, memoized
per request, to select the sign-in route. Password organizations redirect to
`/sign-in`; unsupported SSO and platform employer requests return 404. Lookup
failures propagate without redirecting. The proxy uses the same destination
helper for rejected staff cookies and returns 503 if that lookup fails.

Proxy 404 responses rewrite to the unmatched `/__aiw/not-found` path, which renders
the root `app/not-found.tsx` with HTTP 404. The rewritten request carries
`x-aiw-org-slug` only after a successful organization lookup. A rejected staff
cookie with no supported sign-in destination clears this header before rewriting.
Unavailable lookups and staff sessions return generic HTML with HTTP 503,
`Cache-Control: no-store`, and `Retry-After: 60`. Specific cause codes appear only
in server logs.
Session host mismatches return uncached HTML with HTTP 403 and the host's staff
sign-in destination when available.

Configured platform hosts accept permanent aliases before host rejection
and organization lookup. `ops` and `operator` under the platform or organization
base domain redirect to the platform `/operator`, discarding path and query.
`www` under either domain and the bare organization base redirect to the platform,
preserving path and query. Redirects always use HTTPS and HTTP 308.
Alias matching uses the shared host normalization, including case, port, and
terminal DNS dot handling. Invalid alias configuration logs a fixed
`AIW_APP_BASE_DOMAIN` error code and leaves ordinary routing unchanged.
The canonical platform host never redirects to itself. Local hosts have no aliases
without `AIW_APP_BASE_DOMAIN`; the `/health` probe retains its routing bypass.

BFF rules:

- The BFF derives the organization assertion from Host and uses host-only staff cookies. Cookie-authenticated mutations require exact Origin equality.
- Auth responses contain session DTOs, never bearer tokens. Sign-out clears both cookies; the frontend must also clear its query cache.
- Sign-in shares the Redis limiter: 20 attempts per IP per minute and five failures per organization and hashed email per 15 minutes. Authentication denies access on limiter failure.
- Setup and employee-link page loaders forward the client IP with the same trusted-hop parsing as the BFF.
- Wrong-domain errors keep only the allowlisted `email_domain_mismatch` code and a fixed message. Staff-add conflicts keep `staff_exists` or `user_inactive`; disable conflicts keep `cannot_disable_self` or `last_org_admin` on organization and operator routes, with fixed messages.
- The BFF reads the staff JWT from the Cookie header without wrapping the incoming NextRequest or consuming its mutation body.

Frontend routes:

- Password organizations use the portal: `/sign-in`, `/setup/<token>`, `/dashboard`, `/team`, `/l/<token>`. `app/(employer)` denies unsupported hosts with 404.
- Internal setup uses API scripts or the operator portal. Development platform roots open `/operator`.
- Platform-host operator pages: `/operator` (organizations list and create), `/operator/organizations/<id>` (detail, staff, assigned scenarios, employee uploads), `/operator/organizations/<id>/research` (research exports), `/operator/organizations/<id>/view/{dashboard,team}` (read-only portal view), `/operator/scenarios` (library and scenario detail), and `/operator/usage`.
- Staff and operator sign-out use a full page load so pages kept mounted by Activity drop their data.

Operator portal views use explicit BFF APIs with the operator bearer, never a
tenant cookie. Reads install a temporary principal with actor `operator` and no
staff role, use read-only repeatable-read transactions, and restore the previous
context on all exits. Enter, read, denial, and exit are audited. Failed reads
with server errors record outcome `error`; authorization denials record
`denied`. Management mutations use separate operator routes.

Setup tokens have forced tenant RLS plus an exact-digest SELECT-only policy
(migration `20260930_0001_ws23_org_portal`). Tenant copies include membership
parents for the token FK; shared identities are the authentication authority.
Candidate exports omit membership credential fields.

Employee links:

- Employee-marked invitations support read-only, rate-limited inspection through `POST /v1/employee-links/inspect`. Inspection returns organization, expiry, and `org_portal_url` from `AIW_APP_BASE_URL`, without employee identity or a session mutation.
- Inspection and launch require the token's organization host and reject expired, revoked, closed-run, preview, or voided invitations.
- `/l/<token>/start` checks exact Origin, supplies the host assertion, and sets host-only assessment cookies. `/l/<token>` uses `loadEmployeeLinkContext` to render the organization-branded Start form without creating a session. Invalid links use the approved invalid state.

Concurrent launch claims return the winning session. A losing or failed seeded
session becomes `void`: its append-only events and their FK parents remain,
and candidate access is denied. Workspace seeding commits artifact and deliverable
events before the participant claim, so a later seed failure or claim race cannot
delete their session FK parent. The same void cleanup runs before and after
seeding. Runtime roles do not delete event history.

Scenario library:

- The library is one internal organization with `organizations.is_scenario_library=true`; a partial unique index permits at most one. Its slug is reserved from organization hosts, and public host/profile lookups return 404. Without it, catalog endpoints return an actionable 409.
- `make create-scenario-library` provisions it through an operator-authenticated API. `create-scenario-library` and `register-scenario` require `AIW_OPERATOR_TOKEN`; `import-authored-assessment` and `publish-family` accept it. With the token set, none of these commands calls `/v1/auth/token`.
- The `/v1/operator/scenario-library/*` authoring endpoints resolve the library from the registry, bind the operator principal to it, and reuse the authored generation, material approval, review, and publication gates. They audit success and denial on the operator chain; no staff token is minted and no client-supplied tenant is used. Job polling uses the same library scope. Only authored imports are supported; the app ships no private manifest.
- Production provisioning, with `AIW_API_BASE_URL` and `AIW_OPERATOR_TOKEN` exported (and `UV_NO_SYNC=1` in a provisioned environment): `make create-scenario-library`; `make import-authored-assessment MANIFEST=<path>`; human review of the materials and publication template; `make publish-family FAMILY=<family-id> MANIFEST=<path>`; `make register-scenario FAMILY=<family-id> SLUG=<manifest-folder> AVAILABLE_TO=all|<org-slug>`. `AVAILABLE_TO=<org-slug>` marks a customized scenario.

Scenario identity and registration:

- Scenario identity is the library task-family UUID. Publication comes only from that family's `status`, never a separate catalog flag.
- `POST /task-families/{id}/retire` moves a published library family's `template_lifecycle_status` to `archived` in one step, with a tenant audit row and the `scenario_library_retire` operator audit. The catalog reports it `retired`; organization options omit it, and assignment, including reassignment after removal, returns 409 `scenario_retired`. Assigned copies, their runs, uploads, and issued links do not change.
- `POST /task-families/{id}/preview-session` runs the staff preview in the library and mints its candidate token as a participant launch does, with the `candidate_session_token_minted` audit. The operator BFF writes the token only into the httpOnly assessment cookies and returns the start path; Preview as employee opens that path in a new tab on the platform host.
- The global `scenario_registrations` table binds a readable manifest-folder slug and either all-organization availability or one organization FK. Forced RLS allows only verified platform/operator actors to access it; staff, including library authors, cannot read it. The scenario detail side panel sends the same `PUT` as `make register-scenario` through the operator BFF. A slug that another family holds returns 409 `scenario_slug_taken`.
- Unregistered families stay visible to operators with `registered=false` and null registration fields, and cannot be assigned. Organization picker options filter availability before they return published/draft and already-assigned state. Restricted availability includes `organization_name` and `organization_slug`; each using-organization row includes `slug`, so catalog and detail views need no per-organization fetch.
- Dev organization cleanup includes the hidden library organization and deletes its global registrations before their family parents, in the cleanup transaction.
- `aiw_ops scenarios pull|push|import|revisions|revert|check` keep one library scenario in a local folder through the operator bundle routes. Each bundle material carries `file`, its POSIX path under the attempt folder. The `curation_sync` material reader skips hidden files and folders, where a path part starts with `.`. The server refuses a `file` with such a part. Thus a pull writes only paths that a push reads back. The folder holds `manifest.yaml`, `publish.yaml` for a published scenario, `materials/<attempt>/<file>` with a `<file>.metadata.yaml` that keeps the title as `path`, and the 0600 state file `.aiw-scenario.json` (scenario id, version, digest, API origin). Pull writes 0700 folders and 0600 files only after the staged folder reproduces the export digest. It writes into a new or empty folder, or over an unedited pull of the same scenario; hidden files such as `.DS_Store` do not count. It refuses a symbolic link as the folder, and it checks the folder again just before the swap. Push sends the state version as `expected_version`. It refuses a folder from another origin, or a state whose digest differs from the stored revision at that version. A 409 `stale_version` tells the operator to pull into a new folder. Import derives its `Idempotency-Key` from the slug and bundle digest. The import plan is a server dry run (`dry_run: true`): it runs every import check and the build, and creates no scenario, revision, idempotency record or success audit row. A refused dry run writes the same denied operator audit row as a refused push or revert, and API-key use is recorded as for any authenticated call. The import fingerprint leaves `dry_run` out, so the plan and the `--yes` import use one key; the plan's `replays` names the scenario when that key already imported the folder. `scenarios check DIR` runs `read_folder` and `build_scenario_content` of the checkout with no database, network or credentials. It exits 3 with the error code that the import returns. Only the dry run proves what the deployed server accepts. The folder YAML loader refuses a repeated key and names the file and the key. On import and push, the builder refuses unknown `flow_config` and attempt keys with 422 `bundle_invalid`; the shared `TaskFamilyFlowConfig` still ignores them, so stored families stay readable. A revert rebuilds the stored revision with `refuse_unknown_flow_keys=False`, because a revision stored before that check can hold such keys; every other check runs. Import, push and revert read the manifest `flow_config` as a new flow config, so an omitted `allow_single_attempt` is false (L572). Writes plan first and exit 4 without `--yes`; plans list diff paths, never material content. Push and revert plans name the target slug and name, read from the server.
- Bundle push and revert do not lock policy text (L491). Assigned copies stay frozen, and the stored revision history keeps the earlier text.

Assignment:

- The body accepts `mode: pinned|follow_latest`; omitted mode is pinned. Mode and arm are idempotency content.
- Pinned reassignment keeps L581. Follow-latest reassignment always reuses the latest removed run with the same arm.
- A push or revert creates a new immutable copy for each active shared-tier follow-latest assignment. It moves the assignment and run together.
- Run IDs, entry links, participants, sessions and old copies remain unchanged. Changed attempt keys refuse the whole push with `follow_latest_attempts_changed`.
- Dry runs list every affected organization, assignment, run and source version. A failed sync rolls back the library revision too.
- Push responses and dry runs list non-shared follow-latest assignments in `follow_latest_skipped`, with the tier and `organization_not_shared` reason.
- Task 1 uses the current run family. Later tasks use the Task 1 session family, including invitations issued before a push.
- `scenario_copies` retains each family's original assignment and library revision under forced tenant RLS. Removal does not erase provenance.
- `POST /v1/operator/organizations/{org}/scenarios/{scenario}/adopt` and `aiw_ops adopt` register equal existing content as pinned.
- Adoption refuses a library or organization family on a retired protocol with 409 `scoring_protocol_retired:<protocol>` before any write, also in a dry run (L541).
- Adoption accepts shared organizations, plus the local dedicated tenant identified by `is_local_dedicated_tenant`. Other dedicated and isolated-data tenants refuse.
- Adoption only records provenance. Dedicated-tenant adoption is permanent through the product: removal still refuses non-shared tenants.
- Adoption compares every attempt snapshot, mapping row identities to stable role tokens and excluding generation diagnostics. Identity-to-null equality applies only to `case.context_pack_id` and `pack.permissions.context_pack_id`. Content IDs remain compared. Simulation spec version repeats the family version and is excluded with it.
- Its authoring-history exclusions are exactly `/case/blueprint_validation/validated_at`, `/case/created_at`, `/case/updated_at`, `/pack/approved_at`, `/pack/created_at`, `/pack/updated_at`.
- Pack `approved_by` and `review_note` remain compared: raw research session exports preserve them within `instrument_snapshot`. CaseSpec has no equivalent fields.
- Adoption returns differing JSON paths without values. It changes no family, run, session or timestamp. Dry runs write nothing.
- `aiw_ops assign --mode` selects a mode; assignments list mode and source version. The portal UI remains unchanged.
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

- Assignment copies the published family, case, source packs, and rubrics into the recipient tenant. The shared `family_publication.validated_publication` gates recheck validity review, governance, provenance, flow configuration, and materials. Component IDs and references are remapped; generation-only context packs are not copied. The assignment records source UUID/version and its local family/run IDs. Later library edits cannot mutate the assigned instrument.
- Run creation reuses `create_assessment_run` in the same transaction, with active status, all configured attempts, no panel study, no oral defense, the requested arm, and `improvement_bonus=false`.
- The assign body takes `condition_assignment` (`fixed` by default, or `randomized`) and, for `fixed` only, `feedback_condition` (default `ai_feedback`), from the run-policy vocabulary. A family on a retired protocol returns 409 `scoring_protocol_retired:<protocol>` for every arm (L541). A one-task family takes fixed `ai_feedback` or `ai_feedback_chat` only; `self_reflection` and `randomized` return 409 `feedback_arm_requires_two_tasks` (L569, L574). `create_assessment_run` applies the same rule to the tasks the run selects, so a Task-1-only run of a two-task family is refused too. `update_assessment_run` applies it, before any write, only when the patch sets `feedback_condition` or `condition_assignment`. A single-attempt launch keeps `ai_feedback_chat` and freezes `ai_feedback` for any other arm (L550).
- The arm is part of the idempotency content. A reassignment that reuses a run needs that run's arm (409 `scenario_arm_changed`), so the arm never changes after links exist. Assigned scenario responses report the run's arm, with a null `feedback_condition` when randomized. Research run defaults do not change.
- There is no run calendar window; each participant link expires after 14 days. Task limits use `governance_policy.duration_minutes`, as assessment launch does; null means no timer and produces null catalog length.
- Removal timestamps the assignment and hides it from new uploads while keeping issued links. Reassignment at the source version of the latest removed assignment reuses its frozen copy/run and records a new assignment interval, keeping removal history and old idempotency keys. It first runs the retired-protocol and publication checks on the reused copy: 409 `scoring_protocol_retired:<protocol>` or `scenario_publication_invalid` (L541). For pinned mode, when the library version differs, reassignment makes a new copy and run with the requested arm, as a first assignment does; the old copy, run, sessions and issued links do not change (L581). The operator re-points the organization's open entry to the new run. Issued-link totals include earlier assignment intervals.

Assignments, upload batches, and employee links:

- They use forced tenant RLS and composite tenant FKs. `scenario_id` on assignments and batches is a plain source identity snapshot, not a control-plane FK (migration `20260930_0003_scenario_refs`), so migration to an isolated tenant does not require library parents.
- Organization-row locks serialize assignment, removal, and upload; registration-row locks serialize availability changes with assignment.
- Required idempotency keys return the original assignment/batch and reject different content. Unique tenant/email ownership makes the first successful batch win.
- Uploads accept UTF-8 headered or single-column headerless CSV, at most 1 MiB and 10,000 rows. Each batch persists `skipped_duplicate_count` and `skipped_other_domain_count`. Domain filtering precedes deduplication, so repeated other-domain addresses count only as other-domain skips. Retries and list rows return the stored split. Migration 0002 defines both counters. Databases using the earlier portal schema require rebuilding because the old total cannot reconstruct the split.
- Empty or header-only CSVs return 422; valid CSVs with only skipped rows keep zero-link batches.
- Batch, participants, links, and audit commit atomically. Intake locks the run and loads its family once, builds participants with the shared invitation defaults, and inserts participants and links in batches. A family that launch would refuse refuses the batch with 409 before any row or email, also when the upload skips every row: `scoring_protocol_retired:<protocol>`, then `scoring_unit_required`. Audit metadata contains IDs/counts, never emails or CSV content.
- HMAC tokens derive from tenant, batch, and participant IDs; downloads check the stored digest and never rotate or extend links. `links.csv` keeps accepted row order and uses private/no-store attachment responses. CSV URLs and inspect origins use `org_portal_url()` with the configured `AIW_APP_BASE_URL`.
- Scenario assignment/removal and CSV validation return stable `error_code` values. The portal BFF maps allowlisted 404/409/413/422 codes to fixed sanitized details and exposes `code`; unknown codes use the generic status response.
- Invalid CSV records include `row`, the 1-based data-record number excluding the optional header; a quoted multiline field counts as one record. Encoding and header errors omit `row`. The BFF passes only a positive safe integer `row` for `employee_csv_invalid`, keeps the fixed detail, and discards other upstream fields. Its own multipart size checks return `employee_csv_too_large`.

Dashboard:

- The population is exactly root employee-link invitations, excluding preview, revoked, and voided rows. Study, tryout, and manual participants are excluded.
- Entry is the first committed `created_at` of a server-authoritative, system/session-lifecycle `session_started` event across attempts. Completion requires every run-selected attempt submitted and uses the final submission timestamp.
- Only current, completed score runs joined to their own session/results contribute scores. Dimension scores convert to the display scale (`display_scores`). A retired current score (any protocol other than `steps_v1`) is left out of every score number (L541). The employee stays in the counts, time and daily status. The dashboard and its operator view return `retired_score_excluded_count`, the number of completed employees in the window whose score is retired. Delayed scoring updates the completion cohort without changing completion dates.
- Groups are `all` or `scn:<library-family-id>`; foreign or removed scenario filters return 404. An omitted filter selects the first uploaded active scenario, or the only/first assignment before uploads. A scenario group holds every assigned version of its library scenario; each invitation counts under its own run (L581).
- `scenario_task_count` is 1 or 2 when the active assignment and every employee row of the scenario filter have that task count. It is null for `all` and for mixed counts, so a version change never hides Task 2 data. At 1 the portal shows Task 1 only (L570, L576).
- All-employee views that span several scenarios return `mixed_scenarios` disclosure states and scenario names, with null score/dimension/weekly numbers. Counts, time, daily status, and filename-labelled batch splits remain.
- Organization list/detail DTOs include employee activity and assigned scenario counts/list with task count, length, and issued links.

The pure dashboard aggregator computes Task 1 and Task 2 means, the observed
share at 4+, and within-person Task 2 minus Task 1 changes:

- Each statistic uses its own eligible count and requires five observations and five completions.
- Shares at 4+ are rounded to whole percentages and remain fractional values in the API.
- Weeks keep task statistics and paired change with independent eligible counts. When a window statistic is visible, suppressed weeks must cover at least five eligible people in total. Otherwise more weeks are hidden, smallest visible first; if that cannot reach five, the window statistic is hidden. This applies separately to task means/shares, paired changes, and time summaries.
- Differencing across overlapping 7/30/90-day ranges remains an owner question.

Each dashboard dimension contains `task_1`, `task_2`, and `change`. The task fields use `OrgDashboardTaskStatistic`; `change` uses `OrgDashboardChangeStatistic`. `deliverable_quality_bands` contains `task_1` and `task_2` as `OrgDashboardBandStatistic`. Dashboard and weekly `score` use `OrgDashboardScore`.

Portal server loaders live in `apps/app/lib/aiw/org-portal-loaders.ts`; their
result types are aliases in `lib/aiw/types.ts` of the generated OpenAPI schemas.
Operator tokens stay in platform-origin sessionStorage and are never serialized
into page URLs. Client pages use explicit
`/api/operator/organizations/<id>/portal-view/{staff,dashboard}` routes and
browser-side operator fetchers; no server loader accepts an operator token.
Mutation/download routes are explicit BFF paths below
`/api/operator/organizations/<id>/{scenarios,employee-uploads}`.

## Organization status

- `organizations.status` is `active`, `suspended`, or `archived` (text, NOT NULL, default `active`, CHECK `ck_organizations_status`). Production applies migration `20261006_0001_org_status` (follows `20261004_0002_feedback_assistant`) with `deploy/aws/one-shots/organization-status.sql`.
- The operator-only `PATCH /v1/operator/organizations/{organization_id}` changes `name`, `allowed_email_domain`, and `status`. An omitted field keeps its value; null and an empty body return 422; the scenario library returns 404. It never changes the slug. A rename also renames the public profile when that profile still shows the old name.
- Each changed field appends one platform-operator audit row (`organization_rename`, `organization_email_domain_change`, `organization_activate`, `organization_suspend`, `organization_archive`) in the same transaction; a refused request appends `organization_update` with outcome `denied`. Rows carry the actor, action, outcome, and target only.
- Staff password sign-in and setup on a non-active organization return 403 `organization_suspended` or `organization_archived`. The SSO callback reads the same status before identity linking, just-in-time provisioning, and token issuance, and returns the same 403. Dev `login-as` and the bootstrap staff token refuse the same way; the bootstrap path checks under its organization-row lock, before it writes a user or membership.
- Employee-link inspect and launch return 409 with the same codes when the participant has no session; a participant with a session resumes. The launch rechecks the status in the transaction that claims the new session, under a share lock on the organization row that the edit locks for update, so a suspension committed after validation voids the new session and returns the same 409.
- The portal BFF keeps both codes on 403 and 409 with the fixed sentences `Organization is suspended` and `Organization is archived`; staff sign-in and setup show that sentence. A refused employee-link Start, and the employee-link landing page when its inspect returns 409 with either code, open the `/link-unavailable?reason=not_ready` page; any other 409 keeps the invalid-link state.
- Every status change bumps `auth_version` on each membership of the organization, so staff bearer tokens issued before a suspension or an archive are refused on their next request and stay refused after reactivation; staff sign in again. Staff claims are also refused while the organization is not active.
- Dev `login-as` rechecks the status under a share lock on the organization row that it holds through token issuance, so a suspension waits for the mint and then revokes it. SSO just-in-time provisioning reads the status before its own transactions; a token minted in that window is refused like any other, and the membership row it created stays.
- Synthetic staff tokens on the dedicated tier are refused while the organization is not active; they carry no version.
- `GET /v1/operator/organizations` omits archived organizations unless `include_archived=true`; `OperatorTenantRead` reports `organization_status`.

Platform tryout (L604):

- `AIW_OPEN_ENTRY_ORG_SLUG` names one shared organization. Its `open_entry_run_id` supplies the platform `/tryout` run.
- The confirmed organization is Tryout, slug `tryout`. It is created during the separately authorized production sequence.
- Missing organization, unset entry or a foreign run fails explicitly. No run or tenant environment fallback exists.
- `aiw_ops tryout set SCENARIO [--feedback ARM]` plans before writing. `--dry-run` returns the plan; `--yes` applies it.
- It creates a follow-latest assignment or reuses the active matching assignment, then updates that organization's open entry. The default arm is `ai_feedback_chat`.
- An existing pinned assignment or another arm refuses explicitly. Remove and reassign with the required mode and arm before retrying.
- `tryout set` runs the assignment family check on a reused assignment too. A family on a retired protocol returns 409 `scoring_protocol_retired:<protocol>` before the entry update and the audit rows, also in a dry run (L541).
- `aiw_ops tryout show` returns scenario, library version, run and arm. Later scenario switches require no deployment.
- `tryout show` returns 409 `scoring_protocol_retired:<protocol>` when the active assignment's family is on a retired protocol.
