import { mkdir, writeFile } from "node:fs/promises"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { append } from "./support/html-formats"
import {
  checkPerformanceTrace,
  expectActionTimes,
  installIntakeObserver,
  intakeSends,
  measurementsOf,
  type IntakeSend,
} from "./support/performance-intake"

// Runs on the public generator-smoke family the qa-stack bootstrap publishes,
// with one post-tour session, and saves its decision memo, an output_html_v1
// page. No model calls. Needs
// NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=true in the stack environment and the
// OTLP collector on 4319 (E2E_TELEMETRY_URL overrides it).
const MANIFEST = "examples/assessments/mint-manifests/generator-smoke/manifest.yaml"
const MEMO = "decision_memo.md"
const OPERATIONS = ["workspace.ready", "workspace.file", "workspace.tab", "workspace.save"]
const SAVED_TEXT = "Performance probe 4f81: the manager review owner is confirmed."
const EVIDENCE_DIR = fileURLToPath(new URL("../.e2e/evidence/", import.meta.url))

test(
  "workspace load, file open, tab switches and a save reach the intake and the collector",
  { tags: ["telemetry"], timeout: 240_000 },
  async ({ app, screen, browser }) => {
    const startedAt = Date.now()
    const seeded = await seedCandidateSession(app.baseUrl, "post-tour", "ai_feedback", MANIFEST)
    await browser.setViewport({ width: 1440, height: 900 })
    await installIntakeObserver(browser)
    await openSeededSession(app, browser, seeded)

    // Load: the Files rows are enabled once the first live state has loaded.
    const files = screen.getByRole("complementary", "Files & activity")
    await expect(files).toBeVisible({ timeout: 60_000 })
    const output = files.getByRole("button", `Open ${MEMO}`)
    await expect(output).toBeEnabled({ timeout: 60_000 })

    // File open.
    await output.click()
    const viewer = screen.getByRole("region", MEMO)
    await expect(viewer.getByRole("heading", MEMO)).toBeVisible()

    // Tab switches: Work, the editable Output's editor, then History and back.
    await expect(viewer.getByRole("tab", "Work")).toBeVisible()
    await viewer.getByRole("tab", "History").click()
    await expect(viewer.getByRole("tabpanel", { visible: true }).first()).toContainText(/Revision \d+/)
    await viewer.getByRole("tab", "Work").click()

    // Save: text typed at the end of the first heading on the memo's output page.
    const saved = viewer.getByText(/^Saved · revision \d+$/)
    await expect(saved).toBeVisible()
    const revision = Number((await saved.textContent())!.match(/\d+$/)![0])
    await append(viewer.getByTestId("output-page").getByRole("heading").first(), ` ${SAVED_TEXT}`)
    await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
    await expect(viewer.getByText(`Saved · revision ${revision + 1}`)).toBeVisible({ timeout: 30_000 })
    await app.screenshot("workspace-performance-saved")

    // The page sends each batch 10 s after its first measurement.
    let sends: IntakeSend[] = []
    await expect.poll(async () => {
      sends = await intakeSends(browser)
      const okOperations = new Set(measurementsOf(sends).filter((m) => m.outcome === "ok").map((m) => m.operation))
      return sends.some((send) => send.status === null) ? OPERATIONS : OPERATIONS.filter((operation) => !okOperations.has(operation))
    }, { timeout: 30_000, intervals: [500], message: "The page sent an ok sample of every workspace operation." }).toEqual([])

    const measurements = measurementsOf(sends)
    await mkdir(EVIDENCE_DIR, { recursive: true })
    await writeFile(path.join(EVIDENCE_DIR, "workspace-performance-intake.json"), JSON.stringify(sends, null, 2))
    await writeFile(path.join(EVIDENCE_DIR, "workspace-performance-page.txt"), await browser.evaluate(() => document.body.innerText))

    expect(sends.map((send) => send.status), "The intake accepted every batch.").toEqual(sends.map(() => 204))
    expect(measurements.filter((m) => m.outcome === "error"), "No workspace operation failed.").toEqual([])
    expectActionTimes(measurements, startedAt, Date.now())
    const save = measurements.find((m) => m.operation === "workspace.save" && m.outcome === "ok")!
    expect(save.trace_parent).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-00$/)

    await checkPerformanceTrace([save.trace_parent!], [seeded.sessionId, SAVED_TEXT])
  },
)
