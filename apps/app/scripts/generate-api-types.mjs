// Regenerates lib/aiw/api-schema.d.ts from the canonical OpenAPI document.
// Run via `npm run generate:api-types`. Never hand-edit the output.
import { writeFileSync } from "node:fs"
import { pathToFileURL } from "node:url"
import openapiTS, { astToString, COMMENT_HEADER } from "openapi-typescript"
import { SCHEMA_INPUT, OUTPUT_PATH, OPENAPI_TS_OPTIONS } from "./api-types.config.mjs"

export async function renderApiTypes() {
  const ast = await openapiTS(SCHEMA_INPUT, OPENAPI_TS_OPTIONS)
  return COMMENT_HEADER + astToString(ast)
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const output = await renderApiTypes()
  writeFileSync(OUTPUT_PATH, output)
  console.log(`Wrote ${OUTPUT_PATH}`)
}
