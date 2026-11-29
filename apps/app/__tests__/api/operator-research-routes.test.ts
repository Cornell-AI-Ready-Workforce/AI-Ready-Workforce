import { readdirSync } from "node:fs"
import { describe, expect, it } from "vitest"

import { appPath } from "../test-paths"

describe("operator research export routing", () => {
  it("defines only the submission, status, and download routes", () => {
    const root = appPath("app/api/operator/organizations/[id]/assessment-runs/[runId]/research-export")
    const expectedRoutes = [
      "[kind]/route.ts",
      "jobs/[jobId]/route.ts",
      "jobs/[jobId]/download/route.ts",
    ]
    expect(readdirSync(root, { recursive: true, encoding: "utf8" }).filter((path) => path.endsWith("route.ts")).sort())
      .toEqual(expectedRoutes.sort())
  })
})
