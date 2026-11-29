import { afterAll, vi } from "vitest"

// Test files share a worker (isolate: false). Vitest resets mocks between
// files but keeps evaluated modules, so an app module would keep the mocks and
// module state of the first file that imported it. Re-evaluate app modules for
// each file; node_modules packages and the test environment stay shared.
vi.resetModules()

const env = { ...process.env }

afterAll(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  for (const key of Object.keys(process.env)) {
    if (!(key in env)) delete process.env[key]
  }
  Object.assign(process.env, env)
})
