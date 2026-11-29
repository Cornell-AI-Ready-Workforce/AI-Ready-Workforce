# API Changelog: 2026-11-02

Later changes: see [changelog.md](changelog.md).

- `POST /v1/auth/operator-token` accepts `expires_in_seconds` from 1 to 86400; a larger value returns 422.
  Operator tokens with a lifetime over 24 hours, or without `iat` and `exp`, return 401.
- New revocable operator API keys: `POST /v1/operator/api-keys` (201), `GET /v1/operator/api-keys`, and `POST /v1/operator/api-keys/{key_id}/revoke`.
  The create response shows the key once; the server stores only its SHA-256 digest.
  A key authenticates as `Authorization: Bearer aiw_opk_...` while its subject stays in the platform operator list.
  A revoked key returns 401 on the next request; a second revoke returns 409 and an unknown id returns 404.
- These routes return 403 to an operator API key and need an operator password session: the three API-key routes, staff creation, staff setup links, and the scenario-library `preview-session`.
- New bundle routes under `/v1/operator/scenario-library/scenarios`: `POST import`, `GET {scenario_id}/bundle` and `/revisions`, `POST {scenario_id}/push` and `/revert`.
  A bundle holds the manifest, publish settings and UTF-8 materials. Each change stores the full bundle as a revision with a SHA-256 digest.
  Each material has a `file` path under the attempt folder; unsafe, duplicate or out-of-order paths return 422 `bundle_invalid`.
  Import returns 201, or 200 when the same `Idempotency-Key` repeats the same body. `GET bundle` takes an optional `version`.
  Push and revert take `expected_version` and `dry_run`. A stale version returns 409 `stale_version`; an unchanged bundle creates no revision.
  A body over 2 MB returns 413 `bundle_too_large`; a non-UTF-8 body returns 422 `bundle_not_utf8`.
- Other edits to a bundle-managed library scenario return 409 `scenario_bundle_managed`: task-family activate, review, publish and lifecycle; source-pack update, approve and deprecate; case update and validate; business-context pack update, review and activate.
- Operator scenario assignment returns 409 `scenario_changed` if a push changes the scenario during it. A retry with the same `Idempotency-Key` copies the new revision.
