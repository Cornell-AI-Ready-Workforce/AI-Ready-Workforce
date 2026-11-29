// Fails if lib/aiw/api-schema.d.ts is stale relative to the canonical OpenAPI
// document. Run via `npm run check:api-types` (used in CI). Node-only.
import { readFileSync } from "node:fs"
import { relative } from "node:path"
import { renderApiTypes } from "./generate-api-types.mjs"
import { OUTPUT_PATH } from "./api-types.config.mjs"

const expected = await renderApiTypes()

let actual
try {
  actual = readFileSync(OUTPUT_PATH, "utf8")
} catch {
  actual = null
}

if (actual !== expected) {
  const rel = relative(process.cwd(), OUTPUT_PATH)
  console.error(
    `\n${rel} is out of date with contracts/api/openapi.yaml.\n` +
      `Run \`npm run generate:api-types\` and commit the result.\n`,
  )
  process.exit(1)
}

console.log(`${relative(process.cwd(), OUTPUT_PATH)} is up to date.`)
