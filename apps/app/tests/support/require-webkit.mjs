// The default e2e run ends with a WebKit step for the journeys tagged
// cross-browser (L635). A missing WebKit fails here, before any stack starts,
// instead of a download in the middle of the run.
import { existsSync } from "node:fs"
import { createRequire } from "node:module"

const require = createRequire(import.meta.url)
// The playwright-core that the e2e web engine pins, so the path is the engine's own.
const { webkit } = createRequire(require.resolve("@e2e-dev/web"))("playwright-core")
const executable = webkit.executablePath()
if (!existsSync(executable)) {
  console.error(`[e2e] WebKit is not installed at ${executable}. Install it with: npx @e2e-dev/web install webkit`)
  process.exit(1)
}
