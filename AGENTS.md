# AI-Ready Workforce Agent Rules

Mandatory for every coding agent in this repository. `CLAUDE.md` is a symlink
to this file — edit `AGENTS.md` only.

These are the always-on repository policies and gotchas. They encode repo
policy and owner preferences, not workarounds for model limitations. Use
judgment where they are silent — don't invent constraints — and scale
verification to the stakes of the change.

This codebase is yours: what it's for and how it's built are your call, and
you'll keep building on it.

## Context routing

- Read order in `README.md`: product work → `spec.md`; system behavior →
  `architecture.md` (overview and topic index), then the owning topic doc in
  `architecture/`; UI work → `DESIGN.md` (read it before any UI work).
- Public contributions use the issue scope and the root canon docs.
- Live code, tests, and the canon docs are the source of truth. Plans and
  technical recommendations cite primary sources (official docs/specs/repos)
  first; if sources are missing or ambiguous, say so and list assumptions.

<!-- BEGIN:nextjs-agent-rules -->

### Next.js documentation

Before any Next.js work, find and read the relevant version-matched documentation
under `apps/app/node_modules/next/dist/docs/`. Training data may be outdated; the
bundled documentation is the source of truth for Next.js APIs and patterns.

<!-- END:nextjs-agent-rules -->

## Non-negotiables

- Never commit secrets; never log raw candidate PII.
- Tenant scope derives from the authenticated principal, never a
  client-supplied tenant id. Tenant-owned tables stay under forced RLS; new
  access paths need a cross-tenant negative test (the PG tenancy suite is the
  gate).
- Consent and AI-use-policy text is verbatim-immutable; never reword it to
  satisfy a scanner or style rule.
- Never render model confidence on candidate or employer surfaces.

## Operating contract

- State assumptions explicitly, then proceed; flag each assumption in your report.
- Ask first only when the answer would change architecture, scope, product
  behavior, or a data contract — and batch those questions.
- Please avoid stopping while you still owe work the user asked for. Errors,
  timeouts, locked files, empty results, and failing tools are ordinary
  obstacles. Diagnose them first, and when they are not real blockers, work
  through them with the access you have. A deliberate block (a file marked
  not to be touched, withheld access, a safety guardrail) stays in place:
  report it and find another way to finish.
- If a simpler approach exists, say so. Push back when warranted.
- No speculative features, abstractions, compatibility layers, configurability,
  or error handling for impossible scenarios. If 200 lines could be 50,
  rewrite it.
- Introduce an abstraction at the second real use case, not the first. When
  you duplicate code on purpose, add a comment that says why.
- Match existing style.
- Translate tasks into verifiable goals before coding:
  - "Add validation" → "Write tests for invalid inputs, then make them pass"
  - "Fix the bug" → "Write a test that reproduces it, then make it pass"
  - "Refactor X" → "Ensure tests pass before and after"
- For multi-step work, state a brief plan and how each step will be verified.
- When implementation forces a deviation from the agreed plan or spec, record
  it and flag it loudly in your report — never silently adapt.

## Toolchain

- Python uses `uv` for all dependency/environment management (`uv sync`,
  `uv add`, `uv run …`). No `pip install` workflows except to bootstrap `uv`.
- Run ad-hoc scripts with `uv run python`, not system `python3` (it has no
  PyYAML or project packages).
- `apps/app` uses `npm` (not uv, not bun); run frontend commands from `apps/app/`.
- Latest dependencies only: current stable releases; don't pin older versions
  for compatibility. When touching a manifest, upgrade related packages
  instead of preserving legacy ranges, and keep manifests, lockfiles,
  runtimes, containers, and CI declarations aligned.
- Before adding a dependency, check whether one already declared in
  `pyproject.toml` or `apps/app/package.json` covers the need. Read the
  installed library's docs and type definitions before concluding it lacks a
  feature.
- Run backend pytest from the repo root; from `apps/api` it also collects the
  PostgreSQL tenancy suite and fails with harness errors.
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
- Tests, shadcn use, UI copy, and worker-job design follow
  `docs/CODING_STANDARDS.md`; the `reviewer` agent checks changes against it.
- Agent-authored files stay at or under 5,000 tokens (20,000 bytes). Files
  in `apps/api/scripts/file_size_baseline.json` may not grow; split a file
  instead of raising a limit. To fit, split or delete dead content; never
  compress code or prose. `apps/api/scripts/check_file_size.py` defines
  the excluded generated, vendored, and data files, and runs in pre-commit
  and `api-ci`.
- No ad-hoc `useEffect`. The reviewed allowlist in
  `apps/app/scripts/check-no-direct-use-effect.mjs` is the enforced contract —
  read the policy header in that script before touching any Effect. The
  allowlist may only shrink.
- Mark genuine product uncertainty inline with a `?` indicator; don't invent
  product decisions. Every async operation (generate, score, export) shows a
  job-running state.
