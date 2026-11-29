import { readFileSync } from "node:fs"
import { join } from "node:path"

import { describe, expect, it } from "vitest"

describe("Next build TypeScript configs", () => {
  it("keeps root fonts local so offline builds do not fetch Google Fonts", () => {
    const layout = readFileSync(join(process.cwd(), "app/layout.tsx"), "utf8")
    const globals = readFileSync(join(process.cwd(), "app/globals.css"), "utf8")

    expect(layout).not.toContain("next/font/google")
    expect(globals).toContain("--font-sans:")
    expect(globals).toContain("--font-geist-mono:")
  })
})
