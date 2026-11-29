// Fails if lib/aiw/output-html/rule-table.ts is stale relative to the server's
// rule table. Run via `npm run check:output-rules` (used in CI). Node-only.
import { readFileSync } from "node:fs"
import { relative } from "node:path"
import { renderOutputRules, RULES_OUTPUT } from "./generate-output-rules.mjs"

let actual
try {
  actual = readFileSync(RULES_OUTPUT, "utf8")
} catch {
  actual = null
}

if (actual !== renderOutputRules()) {
  console.error(
    `\n${relative(process.cwd(), RULES_OUTPUT)} is out of date with apps/api/app/resources/output_html_rules.json.\n` +
      "Run `npm run generate:output-rules` and commit the result.\n",
  )
  process.exit(1)
}

console.log(`${relative(process.cwd(), RULES_OUTPUT)} is up to date.`)
