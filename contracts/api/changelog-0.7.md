# API Changelog: 0.7.0

Later changes: see [changelog.md](changelog.md).

## 0.7.0 - 2026-07-29
- Added hiring-staff-only `GET /v1/meta/email-readiness`. The no-send contract reports
  `unconfigured`, `degraded`, or `healthy` from local transport, webhook, and
  worker checks and includes the request correlation ID.
- Invite configuration failures now return the stable
  `email_delivery_unavailable` error contract. Email delivery and job
  projections no longer expose provider or backend exception text, and staff
  job status includes the originating request ID.
- Renamed the business-context pack field
  `first_hour_work_description` to `core_task_description` across create,
  update, response, generation, and authored-manifest contracts. This is a
  breaking pre-release rename with no legacy alias or dual-read path.
- Added the role-gated generator-conversation create, list, detail, turn, and
  summarize routes with deterministic required-slot questions, verbatim
  turn-owned paste capture, honest `derived_from_slot` pack-field provenance,
  and a 200-turn cap.
- Added the generator-conversation schema, now folded into baseline `20260811_0001`, with tenant-scoped generator conversations, the
  operation-scoped idempotency ledger, forced four-verb RLS, and the
  conversation-to-pack composite tenant foreign key.

- `POST /v1/business-context/packs/{pack_id}/draft-task-family` now accepts
  explicit `generation_mode: authored` plus inline authored briefs and rubric.
  Authored requests reject model controls, make no generation provider calls,
  and retain placeholder materials until the required curation step.

- `POST /v1/team/invites` now returns `409 pending_invite_exists` instead of
  silently rotating a non-expired pending invite; revoke-then-recreate and the
  existing send/resend endpoint remain the deliberate rotation paths.
- Replaced business-context `materials_hints` strings with required
  `{name, hint}` records so intake, generation, and curation share each
  material's explicit filename.
- Added rate-limited `POST /v1/team/invites/accept`. The public request accepts
  only the invite token and display name; the server resolves or creates the
  user from the invite-bound email and returns the validated organization slug,
  organization name, and display name.
- Added rate-limited `POST /v1/assessment-runs/{run_id}/send-invites`. It
  atomically queues invite deliveries for active, unlaunched participants with
  zero prior deliveries; retries skip all existing delivery states without
  rotating links, and every participant result includes its label and email.
- Removed `POST /v1/dev/invites/accept` and its caller-selected `user_id`
  request contract after the production team-invite acceptance route replaced
  it.

- Session creation now freezes the complete resolved assessment instrument;
  runtime workspace and scoring paths no longer rebuild from mutable authoring
  rows. Task families now own explicit `flow_config` attempt declarations.
- Removed `rubric_key` and the rubric resolver; score provenance uses exact
  rubric row identity, version, and owner.
- Added rate-limited `POST /v1/auth/candidate-session-token`. The endpoint
  verifies the JDA launch-token HMAC, derives candidate/session identity from
  the participant row, and issues a candidate JWT without bootstrap auth.
- JDA launch and candidate-token exchange now share the same per-IP rate limit.
- Production boot now requires `AIW_SESSION_EXECUTOR_BACKEND=disabled`.
- Added run closure, participant revocation, and Resend-backed invite delivery.
  Revoked sessions become terminal `void` records and are excluded from
  candidate access, review work, operational reports, and pilot
  dashboard/export scoring counts. Pseudonymous global analytics retains the
  historical fact that a score completed; it is not an eligible-session count.
- Candidate submit now idempotently enqueues the one frozen live-score job.
- JDA candidate feedback paths now point to `/session/{id}/feedback`.

- Bumped the employer export schema to `2.0.0`: removed model confidence from CSV and
  Tableau fields, and sanitized the JSON member through the public report contract.

- Synchronized the published contract with previously shipped runtime additions:
  - Added `GET /v1/sessions/{session_id}/workspace/artifacts/{artifact_id}` for candidate-visible workspace artifact detail.
  - Added the `tryout_type` query parameter and response field to the JDA calibration sample status contract.
  - Added `ReportSummary.overall_score` and `ReportSummary.dimensions[]` with the `ReportSummaryDimension` schema.

- Added paid-panel (Prolific) completion-code contract (#144):
  - `JdaTryoutRunCreateRequest.panel_study` (optional, default `false`) and `JdaTryoutRun.panel_study` — per-run opt-in for paid-panel studies.
  - `JdaTryoutDebrief.completion_code` (nullable) — deterministic server-derived code (`AIW-XXXX-XXXX`), present only for panel-study runs and only once the session is scored; `null` for standard runs.

- Added generic assessment-template contract endpoints:
  - `GET /v1/assessment-templates`
  - `GET /v1/assessment-templates/{template_id}`
  - `POST /v1/assessment-templates/{template_id}/harness/validate`
- Added platform foundation schemas:
  - `RoleWorkModel`
  - `AssessmentTemplate`
  - `AssessmentCase`
  - `WidgetSpec`
  - `AssessmentHarness`
  - `EvidenceEvent`
- Added the first governed template contract: mid-level Data Analyst Retention Drop Investigation with built-in-AI-only policy and harness checks.
- Added an opt-in internal Codex CLI provider adapter for eval/smoke workflows:
  - `AIW_MODEL_PROVIDER=codex_cli`
  - `AIW_CODEX_CLI_ENABLED=true`
  - read-only, ephemeral `codex exec` invocation with explicit no-approval policy
- Added local runtime-role provisioning for split migration/runtime Postgres roles:
  - `make provision-runtime-role`
  - `apps/api/scripts/provision_runtime_role.py`
- Added public student practice API surface:
  - `GET /v1/practice/catalog`
  - `GET /v1/practice/catalog/{catalog_id}`
  - `POST /v1/practice/catalog/{catalog_id}/launch`
  - `GET /v1/practice/sessions/{session_id}/debrief`
- Added typed public practice contracts:
  - `PracticeCatalogItem`
  - `PracticeCatalogListResponse`
  - `PracticeLaunchRequest`
  - `PracticeLaunchResponse`
  - `PracticeDebrief`
- Practice catalog metadata now supports student-library filters and drill discovery:
  - `role_track`
  - `topics`
  - `stage`
  - `competencies`
  - `difficulty`
  - `estimated_minutes`
  - `teaser`
  - `workspace_modes`
  - `source_kind`
- Added dedicated public-practice tenant configuration:
  - `AIW_PUBLIC_PRACTICE_TENANT_ID` via `public_practice_tenant_id`
- Practice launches now create real sessions under the public-practice tenant with explicit learner-safe policy flags:
  - `public_practice`
  - `practice_catalog_id`
  - `practice_role_track`
  - `practice_topics`
  - `practice_stage`
  - `practice_competencies`
- Practice mode semantics changed from unscored to privately evaluated for learning:
  - student debriefs expose strengths, focus areas, next drills, AI-collaboration feedback, competency outcomes, and evidence fragments
  - reviewer/admin report endpoints remain protected and are not reused for the student-facing debrief flow
- Added frontend student practice routes in the Next app:
  - `/practice`
  - `/practice/sessions/{sessionId}/debrief`

## 0.6.0 and earlier

See [changelog-0.6-and-earlier.md](changelog-0.6-and-earlier.md).
