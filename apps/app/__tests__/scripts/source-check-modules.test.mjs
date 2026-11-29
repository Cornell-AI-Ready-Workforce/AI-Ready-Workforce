import { spawnSync } from "node:child_process"
import { resolve } from "node:path"

import { describe, expect, it } from "vitest"

const APP_ROOT = resolve(import.meta.dirname, "../..")

// Vitest resolves "@/" and extensionless imports itself, so only a plain Node
// process shows whether the source check's hooks load the app modules.
describe("source check modules", () => {
  it("load under plain Node with the app's @/ and extensionless imports", () => {
    const result = spawnSync(process.execPath, ["--input-type=module", "-e", [
      'const loaded = await import("./scripts/source-check-modules.mjs")',
      "console.log(typeof loaded.buildSourceSrcdoc, typeof loaded.SOURCE_FRAME_BRIDGE_SCRIPT)",
    ].join("\n")], { cwd: APP_ROOT, encoding: "utf8" })

    expect(result.stderr).not.toContain("ERR_MODULE_NOT_FOUND")
    expect(result.status).toBe(0)
    expect(result.stdout.trim()).toBe("function string")
  })
})
