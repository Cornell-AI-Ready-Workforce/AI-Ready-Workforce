import { execFile } from "node:child_process"
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { promisify } from "node:util"

import { describe, expect, it } from "vitest"

// Lints each fixture at its app-relative path under a temporary root, with the
// scope overrides exported by the real oxlint.config.mts.
const APP = path.resolve(__dirname, "../..")
const OXLINT = path.join(APP, "node_modules/.bin/oxlint")
const CONFIG = pathToFileURL(path.join(APP, "oxlint.config.mts")).href
const COWORK = "components/candidate/cowork/scope-fixture.tsx"

interface Diagnostic { code?: string; message: string; severity: string }

async function scopeErrors(filePath: string, code: string): Promise<string[]> {
  const root = await mkdtemp(path.join(tmpdir(), "aiw-scope-"))
  try {
    await mkdir(path.dirname(path.join(root, filePath)), { recursive: true })
    await writeFile(path.join(root, filePath), code)
    await writeFile(path.join(root, "oxlint.config.mjs"),
      `import { scopeOverrides } from ${JSON.stringify(CONFIG)}\nexport default { categories: { correctness: "off" }, overrides: scopeOverrides }\n`)
    // Oxlint exits 1 when it reports an error; the JSON report is on stdout either way.
    const stdout = await promisify(execFile)(OXLINT, ["-c", "oxlint.config.mjs", "--format", "json", filePath], { cwd: root })
      .then(({ stdout }) => stdout, (error: { stdout?: string }) => error.stdout ?? "")
    const { diagnostics } = JSON.parse(stdout) as { diagnostics: Diagnostic[] }
    const unexpected = diagnostics.filter((diagnostic) => diagnostic.code !== "eslint(no-restricted-imports)")
    if (unexpected.length) throw new Error(`Unexpected diagnostic: ${unexpected[0].message}`)
    return diagnostics.map((diagnostic) => diagnostic.message)
  } finally {
    await rm(root, { recursive: true, force: true })
  }
}

describe("scope import rules", () => {
  it.each([
    ["static cross-scope import", COWORK, `import { FeedbackChat } from "@/components/candidate/feedback-chat"\nexport { FeedbackChat }`],
    ["dynamic cross-scope import", COWORK, `export const load = () => import("@/components/candidate/feedback-chat")`],
    ["lazy cross-scope import", "components/candidate/scope-fixture.tsx",
      `import { lazy } from "react"\nexport const Ops = lazy(() => import("@/components/operator/ops-portal"))`],
    ["shared dynamic import of a scope", "hooks/scope-fixture.ts", `export const load = () => import("@/components/portal/staff-table")`],
    ["exception file importing an unlisted scope module", "hooks/use-staff-management.ts",
      `export const load = () => import("@/components/portal/org-portal")`],
    ["leading parent segment", COWORK, `import FeedbackChat from "../feedback-chat"\nexport default FeedbackChat`],
    ["inner parent segment in export *", COWORK, `export * from "./a/../../feedback-chat"`],
  ])("rejects %s", async (_label, filePath, code) => {
    expect(await scopeErrors(filePath, code)).not.toEqual([])
  })

  it.each([
    ["shared dynamic and lazy imports", COWORK,
      `import { lazy } from "react"\nexport const Chart = lazy(() => import("@/components/ui/chart"))\nexport const load = () => import("recharts")`],
    ["same-scope relative imports", COWORK, `export { ChatThread } from "./chat-thread"\nexport const load = () => import("./deck-preview")`],
    ["listed exceptions, static and dynamic", "hooks/use-staff-management.ts",
      `export { formatDate } from "@/components/portal/portal-format"\nexport const load = () => import("@/components/portal/staff-table")`],
    ["scope modules from a composition root", "app/(candidate)/session/[id]/scope-fixture.tsx",
      `import "@/components/candidate/cowork/chat-thread"\nimport "@/components/candidate/feedback-chat"\nexport const load = () => import("@/components/operator/ops-portal")`],
  ])("allows %s", async (_label, filePath, code) => {
    expect(await scopeErrors(filePath, code)).toEqual([])
  })
})
