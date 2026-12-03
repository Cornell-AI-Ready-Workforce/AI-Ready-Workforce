import { existsSync } from "node:fs"
import { fileURLToPath } from "node:url"
import path from "node:path"
import type { E2EConfig } from "e2e"
import { web } from "@e2e-dev/web"

const REPO_ROOT = fileURLToPath(new URL("../../", import.meta.url))
const PUBLIC_EXAMPLE_MANIFEST = "examples/assessments/mint-manifests/generator-smoke/manifest.yaml"

// The default pack is the tracked Recovery Day worked example. Another manifest
// path is relative to the repository root; a missing manifest stops the config load.
const familyManifest =
  process.env.AIW_QA_FAMILY_MANIFEST ?? "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml"
if (!existsSync(path.resolve(REPO_ROOT, familyManifest))) {
  throw new Error(
    `QA family manifest not found: ${familyManifest}. Set AIW_QA_FAMILY_MANIFEST to a manifest path ` +
      `from the repository root, for example the public example pack ${PUBLIC_EXAMPLE_MANIFEST}.`,
  )
}

// No agent model: tests use deterministic locators only. The runner starts the
// QA stack and OTLP collector together so the evidence checks use the same run.
const app = {
  url: process.env.APP_URL ?? "http://127.0.0.1:3024",
  command: {
    executable: "bash",
    args: ["apps/app/tests/support/e2e_stack.sh"],
    cwd: "../..",
    env: {
      FRONTEND_MODE: "dev",
      QA_DATABASE_CONTAINER: process.env.QA_DATABASE_CONTAINER ?? "aiw-qa-postgres",
      QA_DATABASE_PORT: process.env.QA_DATABASE_PORT ?? "55433",
      AIW_QA_FAMILY_MANIFEST: familyManifest,
      AIW_MODEL_PROVIDER: process.env.AIW_MODEL_PROVIDER ?? "smoke",
      AIW_TELEMETRY_ENABLED: "true",
      NEXT_PUBLIC_AIW_TELEMETRY_ENABLED: "true",
      AIW_TELEMETRY_OTLP_ENDPOINT: "http://127.0.0.1:4319",
      AIW_TELEMETRY_SAMPLE_RATIO: "1",
    },
    // The runner passes no other host variable. A run on its own database sets
    // both URLs; the test helpers (evidence-readback.ts) read QA_DATABASE_URL too.
    inheritEnv: ["QA_DATABASE_URL", "QA_DATABASE_OWNER_URL"],
    reuseExisting: false,
    // Database start, migrations, the family publish and library seed,
    // then the first `next dev` compile of the app URL.
    startupTimeout: 300_000,
    shutdownTimeout: 30_000,
    log: ".e2e/logs/qa-stack.log",
  },
}

// E2E_CROSS_BROWSER=1 adds Firefox and WebKit targets on the same stack for the
// journeys tagged cross-browser (source frames); select them with --target.
// `npm run test:e2e` (make e2e) ends with that WebKit step on its own stack start.
// Install the engines with `npx @e2e-dev/web install firefox webkit`.
const crossBrowser = process.env.E2E_CROSS_BROWSER === "1"

export default {
  targets: [
    { name: "web", engine: web(), app },
    ...(crossBrowser
      ? [
          { name: "firefox", engine: web({ browser: "firefox" }), app },
          { name: "webkit", engine: web({ browser: "webkit" }), app },
        ]
      : []),
  ],
} satisfies E2EConfig
