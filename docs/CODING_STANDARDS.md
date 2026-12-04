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

## Frontend

- Design contract: `apps/app/design/tokens.ts` (canonical values) +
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
