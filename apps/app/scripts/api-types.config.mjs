// Shared config for the API-types generate/check scripts.
// Generated output is written by generate-api-types.mjs and verified by
// check-api-types.mjs; both import this module so they stay in lockstep.
import { fileURLToPath, pathToFileURL } from "node:url"
import { dirname, resolve } from "node:path"

const here = dirname(fileURLToPath(import.meta.url))

// contracts/api/openapi.yaml is proven equal to the live /openapi.json by
// apps/api/scripts/check_openapi_sync.py; it is the source of truth here.
export const SCHEMA_INPUT = pathToFileURL(resolve(here, "../../../contracts/api/openapi.yaml"))
export const OUTPUT_PATH = resolve(here, "../lib/aiw/api-schema.d.ts")

// Alphabetized keys give a stable, order-independent diff on every run.
export const OPENAPI_TS_OPTIONS = { alphabetize: true }
