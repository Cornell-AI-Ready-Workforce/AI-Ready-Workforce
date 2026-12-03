# Architecture

Status: canonical | Last verified: 2026-12-02 (entry plan selection and heap visibility; query indexes for session entry times and the job list; literal partial-index predicates; batched team and staff lists; the Recovery Day pack is the tracked worked example and the QA seeding default; L708: assistant Stop signal through Valkey; narrow workspace progress read; L673-L675: score switch topic indexed; L664-L672: Discernment candidates table topic indexed; L618 Track 4b: judged unit item topic; L618: library push topic indexed; cohort report, score publication and retired protocol topic docs split from scoring lifecycle; score publication named in the scoring lifecycle row; W4 item 24: scoring steps versions 2 to 5 and the panel comparison tools removed; W4 item 7: import contracts hold apps/api to engine_api and the scoring package off app; W4 item 23: an import contract keeps the scoring lab modules out of the engine_api closure; L616: progress validators have no grace expiry; score-wait retries on feedback and reflection; scoring topic index split into units, lifecycle and live steps; L537: scoring topic row names scenario scoring units; L539: moves and legacy scorer code removed, topic index rows updated; workspace format registry; source_html_v1 core topic doc; source_html_v1 wiring; output_html_v1 topic doc and wiring; hot JSON columns)

## System overview

AI-Ready Workforce uses a Next.js frontend, a FastAPI API, PostgreSQL, and durable
background workers. Task families supply data to a shared assessment runtime.
A session freezes its instrument, records ordered evidence, and produces
versioned scores and reports.

```mermaid
flowchart LR
    Browser[Candidate and staff browsers] --> Web[Next.js]
    Web --> API[FastAPI /v1]
    API --> DB[(PostgreSQL)]
    Worker[Durable workers] <--> DB
    API --> Provider[Scoped model provider]
    Worker --> Provider
    API --> Executor[Isolated session executor]
    Worker --> Storage[Artifact and export storage]
    Worker --> Email[Email provider]
```

[spec.md](spec.md) owns product requirements and scoring rules.
[DESIGN.md](DESIGN.md) owns visual and interaction contracts.
[README.md](README.md) owns local setup and development commands. This document
describes repository behavior, not the health or release state of a deployment.

The database router caches only tenant isolation tiers, for 30 seconds in each process.
A configuration write invalidates the cache of its own process; other processes refresh within the TTL.
A tier cutover requires stopped candidate traffic and worker jobs; the migration tool enforces a cache drain before it reports success.

Workspace progress, conversation, artifact, assessment debrief, scoring-job, and
self-assessment polls support private conditional GETs.
[polling.py](apps/api/app/api/polling.py) owns the validator inputs;
[test_workspace_polling.py](apps/api/tests/test_workspace_polling.py) and
[test_post_submit_polling.py](apps/api/tests/test_post_submit_polling.py) pin them:

- Strong ETags combine tenant, principal, route, build, and the PostgreSQL row versions of every input row, without loading response bodies. PostgreSQL hashes each table's row versions before it returns fixed-size digests. Retention purges and in-place updates to projection inputs, such as tool invocations, invalidate validators without a new event.
- Authorization precedes every conditional response. An unchanged authorized read returns a bodyless 304; wildcard validators take the ordinary read path.
- Workspace conditional reads authorize with session identity, status, and policy. Unchanged reads skip snapshot validation; body reads retain it. Revocation and freeze guards still run.
- Progress validators bind the timebox state and the expiry times of minute, tour-cap, and interrupted-freeze transitions. An unexpired progress ETag returns 304 before events load. An expired validator runs the clock and lazy-finalization rules first. An expired session with mutable status gets an immediately expired validator, so every poll retries finalization until the status changes.
- Post-submit validators cover sessions, selected participant fields, and session events, including self-assessment saves. Scoring-job and debrief validators also cover report, score-result, score-run, assessment-run, and scoring-job rows. Scoring-job validators cover publication after completion, preferred-job selection, and changes to older preferred jobs referenced by pending reflection snapshots. Debrief validators also cover workspace messages, summary jobs, organization completion settings, and configured survey exits.
- Organization completion settings come from the shared registry through `org_study_completion`. Shared-tier polls reuse their database session for this read; isolated-data polls use a separate shared-registry session.
- Debrief reads without a report skip version aggregation and use the ordinary readiness path without an ETag.
- A post-submit body keeps its initial fingerprint, so a later input change invalidates the next conditional poll. Missing initial versions produce unique validators without a second version read.
- Workspace projections select LLM record identity and timestamps only, never request parameters or raw response bodies. Artifact polls join each artifact to its latest revision in one tenant-scoped query.
- A changed progress poll loads only events and Change Sets from the stream. An authorized early 304 returns before this read; the late 304 check follows it. After a candidate poll runs finalization, it re-reads the version and reloads the session and stream only when the version changed. Cowork progress reads artifact fields and revision lineage in bulk without body columns, walks parent links in memory, and compares seed bodies inside PostgreSQL. The statement count of a changed progress poll does not grow with revisions, messages, or parent links.
- The candidate HTTP proxy forwards `If-None-Match`, `ETag`, and `Cache-Control`, including bodyless 304 responses. Candidate proxy GETs forward caller cancellation and enforce a 15-second deadline with sanitized 504 responses; long POSTs keep their own behavior.
- Feedback and reflection polls skip page refreshes on 304 and keep their polling caps. Changed responses and failed reads refresh the page; retryable feedback and reflection errors (a 5xx or a transport failure) refresh without a conditional probe.

