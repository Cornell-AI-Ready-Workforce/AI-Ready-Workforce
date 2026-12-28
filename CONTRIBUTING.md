# Contributing

## Set up

Follow the [Quick start](README.md#quick-start). It installs the pinned toolchain and the dependencies, turns on the Git hooks, and starts a local stack with the `smoke` model provider. The smoke provider needs no model gateway or API key.

The pre-commit hook scans the staged diff for secrets and checks file sizes and the repository rules (`apps/api/scripts/check_repo_rules.py`). The commit-msg hook rejects AI attribution lines. The pre-push hook checks the repository rules and the messages of the commits to push, then runs the backend lint and type checks, the frontend lint, and the API type check.

## Rules

[AGENTS.md](AGENTS.md) holds the repository rules that the checks cannot hold. UI changes also follow [DESIGN.md](DESIGN.md). API changes follow the [API change policy](contracts/api/change_policy.md).

- Never commit secrets or real candidate data. Use synthetic data in tests, fixtures, examples, and issues.
- Keep each new file at or under 20,000 bytes. Split a file instead of raising the limit.
- Some comments and commit messages cite internal decision ids such as `L123` and workstream ids such as `WS12`. Those records are not public. The text next to each id states the rule in full. New contributions do not need to cite one.

## Checks

The backend checks need PostgreSQL. Start it with `mise exec -- make db-up`, then run from the repository root:

```bash
mise exec -- make test
mise exec -- make tenancy-postgres-test
```

Run the frontend checks from `apps/app`:

```bash
mise exec -- npm run lint
mise exec -- npm run typecheck
mise exec -- npm run check:api-types
mise exec -- npm run test
mise exec -- npm run build
```

`mise exec -- make prepush` runs the backend and frontend batches together. Under the machine-wide lock, the backend, scoring, and tenancy checks share one private PostgreSQL container per run. It uses the pinned Compose image, 400 connections, a Docker-assigned loopback port, and temporary storage in memory. Prepush removes the container on exit. If startup fails, the database checks fail.

Set `AIW_TEST_ADMIN_URL` or `AIW_TENANCY_TEST_ADMIN_URL` to use an existing server for all three checks. If you set both, each suite keeps its own URL. Neither case requires the Compose service.

After an API schema change, run `mise exec -- make dump-openapi` from the repository root, then `mise exec -- npm run generate:api-types` from `apps/app`. Commit both generated files.

`mise exec -- make e2e` runs the browser suite. Its default assessment pack is the Recovery Day worked example, `examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/`. To use another pack, set `AIW_QA_FAMILY_MANIFEST` to its manifest, for example `examples/assessments/mint-manifests/generator-smoke/manifest.yaml`. Journeys written for the default two-task pack can fail on another pack.

## Pull requests

1. Fork the repository and create a branch from `main`.
2. Keep one logical change in each pull request.
3. Add or update tests for each behavior change.
4. Run the checks for the parts you changed, and list them in the pull request.
5. Link the issue that the pull request resolves, if there is one.

CI runs on each pull request. Report security problems through [SECURITY.md](SECURITY.md), not in a pull request or an issue.
