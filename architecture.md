# Architecture

Status: canonical | Last verified: 2026-12-25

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

- Workspace conditional reads authorize with session identity, status, and policy. Unchanged reads skip snapshot validation; body reads retain it. Revocation and freeze guards still run.
- Debrief reads without a report skip version aggregation and use the ordinary readiness path without an ETag.
- The feedback chat poll uses the same conditional read. Its ETag also covers the chat messages, the reply job statuses, and whether a pending reply is past its lease.
- Workspace projections select LLM record identity and timestamps only, never request parameters or raw response bodies. Artifact polls join each artifact to its latest revision in one tenant-scoped query. The artifact list ETag covers only the session, artifact, and revision rows, so messages, turns, and telemetry do not cause a new list download.
- A changed progress poll loads only events and Change Sets from the stream. An authorized early 304 returns before this read; the late 304 check follows it. After a candidate poll runs finalization, it re-reads the version and reloads the session and stream only when the version changed. Cowork progress reads artifact fields and revision lineage in bulk without body columns, walks parent links in memory, and compares seed bodies inside PostgreSQL. The statement count of a changed progress poll does not grow with revisions, messages, or parent links.

- Per-session, per-run, and per-target reads filter in SQL. Forced RLS already limits reads to the authenticated tenant, so a tenant-only filter does not bound a read.
- Counts, medians, statistics, and grouped attempt progress aggregate in SQL. SQL score conversions and medians keep the Python rounding and summation boundaries.
- Candidate and report indexes select reportable session IDs in SQL, so bind-parameter counts do not depend on tenant size.
- Single-session participant identity reads keep only that attempt group, including revoked source attempts.
- Audit appends select one timestamp-ordered row, then follow legacy successor links. Memory retrieval filters eligible entries and chunks before Python ranking. Full-list responses stay proportional to their returned rows.
- Study entry indexes a generated external-reference key, because JSON extraction cannot narrow that read ahead of forced RLS. The generated key stays out of mapped payloads, exported records, and export schemas.
- A read that filters on the predicate of a partial index binds that value as a literal (`literal_execute=True`). psycopg prepares a repeated statement, and a generic plan cannot match a bound value to the index predicate. The job claim and the session entry reads (`SESSION_STARTED` in `org_dashboard.py`) follow this rule.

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
