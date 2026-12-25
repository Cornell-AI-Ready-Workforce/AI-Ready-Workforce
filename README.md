# <img src="apps/app/public/brand/logo.png" alt="" width="40" height="40" align="top"> AI-Ready Workforce

Assess how people work with AI through realistic tasks, recorded work, and evidence-linked feedback.

[![api-ci](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/api-ci.yml/badge.svg)](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/api-ci.yml)
[![secret-scan](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/secret-scan.yml/badge.svg)](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/secret-scan.yml)
[![dependency-audit](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/dependency-audit.yml/badge.svg)](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/actions/workflows/dependency-audit.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Features](#features) · [How an assessment runs](#how-an-assessment-runs) · [Architecture](#architecture) · [Quick start](#quick-start) · [Development](#development) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

![Candidate workspace with the task brief, the AI Assistant conversation, the sources, and the decision memo](.github/assets/workspace.png)

## Features

### Candidate workspace

- A candidate works on a task with read-only sources, editable outputs, and the AI Assistant.
- Outputs include documents, emails, and decks.
- A change by the AI Assistant goes into the document in the turn that made it. The candidate reverses it with Restore in History or with an edit.
- The candidate's own Save checks the revision and keeps an unsaved draft on a conflict.
- Dictation drafts a message. It never sends the message.
- A server-owned clock times each task.

### Evidence and scoring

- Each session freezes its instrument and records an ordered evidence stream: conversation, edits, and submitted work.
- Submission starts one score job. The AI Fluency Scorer, a binary-rubric engine in [packages/aiw-scoring](packages/aiw-scoring/), scores four dimensions:

  | Dimension | Evidence it measures |
  | --- | --- |
  | Delegation | What work the candidate assigns to AI and what they retain. |
  | Description | Goals, context, constraints, and success criteria supplied to AI. |
  | Discernment | Recorded judgments about AI output against evidence or task purpose. |
  | Diligence | Source consultation, coverage, revisions, and follow-up responsibility for the final work. |

- Each dimension gets a level out of 5. The overall level is the mean of the four levels, with halves rounded up.
- A card writer adds one feedback card per dimension. Task 2 of a two-task assessment can add an Adaptive Flexibility card that compares the two tasks.
- A run can add a feedback chat, in which a Feedback assistant explains the card steps the person saw.

<img src=".github/assets/feedback.png" alt="Feedback report with the overall level and the Delegation and Description cards" width="640">

### Review and reports

- Reviewers inspect the evidence and can record a reasoned override of a score.
- Blind ratings hide identity, model scores, telemetry, and other ratings. Adjudication requires two blind ratings before it reveals them.
- Exports include the run CSV with one level column for each task and dimension.

### Organizations and operators

- An organization portal gives organization staff a Dashboard and a Team page. Organization admins manage staff.
- The dashboard suppresses a value when its count is below five.
- Platform operators create organizations, manage staff, and assign scenarios from a global scenario library.
- Operators upload employee CSVs. Each email gets a personal link that lasts 14 days.

### Custom assessments

- A new assessment is data: a brief, a frozen source pack, deliverable templates, a reviewer key, a rubric, and a task flow. It needs no separate runtime.
- [examples/](examples/README.md) holds four packs: three synthetic examples and the Recovery Day worked example.

## How an assessment runs

1. An operator assigns a library scenario to an organization. The assignment creates a published copy and one assessment run.
2. The operator uploads an employee CSV. The platform issues one personal link for each email.
3. The candidate opens the link, reads the simulation introduction, and selects **Begin the simulation**.
4. The session freezes its instrument. The workspace records the conversation, edits, and submitted work.
5. The candidate submits. The worker runs the score job and stores the levels and the feedback cards.
6. The candidate reads the feedback when the run shows it. Organization staff read the dashboard. Reviewers can rate and override.

## Architecture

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

| Part | Technology | Role |
| --- | --- | --- |
| Frontend | Next.js, React, TypeScript | Candidate workspace, organization portal, operator portal, server actions |
| API | FastAPI, SQLAlchemy, Alembic | Authentication, validation, and services under `/v1` |
| Worker | Python | Leases jobs for generation, scoring, and exports |
| Database | PostgreSQL | Assessment evidence and the job queue |
| Model calls | LiteLLM gateway, or the deterministic `smoke` provider | Assistant, scoring, feedback, generation, and dictation |

- Tenant-owned tables use forced row-level security. The tenant comes from the signed-in principal.
- Import contracts in `.importlinter` keep the layers apart. `app` imports the scoring package only through `aiw_scoring.engine_api`.
- The [OpenAPI contract](contracts/api/openapi.yaml) and its [change policy](contracts/api/change_policy.md) define the API. The frontend generates its API types from it.

| Path | Contents |
| --- | --- |
| `apps/api/` | API, worker, scoring, migrations, and backend tests |
| `apps/app/` | Frontend, UI components, and frontend tests |
| `packages/aiw-scoring/` | AI Fluency Scorer: the binary-rubric scoring engine package, its data, tools, and tests |
| `contracts/api/` | OpenAPI contract, change policy, and changelog |
| `examples/assessments/` | Three synthetic example assessments and the Recovery Day worked example with its answer keys |
| `deploy/` | Deployment configuration and runtime images |

[architecture.md](architecture.md) holds the code map and the index of topic documents. [spec.md](spec.md) holds the product requirements. [DESIGN.md](DESIGN.md) holds the UI contract.

## Quick start

Requires Git, Docker with Compose, [Mise](https://mise.jdx.dev/getting-started.html), and OpenSSL. Runtime versions are pinned in [mise.toml](mise.toml) and [mise.lock](mise.lock).

The local setup uses the deterministic `smoke` provider. It needs no cloud account or model API key and returns fixture responses for development.

1. Install the toolchain and the dependencies:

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

2. Generate three secrets. Run the command once for each secret:

   ```bash
   openssl rand -hex 32
   ```

3. Set these values in the copied files. Keep the other values from the example files.

   | File | Variable | Value |
   | --- | --- | --- |
   | `apps/api/.env.local` | `AIW_MODEL_PROVIDER` | `smoke` |
   | `apps/api/.env.local` | `AIW_JWT_SIGNING_KEYS` | `'{"v1":"<first secret>"}'` |
   | `apps/api/.env.local` | `AIW_ASSESSMENT_TOKEN_SECRET` | The second secret |
   | `apps/app/.env.local` | `AIW_SESSION_BINDING_SECRET` | The third secret |
   | `apps/app/.env.local` | `AIW_DEV_ORGANIZATION_ID` | `org_aiw-demo` |

   Keep the single quotes around the JWT JSON value. The API, worker, and local commands use the same signing key.

4. Start PostgreSQL and wait until `docker compose ps` reports `healthy`:

   ```bash
   mise exec -- make db-up
   docker compose ps
   ```

5. Start the stack. This applies migrations, provisions the database runtime role, builds the frontend, and starts the API, worker, and app.

   ```bash
   mise exec -- make demo-stack
   ```

6. In a second terminal, from the repository root, check the stack:

   ```bash
   mise exec -- make demo-stack-check
   ```

7. Open the services:

   | Service | URL |
   | --- | --- |
   | Operator portal | http://localhost:3024/operator |
   | API health | http://127.0.0.1:8881/health |

   Sign in to the operator portal with the demo stack's default operator: email `ops-qa@cornell.edu`, password `local-ops-qa-password`.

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

The [public support example](examples/assessments/mint-manifests/generator-smoke/) includes synthetic source materials, an editable memo, a rubric, and a demonstration reviewer key. [Manifest commands](examples/assessments/mint-manifests/README.md) cover importing a registered draft with its scoring unit, reviewing it and publishing the same bundle.

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) covers setup, rules, checks, and pull requests. [AGENTS.md](AGENTS.md) holds the repository rules. UI changes also follow [DESIGN.md](DESIGN.md).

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

`mise exec -- make prepush` runs the backend and frontend batches together. `mise exec -- make e2e` runs the browser suite. [CI](.github/CI.md) also checks API contracts, scoring baselines, migrations, and runtime smoke tests.

### Coverage

From the repository root:

```bash
AIW_TEST_REQUIRE_DB=1 mise exec -- uv run --frozen --extra dev python -m pytest apps/api/tests -n 4 --randomly-seed=20260925 --cov --cov-context=test --cov-report=json:output/test-coverage/backend/coverage.json
(cd apps/app && mise exec -- npm run test -- --coverage --maxWorkers=4)
```

Pass coverage arguments on the command line, not through `PYTEST_ADDOPTS`: nested pytest processes inherit that variable and can erase the parent run's coverage data.

Coverage includes unexecuted production files. Backend reports cover application and operational Python modules; frontend reports cover actions, routes, components, design, hooks, libraries, and the proxy. JSON reports are written under `output/test-coverage/`. Compare backend line and branch coverage separately, and frontend line, statement, branch, and function coverage separately. Measure the PostgreSQL tenancy suite in its own run so it cannot mask a loss in the regular backend suite.

### Dependency toolchain

`mise.toml` and `mise.lock` select Python 3.14.11, Node 26.15.1, npm 12.2.3, uv 0.14.0, and Terraform 1.17.3. The API image uses Amazon Linux's Python 3.14 package; the session image pins the official Python 3.14.11 image.

The explicit `npm run typecheck` uses native TypeScript 7.0.2. The package named `typescript` remains the TypeScript 6.0.2 API alias for OpenAPI generation and Next's build resolver. Both checks remain required. Typed routes need a separate change to the existing dynamic navigation contracts.

npm 12's `allowScripts` pins approved install hooks to exact dependency versions. A clean `npm ci` enforces that policy. Oxlint lints the app; it runs one rule from `@next/eslint-plugin-next` as a JS plugin. CI audits both production and the full dependency graph.

### Live models

Live mode calls models through a [LiteLLM](https://docs.litellm.ai/) gateway. Set `AIW_MODEL_PROVIDER=litellm`, `AIW_LITELLM_BASE_URL`, and `AIW_LITELLM_API_KEY` in `apps/api/.env.local`. Restart the stack.

The API reads the gateway's `/v1/models` list. The gateway must serve these routes:

| Use | Route |
| --- | --- |
| Assistant | `gemini/gemini-4-hydrogen` |
| Evaluator and feedback chat | `gemini/gemini-4-hydrogen` |
| Assessment generation | `gemini/gemini-4-neon` |
| Dictation | `gemini/gemini-3.5-transcribe` |
| Steps scoring judge and cards | `nto.gemini-4-hydrogen` |

[model_catalog.py](apps/api/app/providers/model_catalog.py) lists the other names the API accepts for the first four routes. The steps scoring route must match exactly. `AIW_MODEL_ASSISTANT`, `AIW_MODEL_EVALUATOR`, `AIW_MODEL_FEEDBACK_CHAT`, and `AIW_MODEL_CODESIGN` select another model from `SUPPORTED_MODEL_IDS` in the same file.

[API configuration](apps/api/.env.example) · [Frontend configuration](apps/app/.env.example) · [AWS deployment](deploy/aws/README.md)

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before you open a pull request. Use synthetic data in tests, fixtures, examples, and issues. The [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md) applies in all community spaces.

## Security

Report a vulnerability through GitHub private vulnerability reporting, as [SECURITY.md](SECURITY.md) describes. Do not report it in a public issue, pull request, or discussion.

## License

[MIT](LICENSE). Copyright (c) 2026 Cornell AI-Ready Workforce Initiative under the Future of Learning Lab.

The MIT license does not grant rights to the Cornell name or the project mark.
