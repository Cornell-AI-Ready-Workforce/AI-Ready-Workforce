# AI-Ready Workforce Agent Rules

Mandatory for every coding agent in this repository. This file holds the
rules that an automated check cannot hold. The Git hooks and `api-ci` hold
the rest, and a failed check names the fix. Use judgment where the rules are
silent — don't invent constraints — and scale verification to the stakes of
the change.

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
- Match existing style.
- No speculative features, abstractions, compatibility layers, configurability,
  or error handling for impossible scenarios. Introduce an abstraction at the
  second real use case, not the first. When you duplicate code on purpose, add
  a comment that says why.
- Translate a task into a verifiable goal before coding: "fix the bug" means
  "write a test that reproduces it, then make it pass".
- When implementation forces a deviation from the agreed plan or spec, record
  it and flag it loudly in your report — never silently adapt.
- Tests, comments, UI copy, and worker-job design follow
  `docs/CODING_STANDARDS.md`. Claude's `reviewer` agent checks changes against it.
- UI work: read `DESIGN.md` first. Next.js work: read the version-matched
  docs under `apps/app/node_modules/next/dist/docs/` first; training data may
  be outdated.
- Plans and technical recommendations cite primary sources (official docs,
  specs, repositories). Read an installed library's docs and type definitions
  before concluding that it lacks a feature.

## Build invariants

- Pre-release platform: local sessions, generated artifacts, and fixture
  state are disposable, so prefer a breaking simplification over an adapter
  or a dual write. Production pilot data is not disposable: production
  database migrations, exported data formats, and the Qualtrics/Connect
  entry links are contracts; judge compatibility for each one.
- No fallback routes and no silent default that hides an integration or
  runtime error. Return an explicit failure with actionable, sanitized detail.
- Mark genuine product uncertainty inline with `?`; don't invent product
  decisions. Every async operation (generate, score, export) shows a
  job-running state that names the action.
- If a change alters product direction, architecture, a system invariant, or
  the UI contract, update the owning canon doc (`spec.md`, `architecture.md`
  or its `architecture/` topic doc, `DESIGN.md`) in the same commit.

## Verification

- Run the affected checks and name them in your report: trace imports,
  callers, and contracts to choose them. Name each deferred check. A skipped
  or unavailable check is not a pass.
- Backend: name pytest files or nodes. For about ten files or more, add
  `-n 4 --dist worksteal`. Run fewer files without xdist, because each
  worker takes seconds to start.
- Frontend, from `apps/app`: `npm exec vitest related -- <file> --run`,
  `./node_modules/.bin/tsc --noEmit` for typed surfaces, and
  `npm run react-doctor -- --scope changed` for React changes. Run by path a
  test that reads a changed file from disk; the selection flags miss it. Run
  a frontend build when routing, build configuration, or a server/client
  boundary changes.
- Run `make prepush` once on the final batch before a push. It can skip the
  tenancy suite when no tenancy inputs changed or reuse a passing result
  for unchanged inputs. The Git pre-push hook runs separate repository,
  lint and type checks.
  On a stack branch, only the PR based on `main` runs full `api-ci`, so run
  the affected checks locally before you push.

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

## Runtime hygiene

- Stop every server or long-running process you started for a task before
  reporting done. Verify: ports free (`lsof -iTCP -sTCP:LISTEN`), no orphaned
  `node`/`uvicorn`/browser/proxy processes.
- Shared infra the user runs deliberately (e.g. the Postgres containers)
  stays up unless told otherwise; report anything intentionally left running.