Growing-table reads stay bounded.
[test_store_read_guard.py](apps/api/tests/test_store_read_guard.py) rejects whole-table reads,
with reasoned exceptions for organization configuration, database routing
configuration, and retained worker heartbeats:

- Per-session, per-run, and per-target reads filter in SQL. Forced RLS already limits reads to the authenticated tenant, so a tenant-only filter does not bound a read.
- Counts, medians, statistics, and grouped attempt progress aggregate in SQL. SQL score conversions and medians keep the Python rounding and summation boundaries.
- Candidate and report indexes select reportable session IDs in SQL, so bind-parameter counts do not depend on tenant size.
- Single-session participant identity reads keep only that attempt group, including revoked source attempts.
- Assistant cancellation checks use one principal-scoped SQL statement with existence checks and a scalar failure code. They keep malformed-marker validation and orphan/closed failures without loading the session event list. A streamed model call runs this statement every 5 seconds and reads the turn's Stop key in Valkey every 0.5 seconds.
- Audit appends select one timestamp-ordered row, then follow legacy successor links. Memory retrieval filters eligible entries and chunks before Python ranking. Full-list responses stay proportional to their returned rows.
- Study entry indexes a generated external-reference key, because JSON extraction cannot narrow that read ahead of forced RLS. The generated key stays out of mapped payloads, exported records, and export schemas.
- Migration `20261018_0004_participant_reads` (follows `20261018_0003_staff_reads`) and the guarded one-shot `deploy/aws/one-shots/participant-reads.sql` build the event index first, rewrite `assessment_participants`, then build both participant indexes.
- A read that filters on the predicate of a partial index binds that value as a literal (`literal_execute=True`). psycopg prepares a repeated statement, and a generic plan cannot match a bound value to the index predicate. The job claim and the session entry reads (`SESSION_STARTED` in `org_dashboard.py`) follow this rule.
- Operator and employer dashboard entry reads can use `ix_event_logs_session_started` for the first session-start time. Its INCLUDE columns cover the filters. PostgreSQL can choose another plan based on cost. An index-only scan checks heap visibility for pages without the all-visible flag. The job list reads `ix_job_runs_tenant_created` newest first. Tenant/date, tenant/batch/row and tenant/scenario indexes serve spend windows, upload downloads and link totals. Migration `20261202_0001_query_indexes` builds all five; production builds them with `CREATE INDEX CONCURRENTLY` through `deploy/aws/one-shots/query-indexes-*.sql`.
- Team and staff lists read their users and setup links in one query each. Their statement count does not grow with members.

Staff read models batch serving reports, score jobs, reviews, and participant identities:

