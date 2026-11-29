# API Changelog: 2026-10-20

Later changes: see [changelog.md](changelog.md).

- `GET /v1/meta/model-options` now reports `gemini/gemini-3.8-flash` in `required_models` and the assistant and codesign entries of `defaults_by_agent`.
  The gateway key must serve 3.8 Flash; 3.7 Flash is no longer required.
- Removed unused `POST /v1/business-context/packs/{pack_id}/deprecate` and `GET /v1/memory/entries/{entry_id}` routes.
  Both routes now return `404`. Business-context review and activation, memory listing, and session-digest reads remain available.
- Both assessment-run route families replace synchronous `research-export/raw.zip` and `derived.zip` GETs with `POST research-export/{kind}`.
  POST returns 202 with `job_id`, `kind`, and `status`.
  `GET research-export/jobs/{job_id}` returns status, `error_code`, and `filename` alongside the identifiers.
  `GET research-export/jobs/{job_id}/download` streams the stored ZIP and retains its filename, content type, and checksum header.
  Unfinished downloads return 409 with `research_export_not_ready`.
  Downloads more than 24 hours after completion return 410 with `research_export_expired` (L341).
  Disabled or unsupported storage returns 503 with `research_export_storage_unavailable` on submission.
  Local QA uses filesystem storage (L342). POSTs reuse pending, running, or retrying jobs for the same run and kind.
  Archive contents and direct builder interfaces remain unchanged.
- Research export schema `1.5` adds nullable `submit_source` to raw sessions, raw submissions, and derived participant context.
  Values are `participant`, `timebox`, `autorevoke`, and `run_close`.
  Existing submissions default to `participant`; authoritative lifecycle events identify timebox and run-close submissions.
  Historical timeout events cannot distinguish autorevoke callers. API response schemas and frontend types remain unchanged.
