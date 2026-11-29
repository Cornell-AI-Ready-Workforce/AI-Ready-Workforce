# AI-Ready Workforce

Assess how people work with AI through realistic tasks, recorded work, and evidence-linked feedback.

[Quick start](#quick-start) · [Sample assessment](#sample-assessment) · [Development](#development) · [MIT license](LICENSE)

## Features

- **Assessments:** create runs, add participants, and share individual launch links.
- **Candidate workspace:** complete tasks with an AI assistant and a fixed set of source materials.
- **Evidence and feedback:** record conversations, edits, and submitted work; score them against a versioned rubric.
- **Review and export:** inspect evidence-linked reports and export assessment results.
- **Custom tasks:** define new assessments with source materials, templates, rubrics, and configuration.

Results support human review. This is not a validated hiring instrument or an automated employment decision system.

## Quick start

Requires Git, Docker with Compose, [Mise](https://mise.jdx.dev/getting-started.html), and OpenSSL. Runtime versions are pinned in [mise.toml](mise.toml) and [mise.lock](mise.lock).

The local setup uses the deterministic `smoke` provider. It needs no cloud account or model API key and returns fixture responses for development.

### Install

```bash
git clone https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce.git
cd AI-Ready-Workforce

mise trust
mise install --locked
mise exec -- uv sync --frozen --extra dev
(cd apps/app && mise exec -- npm ci)
git config core.hooksPath .githooks

cp apps/api/.env.example apps/api/.env.local
cp apps/app/.env.example apps/app/.env.local
```

### Configure

Set these values in the copied files:

| File | Variable | Value |
| --- | --- | --- |
| `apps/api/.env.local` | `AIW_MODEL_PROVIDER` | `smoke` |
| `apps/api/.env.local` | `AIW_JWT_SIGNING_KEYS` | `'{"v1":"<new 64-character hex secret>"}'` |
| `apps/api/.env.local` | `AIW_ASSESSMENT_TOKEN_SECRET` | A new 64-character hex secret |
| `apps/app/.env.local` | `AIW_SESSION_BINDING_SECRET` | A different 64-character hex secret |
| `apps/app/.env.local` | `AIW_DEV_ORGANIZATION_ID` | `org_aiw-demo` |

Generate each secret separately:

```bash
openssl rand -hex 32
```

Keep the single quotes around the JWT JSON value. The API, worker, and local commands use the same signing key. Keep the other values from the example files.

### Run

```bash
mise exec -- make db-up
docker compose ps
```

Once PostgreSQL reports `healthy`:

```bash
mise exec -- make demo-stack
```

This applies migrations, provisions the database runtime role, builds the frontend, and starts the API, worker, and app.

| Service | URL |
| --- | --- |
| Operator portal | http://localhost:3024/operator |
| API health | http://127.0.0.1:8881/health |

In a second terminal, from the repository root:

```bash
mise exec -- make demo-stack-check
```

Stop the app stack with Ctrl+C. `mise exec -- make db-down` stops PostgreSQL and preserves its data volume.

## Sample assessment

With the local stack running:

```bash
(
  set -a
  source apps/api/.env.local
  set +a
  AIW_PLATFORM_OPERATOR_EMAILS='["ops-qa@cornell.edu"]' AIW_PLATFORM_OPERATOR_PASSWORD=local-ops-qa-password \
  mise exec -- uv run python apps/api/scripts/seed_demo.py \
    --base-url http://127.0.0.1:8881 \
    --bootstrap-token aiw-bootstrap-dev \
    --tenant-id org_aiw-demo
)
```

The command signs in as the demo stack's default platform operator. It imports the synthetic customer-support sample into the scenario library and assigns it to the demo organization. The assignment creates the assessment run. The command prints the identifiers with `status: seeded` and writes them to `/tmp/aiw_seed_manifest.json`. A second run changes nothing. The authored sample needs no generation model call.

Create a candidate launch link with the QA seeder:

```bash
AIW_PLATFORM_OPERATOR_EMAILS='["ops-qa@cornell.edu"]' AIW_PLATFORM_OPERATOR_PASSWORD=local-ops-qa-password \
mise exec -- uv run python apps/api/scripts/seed_qa_session.py \
  --manifest examples/assessments/mint-manifests/generator-smoke/manifest.yaml \
  --state fresh
```

The [public support example](examples/assessments/mint-manifests/generator-smoke/) includes synthetic source materials, an editable memo, a rubric, and a demonstration reviewer key. [Manifest commands](examples/assessments/mint-manifests/README.md) cover importing and publishing a custom assessment.

## Architecture

```mermaid
flowchart LR
    App["Next.js app"] --> API["FastAPI"]
    API --> DB[("PostgreSQL")]
    Worker["Job worker"] <--> DB
    API --> Provider["Model provider"]
    Worker --> Provider
```

| Path | Contents |
| --- | --- |
| `apps/api/` | API, worker, scoring, migrations, and backend tests |
| `apps/app/` | Frontend, UI components, and frontend tests |
| `packages/aiw-scoring/` | AI Fluency Scorer: the binary-rubric scoring engine package, its data, tools, and tests |
| `contracts/api/` | OpenAPI contract, change policy, and changelog |
| `examples/assessments/` | Three synthetic example assessments and the Recovery Day worked example with its answer keys |
| `deploy/` | Deployment configuration and runtime images |

PostgreSQL stores assessment evidence and the job queue. Tenant-owned tables use forced row-level security. The worker leases jobs for generation, scoring, and exports.

[Architecture](architecture.md) · [Product specification](spec.md) · [OpenAPI](contracts/api/openapi.yaml)

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) covers setup, checks, and pull requests. UI changes also follow [DESIGN.md](DESIGN.md).

For frontend hot reload, stop the current app stack and run:

```bash
FRONTEND_MODE=dev mise exec -- make demo-stack
```

Backend checks require PostgreSQL. Run from the repository root:

```bash
mise exec -- make test
mise exec -- make tenancy-postgres-test
```

Frontend checks:

```bash
cd apps/app
mise exec -- npm run lint
mise exec -- npm run typecheck
mise exec -- npm run check:api-types
mise exec -- npm run test
mise exec -- npm run build
```

Coverage commands, from the repository root:

```bash
AIW_TEST_REQUIRE_DB=1 mise exec -- uv run --frozen --extra dev python -m pytest apps/api/tests -n 4 --randomly-seed=20260925 --cov --cov-context=test --cov-report=json:output/test-coverage/backend/coverage.json
(cd apps/app && mise exec -- npm run test -- --coverage --maxWorkers=4)
```

Pass coverage arguments on the command line, not through `PYTEST_ADDOPTS`: nested pytest processes inherit that variable and can erase the parent run's coverage data.

Coverage includes unexecuted production files. Backend reports cover application and operational Python modules; frontend reports cover actions, routes, components, design, hooks, libraries, and the proxy. JSON reports are written under `output/test-coverage/`. Compare backend line and branch coverage separately, and frontend line, statement, branch, and function coverage separately. Measure the PostgreSQL tenancy suite in its own run so it cannot mask a loss in the regular backend suite.

[CI](.github/CI.md) also checks API contracts, scoring baselines, migrations, and runtime smoke tests.

### Dependency toolchain

`mise.toml` and `mise.lock` select Python 3.14.8, Node 26.13.1, npm 12.2.2,
uv 0.13.5, and Terraform 1.16.4. The API image uses Amazon Linux's Python
3.14 package; the session image pins the official Python 3.14.8 image.

The explicit `npm run typecheck` uses native TypeScript 7.0.2. The package named
`typescript` remains the TypeScript 6.0.2 API alias for OpenAPI generation
and Next's build resolver. Both checks remain required. Typed routes need a
separate change to the existing dynamic navigation contracts.

npm 12's `allowScripts` pins approved install hooks to exact dependency versions.
A clean `npm ci` enforces that policy. Oxlint lints the app; it runs one rule
from `@next/eslint-plugin-next` as a JS plugin. CI audits both production and
the full dependency graph.

### Live models

Live mode calls models through a [LiteLLM](https://docs.litellm.ai/) gateway. Set `AIW_MODEL_PROVIDER=litellm`, `AIW_LITELLM_BASE_URL`, and `AIW_LITELLM_API_KEY` in `apps/api/.env.local`. Restart the stack.

The API reads the gateway's `/v1/models` list. The gateway must serve these routes:

| Use | Route |
| --- | --- |
| Assistant | `gemini/gemini-4-hydrogen` |
| Evaluator and feedback chat | `gemini/gemini-4-argon` |
| Assessment generation | `gemini/gemini-3.8-flash` |
| Dictation | `gemini/gemini-3.5-transcribe` |
| Steps scoring judge | `nto.gemini-4-hydrogen` |
| Steps scoring cards | `nto.gemini-4-argon` |

[model_catalog.py](apps/api/app/providers/model_catalog.py) lists the other names the API accepts for the first four routes. The two steps scoring routes must match exactly. `AIW_MODEL_ASSISTANT`, `AIW_MODEL_EVALUATOR`, `AIW_MODEL_FEEDBACK_CHAT`, and `AIW_MODEL_CODESIGN` select another model from `SUPPORTED_MODEL_IDS` in the same file.

[API configuration](apps/api/.env.example) · [Frontend configuration](apps/app/.env.example) · [AWS deployment](deploy/aws/README.md)

## License

[MIT](LICENSE). Copyright (c) 2026 Cornell AI-Ready Workforce Initiative under the Future of Learning Lab.

The MIT license does not grant rights to the Cornell name or the project mark.
