# Coding standards

Judgement-call rules for writing and reviewing changes. `AGENTS.md` holds the
always-on policies; this file holds the rules a reviewer applies case by case.

## Tests

- Backend behavior changes use TDD: reproduce the failure or missing behavior
  first, then make the test pass. Extend existing coverage where possible;
  a new test is not required for every edit. Test-only cleanup runs the affected
  tests before and after. Documentation and mechanical copy edits need no new tests.
- Each test must catch a distinct, realistic failure. Keep expected behavior,
  meaningful boundaries, and key failure modes; avoid duplicate cases across
  layers unless they verify different integration risks. When behavior is
  removed, remove its obsolete tests instead of rewriting their expected values.
- Prefer behavior and contract assertions over source-code searches, copied
  constants, or whole-prompt hashes. Keep exact-text checks when verbatim text
  is a requirement. Rendered-prompt checks verify assembly and required inputs;
  model behavior needs evaluation evidence, not string-presence assertions.
- Commit only the tests the change requires; scratch verification stays out of
  the tree. Explain deleted tests by naming the obsolete behavior or retained
  coverage. Do not use test-count or coverage-percentage targets to add or cut tests.

### Local e2e suite

Run `make e2e` from the repository root.
The suite runs headless. To watch it, run `npm run e2e:headed` from `apps/app` with the same environment.
Stop a manual QA stack before running this command.
The runner starts the API, worker, app, and an OTLP collector on port 4319.
Each run starts with fresh Next.js development output.
It stops those processes when the run ends.
The default suite uses smoke responses.
It ends with a WebKit run of the journeys tagged `cross-browser` on its own stack start.
Install WebKit once per machine with `npx @e2e-dev/web install webkit` from `apps/app`; without it the run fails before any stack starts.
`npm run test:e2e:webkit` from `apps/app` runs the WebKit step alone.
The npm commands need the `make e2e` operator credentials, `AIW_E2E_OPERATOR_EMAIL` and `AIW_E2E_OPERATOR_PASSWORD`: each worker issues one operator token and every seed and operator API call reuses it.
`npm run test:e2e -- <journey file> [flags]` passes the files and flags to both runs; the WebKit step runs only the named files tagged `cross-browser`, and none when no named file has that tag.
The deck journey checks persisted evidence, research exports, and operational traces.
The live prompt journey requires LiteLLM and real scoring:

```sh
cd apps/app
AIW_QA_FAMILY_MANIFEST=examples/assessments/mint-manifests/deck-smoke/manifest.yaml \
  AIW_PLATFORM_OPERATOR_EMAILS='["ops-qa@cornell.edu"]' AIW_PLATFORM_OPERATOR_PASSWORD=local-ops-qa-password \
  AIW_MODEL_PROVIDER=litellm \
  npm exec -- e2e run tests/workspace-evidence.e2e.ts \
  --workers 1 --retries 0 --no-cache
```

`AIW_QA_FAMILY_MANIFEST` defaults to
`examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml`.
That default is the tracked Recovery Day pack. Other pilot packs are private;
to use one, set the variable to its local manifest.
`make qa-stack` starts the stack for manual QA; `make qa-library-fixture`
seeds its scenario library manually. `make qa-db-up` starts QA PostgreSQL;
`make qa-stack-down` stops that container.

## Comments

- A comment says what the code does not show: a rule, a reason, a constraint,
  or the behavior of an outside library. Do not restate the code. Do not tell
  its history; history belongs in the commit message.
- When a change alters behavior, check the comments and docstrings that
  describe it, at the change and at its callers. Fix or delete each false one
  in the same commit.
- State the rule itself, then cite the lock or issue. A reader without the
  decision log must still understand the comment.
- When a change removes or renames a subsystem, search the comments for its
  name and fix each hit in the same commit.
- When part of a comment is false, repair that part. Do not delete a live
  rule with it.
- A comment that admits a workaround in our code becomes a fix, or a TODO
  with an issue number or roadmap slice.
- For a "do not change" comment, prefer a test or check script that fails on
  the change. Keep the comment when it gives the reason.
- A `noqa` or `type: ignore` names its rule code and gives the reason on the
  same line.

## Frontend

- Use shadcn primitives from `apps/app/components/ui/*` — no one-offs.
  Design contract: `apps/app/design/tokens.ts` (canonical values) +
  `apps/app/design/primitives.tsx` (typed reference); tokens bridge into
  Tailwind via `@theme inline` in `app/globals.css`. When shadcn defaults
  disagree, extend the `cva` variant in place — don't fork. Precedence when
  sources disagree: spec doc → `DESIGN.md` → `tokens.ts` → `primitives.tsx` →
  shadcn defaults.
- UI copy: one self-explanatory heading or label; no subtitles, helper text,
  or descriptive copy beneath it unless the user asks for it or it prevents a
  misunderstanding or error, and never to restate the heading (`DESIGN.md`
  carries the rule).

## Worker jobs, scoring, and LLM calls

- Design for idempotency, races, transaction boundaries, timeouts,
  cancellation, and bounded retries, and release resources on every exit path.
  Unbounded retries and swallowed errors are failures, not recovery.