- Serving score summaries select typed `score_results` columns. They compare `reports.score_result_id` with the completed current result. Full report reads keep their payload checks. Tenant predicates and forced RLS apply to joined reads. Full audit verification still traverses the tenant chain.
- Recent activity returns at most ten rows and citation reads at most twenty.
- Timestamp ties sort by source, then by submission-review IDs or human-review session IDs. Queue timestamp ties list open entries before calibration follow-ups and sort each group by session ID.
- Submission navigation returns its position, queue total, and neighboring session IDs in one row.
- Case aggregates and staff indexes read the frozen case's ID, title and assessment format from session columns. The first session write validates the snapshot and fills these columns ([instruments and evidence](architecture/instruments-and-evidence.md)). For a fixed case catalog, aggregate rows and statement counts stay constant as sessions grow.
- `repositories/session_reads.py` owns the named session read shapes: `SessionGate`, `RecentSessionRead` and `SessionIndexRead`. Services pass filters to it and do not select ad-hoc session column tuples.
- Report-facts reads aggregate score results once per session; integrity validation keeps its ordered `LIMIT 1` probe and its errors.
- Staff review queues, navigation, follow-up eligibility, and reviewer statistics must finish without table statistics.

## Code map

| Path | Responsibility |
| --- | --- |
| [apps/app](apps/app) | Next.js routes, role surfaces, server actions, and live client reads. |
| [API endpoints](apps/api/app/api/v1/endpoints) | Authentication, request validation, and service entry points under `/v1`. |
| [Services](apps/api/app/services) | Assessment, workspace, scoring, review, export, and operational behavior. |
| [Content](apps/api/app/content) | Pure content transforms, deck rules, file extensions, and workspace identity; import contracts forbid persistence and service dependencies. |
| [Repositories](apps/api/app/repositories) | Persistence and transaction boundaries. |
| [Models](apps/api/app/models) | SQLAlchemy entities and table tenancy classification. |
| [Events](apps/api/app/events) | Typed evidence events and server-owned producer authority. |
| [Projections](apps/api/app/projections) | Rebuildable views over evidence and explicit authoritative inputs. |
| [Providers](apps/api/app/providers) | Model catalog, provider adapters, and attributed calls. |
| [API contracts](contracts/api) | OpenAPI, compatibility policy, and contract changelog. |
| [Assessment example](examples/assessments/mint-manifests/generator-smoke) | Public synthetic support assessment used by demo seeding and QA. |
| [Packaged resources](apps/api/app/resources) | Runtime-owned templates and assessment resources. |
| [Deployment](deploy) | Containers and deployment configuration. |

Models and schemas use domain modules. Score and report models live in
`models/score_reports.py`, and `models/entities.py` re-exports them. Feedback models
remain in `models/entities.py`. Their schemas, employer views, and export schemas remain in
`schemas/contracts.py`; `schemas/staff_reads.py` holds the serving score summaries. `models/__init__.py` registers every table module before
SQLAlchemy resolves mappers. Alembic imports those modules explicitly.

`repositories/sql_store.py` composes mixins from `repositories/sql_store_domains/`.
It retains score finalization, serving reports, and export reads. The mixins keep
workspace transactions and persistence helpers under their domain owners.

Backend import contracts in `.importlinter` forbid direct imports from kernel packages into services, API, workers, or simulation.
Services cannot import the API layer. Type-checking imports are excluded.
`aiw_scoring.engine_api` and every package module it imports never import the lab modules: the snapshot reader, rerun, local run, score-version build, run journal and lab transport.
`app` imports `aiw_scoring` only through `aiw_scoring.engine_api`, and `aiw_scoring` imports nothing from `app`.
Existing exceptions form a shrink-only baseline; unmatched exceptions fail.
Database modules own LLM accounting, analytics outbox persistence, platform-operator audit persistence, and tenant isolation checks.
Core modules own analytics configuration, safe analytics emission, portal feature checks, staff identity verification, and workspace errors.
`repositories/store.py` owns the configured SQLStore; `repositories/runtime.py` owns its repository instances.
Repository modules also own audit appends, organization lookups, tenant configuration reads, feedback-content retention, and the session clock.
Content modules own deck rules, document compilation and editing, and workspace identity.
Core retains assessment constants and deck modules that read the template.
`schemas/documents.py` owns document validation.
`providers/tenant_ai_policy.py` resolves tenant model policy. `services/candidate_session_access.py` owns candidate session guards.
The API and worker entry points supply the job-error sanitizer to exception logging.
`make import-contracts` runs these checks locally and in `backend-checks`.

