# AI-Ready Workforce Agent Rules

Mandatory for every coding agent in this repository. This file holds the
rules that an automated check cannot hold. The Git hooks and `api-ci` hold
the rest, and a failed check names the fix. Use judgment where the rules are
silent — don't invent constraints — and scale verification to the stakes of
the change.

## Context routing

- Read order in `README.md`: product work → `spec.md`; system behavior →
  `architecture.md` (overview and topic index), then the owning topic doc in
  `architecture/`; UI work → `DESIGN.md` (read it before any UI work).
- Before any Next.js work, read the version-matched documentation under
  `apps/app/node_modules/next/dist/docs/`. Training data may be outdated.
- Live code, tests, and the canon docs are the source of truth. Plans and
  technical recommendations cite primary sources (official docs/specs/repos)
  first; if sources are missing or ambiguous, say so and list assumptions.

## Non-negotiables

- Never log raw candidate PII.
- Tenant scope derives from the authenticated principal, never a
  client-supplied tenant id. New access paths need a cross-tenant negative
  test (the PG tenancy suite is the gate).
- Consent and AI-use-policy text is verbatim-immutable; never reword it to
  satisfy a scanner or style rule.
- Never render model confidence on candidate or employer surfaces.

## Operating contract

- State assumptions explicitly, then proceed; flag each assumption in your report.
- Ask first only when the answer would change architecture, scope, product
  behavior, or a data contract — and batch those questions.
- Errors, timeouts, locked files, empty results, and failing tools are
  ordinary obstacles: diagnose them and work through them. A deliberate block
  (a file marked not to be touched, withheld access, a safety guardrail)
  stays in place: report it and find another way to finish.
- If a simpler approach exists, say so. Push back when warranted.
- No speculative features, abstractions, compatibility layers, configurability,
  or error handling for impossible scenarios. Introduce an abstraction at the
  second real use case, not the first. When you duplicate code on purpose, add
  a comment that says why.
- Translate a task into a verifiable goal before coding: "fix the bug" means
  "write a test that reproduces it, then make it pass".
- When implementation forces a deviation from the agreed plan or spec, record
  it and flag it loudly in your report — never silently adapt.

## Toolchain

- Run ad-hoc scripts with `uv run python`, not system `python3` (it has no
  PyYAML or project packages). Run frontend commands from `apps/app/`.
- Latest dependencies only: current stable releases; don't pin older versions
  for compatibility. Keep manifests, lockfiles, runtimes, containers, and CI
  declarations aligned.
- Before adding a dependency, check whether one already declared in
  `pyproject.toml` or `apps/app/package.json` covers the need.
- Never stop `aiw-demo-postgres` (the compose `postgres` service on :5433);
  check `docker ps` for what was already running before you stop anything.

## Build invariants

- Pre-release platform, no backward compatibility: local sessions, generated
  artifacts, and fixture state are disposable unless the user says otherwise.
  Prefer breaking simplifications and replace-in-place migrations over
  adapters, dual writes, or transitional layers. Production pilot data is
  not disposable: production database migrations, exported data formats, and
  the Qualtrics/Connect entry links are contracts, so judge compatibility for
  each one separately.
- Tests, comments, UI copy, and worker-job design follow
  `docs/CODING_STANDARDS.md`; the `reviewer` agent checks changes against it.
- Mark genuine product uncertainty inline with a `?` indicator; don't invent
  product decisions. Every async operation (generate, score, export) shows a
  job-running state.
- No fallback routes and no silent/default behavior hiding integration or
  runtime errors. Return explicit failure responses with actionable,
  appropriately sanitized detail.

## Verification

- Default to affected checks. Run the full suites once at a delivery
  checkpoint, the final batch before pushing main or deploying:
  `make prepush`.
- Before running checks, name the changed behavior, the selected tests, and
  the affected consumers. Trace imports, callers, and contracts; filename
  similarity alone is not enough. If the impact cannot be bounded, run the
  full affected suite.
- Backend: run named pytest files or nodes without xdist; each xdist worker
  creates and migrates its own database.
- Frontend, from `apps/app`: `npm run test -- path/to/test-file`, or
  `npm exec vitest related -- path/to/source-file --run` for a source file
  with several consumers. Run a test by path when it reads a changed file from
  disk. Add `./node_modules/.bin/tsc --noEmit` for typed surfaces and
  `npm run react-doctor -- --scope changed` for React changes.
- Run the relevant `apps/api/scripts/check_*.py` scripts for API, schema, or
  registry changes. Run a frontend build when routing, build configuration,
  or server/client boundaries change.
- Reuse passed checks while their inputs remain unchanged.
- Report commands, results, and any deferred checks. Skips or unavailable
  dependencies are not passes.

## Delivery and canon

- Deliver each change as a pull request, as `CONTRIBUTING.md` describes.
  Reviewer-relevant context goes in the commit body.
- If a change alters product direction, architecture, a system invariant,
  or the UI contract, update the owning canon doc (`spec.md` /
  `architecture.md` or its `architecture/` topic doc / `DESIGN.md`)
  in the same commit.

## Runtime hygiene

- Stop every server or long-running process you started for a task before
  reporting done. Verify: ports free (`lsof -iTCP -sTCP:LISTEN`), no orphaned
  `node`/`uvicorn`/browser/proxy processes.
- Shared infra the user runs deliberately (e.g. the Postgres containers)
  stays up unless told otherwise; report anything intentionally left running.
