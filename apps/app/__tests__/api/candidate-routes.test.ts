import { describe, expect, it } from "vitest"
import { existsSync, readdirSync } from "node:fs"
import { join, relative } from "node:path"

import { appPath } from "../test-paths"

const candidateApiRoot = appPath("app/api/candidate")

function collectRouteFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) return collectRouteFiles(path)
    return entry.name === "route.ts" ? [relative(candidateApiRoot, path)] : []
  })
}

describe("candidate API routing", () => {
  it("does not expose a wildcard fallback route", () => {
    expect(existsSync(join(candidateApiRoot, "[...path]", "route.ts"))).toBe(false)
  })

  it("defines explicit route handlers for every supported candidate endpoint", () => {
    const expectedRoutes = [
      "[sessionId]/debrief/route.ts",
      "[sessionId]/events/route.ts",
      "[sessionId]/feedback-chat/messages/route.ts",
      "[sessionId]/feedback-chat/route.ts",
      "[sessionId]/feedback-instance/[instanceId]/displayed/route.ts",
      "[sessionId]/scoring-job/route.ts",
      "[sessionId]/self-assessment/route.ts",
      "[sessionId]/timebox/pause/route.ts",
      "[sessionId]/timebox/resume/route.ts",
      "[sessionId]/workspace/artifacts/[artifactId]/revisions/route.ts",
      "[sessionId]/workspace/artifacts/[artifactId]/revisions/[revisionId]/restore/route.ts",
      "[sessionId]/workspace/artifacts/[artifactId]/route.ts",
      "[sessionId]/workspace/artifacts/[artifactId]/views/route.ts",
      "[sessionId]/workspace/artifacts/route.ts",
      "[sessionId]/workspace/assistant/turn/route.ts",
      "[sessionId]/workspace/assistant/turn/cancel/route.ts",
      "[sessionId]/workspace/conversation/route.ts",
      "[sessionId]/workspace/context/[contextItemId]/route.ts",
      "[sessionId]/workspace/context/route.ts",
      "[sessionId]/workspace/deliverables/[deliverableKey]/selection/route.ts",
      "[sessionId]/workspace/dictation/transcribe/route.ts",
      "[sessionId]/workspace/messages/route.ts",
      "[sessionId]/workspace/progress/route.ts",
    ]

    expect(collectRouteFiles(join(candidateApiRoot, "[sessionId]")).sort()).toEqual(
      expectedRoutes.sort(),
    )
  })
})