Runtime code and platform tests do not require internal research or rollout
notes. Test inputs live in [backend fixtures](apps/api/tests/fixtures); runtime
inputs belong in packaged resources or authored manifests. Optional internal
documentation has its own `make test-docs` gate. Pilot packs other than the
Recovery Day worked example, and their corpus tests, are private local inputs,
excluded from Git, runtime images, and default platform checks. The Recovery Day
pack is tracked, but the runtime images do not carry it. Local agent
configuration in `.agents/`, `.claude/`, and `.codex/` is excluded too. Demo
seeding uses the public support example; QA seeding uses the Recovery Day pack.

## Topics

| Topic | Contents |
| --- | --- |
| [Identity and tenant isolation](architecture/identity-and-tenancy.md) | Tenant principals, platform operators, invitations, roles, row-level security, routing and migrations. |
| [Organization portal (WS23)](architecture/organization-portal.md) | Organization portal pages, BFF routes, dashboard disclosure and cohort rules. |
| [Durable jobs](architecture/jobs.md) | Job catalog, claims, leases, retries, worker liveness, failure diagnostics and outbound email. |
| [Model calls and telemetry](architecture/model-calls-and-telemetry.md) | Provider calls, hedging, gateway logs, operational telemetry, alarms and the scale gates. |
| [Performance monitoring](architecture/performance-monitoring.md) | Browser timings, request traces, database diagnostics, dashboards, alarms and release comparisons. |
| [Instruments and evidence](architecture/instruments-and-evidence.md) | Authoring, frozen instruments, the evidence stream and projections. |
| [Candidate runtime](architecture/candidate-runtime.md) | Conversation, permissioned writes, the assistant persona, artifacts, submission, autorevoke, telemetry and dictation. |
| [HTML deck v1](architecture/deck-html-v1.md) | The deck renderer, validator rules, refusal codes, transactions and the deck template. |
| [Workspace formats](architecture/workspace-formats.md) | One format registry, resolver and named projections for every workspace artifact; the API format fields and the revision `format` column ([rollout](deploy/aws/one-shots/revision-format.md)). |
| [Document looks](architecture/document-looks.md) | Validated scenario palettes and font, frozen snapshot look values, and the backend brief contract. |
| [Output HTML v1](architecture/output-html-v1.md) | The editable HTML contract for documents, emails and decks (CSS allowlist, theme tokens, charts, SVG, transactions, Assistant edits). |
| [Source HTML v1](architecture/source-html-v1.md) | Read-only free-HTML sources: static checks, the pack build checker ([check_source_html.py](apps/api/scripts/check_source_html.py)), text projection, iframe isolation, the theme and selection bridge, the file viewer source view and quote context items. |
| [Scoring and report integrity](architecture/scoring.md) | Scoring package, scenario scoring units, protected evidence, item selection, version pins and calibration. |
| [Library unit admission and push review](architecture/scoring-library-push.md) | Library admission codes, operator wording review and assigned-copy preservation. |
| [Judged unit items](architecture/scoring-judged-item.md) | Unit-owned judge files, derivation rows, selection refusals and card wording. |
| [Discernment from a candidates table](architecture/scoring-discernment-table.md) | The third engine rubric: candidates table, row wire, six Discernment items, unit refusals and the Recovery Day v3 unit tool. |
| [Serving a stored score version](architecture/score-switch.md) | Operator promote and reverse of a stored score version, the promotion record, what each reader shows, and the serving census. |
| [Scoring input and serving reads](architecture/scoring-lifecycle.md) | Scoring input and call flow, attempts, serving reads and score publication. |
| [Retired scoring protocols](architecture/retired-protocols.md) | The one live protocol, the retired protocols, and each refusal and exclusion of a retired row. |
| [Score publication](architecture/score-publication.md) | The three publication states, the staff and candidate reads, and each surface's answer while feedback is unpublished. |
| [Cohort report](architecture/cohort-report.md) | The employer cohort summary, its run scope and the small-group disclosure rule. |
| [Live steps scoring](architecture/steps-scoring.md) | Live steps_v1 scoring, packets, model transport, score jobs and served feedback. |
| [Steps feedback chat](architecture/steps-feedback-chat.md) | What a stored moves_v1 row returns after L539, and the live steps_v1 feedback chat, labels, deliverable roles and self-assessment. |
| [Retention and exports](architecture/retention-and-exports.md) | Retention, purge and research export schemas. |
| [Frontend, validation, and deployment](architecture/frontend-and-deployment.md) | Frontend boundaries, test boundaries and the deployment boundary. |
