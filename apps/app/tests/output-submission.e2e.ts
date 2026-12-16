import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { animationsEnded, rateSelfAssessment } from "./support/candidate-session"
import { append, latestRevision, openFile, openHtmlSession } from "./support/html-formats"
import { adminToken } from "./support/operator-api"

// Submission with the two output_html_v1 deliverables of the html-formats-demo
// sample, reached through the Deliverables slots, then the employer report's
// Markdown of each slot's file. The smoke provider scores the submission. No
// model calls.
const REPO_ROOT = fileURLToPath(new URL("../../../", import.meta.url))
const SLOTS = [
  { label: "Memo", line: "I will present these figures at Thursday’s review.", mark: "Revised West: $1.42M, 11.3% under plan." },
  { label: "Reply email", line: "I will walk through the figures at Thursday’s review.", mark: "The memo has the corrected West figure." },
]

type SavedSlot = { label: string; artifactId: string; title: string; revisionId: string; mark: string }
type SlotReadback = Record<string, string | boolean>
type ReportSummary = { outputs: number; slots: SlotReadback[] }

// The Python reader uses the seed helper's local env and the worker's shared
// admin token; only booleans and counts come back.
async function readEmployerReport(sessionId: string, slots: SavedSlot[]): Promise<ReportSummary> {
  const env = { ...process.env, AIW_API_TOKEN: await adminToken() }
  return new Promise((resolve, reject) => {
    execFile("uv", ["run", "--no-sync", "python", "apps/app/tests/support/output_report_readback.py", sessionId, JSON.stringify(slots)],
      { cwd: REPO_ROOT, env, timeout: 120_000 }, (error, stdout, stderr) => {
        if (error) reject(new Error(stderr.trim().split("\n").at(-1) || "Output report readback failed."))
        else resolve(JSON.parse(stdout) as ReportSummary)
      })
  })
}

test("a candidate submits the file in each Deliverables slot, and the employer report carries each slot's saved revision", { tags: ["html-formats", "evidence"], timeout: 420_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const deliverables = screen.getByRole("region", "Deliverables")
  const saved: SavedSlot[] = []
  for (const slot of SLOTS) {
    // The slot shows its label, then the name of the file linked to it.
    const slotButton = deliverables.getByRole("button", `Change the artifact for ${slot.label}`)
    await expect(slotButton).toBeEnabled({ timeout: 60_000 })
    const title = (await slotButton.textContent())!.slice(slot.label.length).trim()
    const file = await openFile(screen, title)
    await append(file.page.getByText(slot.line), ` ${slot.mark}`)
    await file.viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
    await expect(file.viewer.getByText("Saved · revision 2")).toBeVisible()
    const revision = await latestRevision(app, browser, sessionId, file.artifactId)
    saved.push({ label: slot.label, artifactId: file.artifactId, title, revisionId: revision.revision_id, mark: slot.mark })
  }
  await app.screenshot("output-submission-ready")

  await screen.getByRole("button", "Submit").click()
  const confirm = screen.getByRole("alertdialog", "Submit your deliverables?")
  await expect(confirm.getByRole("listitem")).toHaveText(saved.map((slot) => `${slot.label} — ${slot.title}`))
  await animationsEnded(browser)
  await app.screenshot("output-submission-confirm")
  await confirm.getByRole("button", "Submit now").click()
  await rateSelfAssessment(screen, 120_000)
  await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 120_000 })
  await app.screenshot("output-submission-feedback")

  expect(saved.map((slot) => slot.title)).toEqual(["q3-sales-memo.html", "reply-to-dana.html"])
  expect(await readEmployerReport(sessionId, saved)).toEqual({
    outputs: 2,
    slots: SLOTS.map(({ label }) => ({
      label, inReport: true, submitted: true, markdownOnly: true, title: true, savedRevision: true, markdown: true, ownMark: true, markElsewhere: false,
    })),
  })
})