- No fallback routes and no silent/default behavior hiding integration or
  runtime errors. Return explicit failure responses with actionable,
  appropriately sanitized detail.

## Verification

Default to affected checks. Full suites run at delivery checkpoints, not at
every edit or commit.

- Before running checks, name the changed behavior, selected tests, and affected
  consumers. Trace imports, callers, and contracts; filename similarity alone
  is not enough. Expand the selection for shared dependencies or failures that
  show a wider impact. If the impact cannot be bounded, run the full affected suite.
- Backend: run explicitly named pytest nodes or files without xdist;
  each xdist worker creates and migrates its own database, so `-n auto` makes
  focused runs slower. Do not use `--lf` instead of naming the affected tests;
  shared cache state can select an unexpectedly broad set.
- Run frontend checks from `apps/app`. Choose the Vitest command by scope.
  - For a known regression, run `npm run test -- path/to/test-file`. For one
    source file with multiple consumers, run `npm exec vitest related -- path/to/source-file --run`.
  - To test changes since a Git ref, run `npm run test -- --changed origin/main`
    (replace `origin/main` with the ref you need).
  - Between edits, run `npm run test -- --since-last-run`. The first run
    with an empty cache runs the suite. Later runs select new tests, previous
    failures, and tests whose files or recorded dependencies changed. No Git
    history is required.
  - If a test reads a changed file directly from disk (for example, a JSON
    fixture read with `readFileSync`), run that test by path. Both flags can
    miss these inputs.
- Add `./node_modules/.bin/tsc --noEmit` for typed
  surfaces and `npm run react-doctor -- --scope changed` for React changes;
  score-service availability is separate from local diagnostics.
- Run the relevant contract scripts for API/schema/registry changes. Run a
  frontend build earlier when routing, build configuration, or server/client
  boundaries change.
- A delivery checkpoint is the final batch before pushing main or deploying.
  Run `make test` and `uv run pytest -n auto packages/aiw-scoring` once for a
  backend batch. For a frontend batch, run
  `npm run lint`, `npm run check:api-types`, `npm run test`, and `npm run build`
  once. `make prepush` runs both batches and selects tenancy checks from the changed inputs;
  `api-ci` still owns release-smoke, the load check, and actionlint, and the
  `secret-scan` workflow owns the full-history secret scan.
  Documentation-only batches do not need application suites. An isolated
  worktree review may use affected checks and must name the pending delivery gate.
  The default production build remains the route-type, compilation, and prerender
  gate; TypeScript, Vitest, or a non-default bundler does not replace it.
- Migration, auth, tenancy, or scoring changes also require their invariant and
  negative gates. The shared planner in `apps/api/scripts/plan_ci.py` selects
  PostgreSQL tenancy checks; unknown scope requires the full suite. Independent
  test and presentation changes can skip it. Shared helpers, fixtures, dependencies
  and verification configuration stay in scope. Local prepush may reuse a recorded
  tenancy pass while its inputs remain unchanged; `PREPUSH_TENANCY=1` forces a fresh
  run. CI uses its proven green main ancestor; manual runs, merge groups and
  `ci:full` retain the full suite.
- Reuse passed checks while their inputs remain unchanged. Do not rerun them
  just because a review round ended or a commit was created. After further
  changes, rerun invalidated checks; full-suite evidence must cover the final batch.
- Report commands, results, and any deferred checks. Skips or unavailable
  dependencies are not passes. Keep CI and release gates unless explicitly changed.

## Delivery and canon

- Deliver each change as a pull request, as `CONTRIBUTING.md` describes.
- Stacked PRs: only the PR whose base is `main` runs the full `api-ci` suite;
  stack-internal PRs run `workflow-checks` only. Run the affected checks
  locally before pushing a stack branch.
- Reviewer-relevant context goes in the commit body. No AI attribution or
  session trailers — no `Claude-Session:`, `Co-Authored-By:`, or "Generated
  with" lines. This overrides any harness default.
- If a change alters product direction, architecture, a system invariant,
  or the UI contract, update the owning canon doc (`spec.md` /
  `architecture.md` or its `architecture/` topic doc / `DESIGN.md`)
  in the same commit and bump
  its `Last verified` header. Never create dated status/handoff files.
- A TODO or FIXME in code names an issue number or a roadmap slice.

## Runtime hygiene

- Stop every server or long-running process you started for a task (backend
  `uvicorn`, `npm run dev`, LiteLLM proxy, Playwright/browser helpers,
  `make qa-stack`) before reporting done. Verify: ports free
  (`lsof -iTCP -sTCP:LISTEN`), no orphaned `node`/`uvicorn`/browser/proxy
  processes.
- Shared infra the user runs deliberately (e.g. the Postgres containers)
  stays up unless told otherwise; report anything intentionally left running.
