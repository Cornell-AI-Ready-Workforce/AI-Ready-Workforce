import { mkdir, writeFile } from "node:fs/promises"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { test, type Browser } from "@e2e-dev/web"
import { expect, type Screen } from "e2e"
import { holdScoringWorker, twoAttemptManifest } from "./support/assessment-controls"
import { openSeededSession, rateSelfAssessment, seedCandidateSession, type FeedbackCondition } from "./support/candidate-session"
import {
  checkPerformanceTrace,
  expectActionTimes,
  installIntakeObserver,
  intakeSends,
  measurementsOf,
  type IntakeMeasurement,
  type IntakeSend,
} from "./support/performance-intake"

// Runs on the public generator-smoke family, and a two-attempt copy of it for
// the control arm, with the stack's smoke provider: no
// external model. Needs
// NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=true in the stack environment and the
// OTLP collector on 4319 (E2E_TELEMETRY_URL overrides it). The intake
// observer records what the page sends, unchanged, across full page loads.
const MANIFEST = "examples/assessments/mint-manifests/generator-smoke/manifest.yaml"
const ASK = "Update decision_memo.md with the owner and next action for each queue case."
const EVIDENCE_DIR = fileURLToPath(new URL("../.e2e/evidence/", import.meta.url))
const DURATION_KEYS = ["duration_ms", "ended_at_ms", "operation", "outcome"]
const VITAL_KEYS = ["ended_at_ms", "operation", "page", "value"]
const PAGES = ["workspace", "feedback", "organization", "results"]

async function submit(screen: Screen) {
  await screen.getByRole("button", "Submit").click()
  await screen.getByRole("button", "Submit now").click()
}

// Every send has 1..20 entries of the fixed wire shape: durations or vitals,
// nothing that names the session, the candidate's words or a URL.
function expectPrivateWire(sends: IntakeSend[], forbidden: string[]) {
  for (const send of sends) {
    const { measurements, ...rest } = JSON.parse(send.body) as { measurements: IntakeMeasurement[] }
    expect(rest).toEqual({})
    expect(measurements.length).toBeGreaterThanOrEqual(1)
    expect(measurements.length).toBeLessThanOrEqual(20)
    for (const value of [...forbidden, "http", "/session/"]) expect(send.body).not.toContain(value)
  }
  for (const measurement of measurementsOf(sends)) {
    if (measurement.operation.startsWith("web.vital.")) {
      expect(Object.keys(measurement).sort()).toEqual(VITAL_KEYS)
      expect(PAGES).toContain(measurement.page)
      expect(measurement.value).toBeGreaterThanOrEqual(0)
      if (measurement.operation !== "web.vital.cls") expect(Number.isInteger(measurement.value)).toBe(true)
    } else {
      expect(Object.keys(measurement).filter((key) => key !== "trace_parent").sort()).toEqual(DURATION_KEYS)
      expect(["ok", "error", "cancelled"]).toContain(measurement.outcome)
    }
  }
}

// The page sends a batch 10 s after its first entry, or when it is hidden.
async function waitForOk(browser: Browser, operations: string[], message: string) {
  await expect.poll(async () => {
    const sent = measurementsOf(await intakeSends(browser))
    return operations.filter((operation) => !sent.some((m) => m.operation === operation && m.outcome === "ok"))
  }, { timeout: 30_000, intervals: [500], message }).toEqual([])
}

async function saveEvidence(name: string, sends: IntakeSend[]) {
  await mkdir(EVIDENCE_DIR, { recursive: true })
  await writeFile(path.join(EVIDENCE_DIR, `${name}-intake.json`), JSON.stringify(sends, null, 2))
}

async function startSession(
  app: Parameters<typeof openSeededSession>[0] & { baseUrl?: string },
  browser: Browser,
  condition: FeedbackCondition,
  manifest = MANIFEST,
) {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour", condition, manifest)
  await browser.setViewport({ width: 1440, height: 900 })
  await installIntakeObserver(browser)
  await openSeededSession(app, browser, seeded)
  return seeded
}

test(
  "an assistant turn, the results wait and the feedback page reach the intake privately",
  { tags: ["telemetry"], timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const startedAt = Date.now()
    const seeded = await startSession(app, browser, "ai_feedback")

    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await composer.fill(ASK)
    await composer.press("Enter")
    await expect(screen.getByText("Document · Updated")).toBeVisible({ timeout: 60_000 })
    await waitForOk(browser, ["workspace.ready", "assistant.first_response", "assistant.complete"], "The workspace sent its load and the turn's timings.")

    // The score job waits in the queue, held, until the candidate's rating is
    // saved and the wait card says so: the report then waits on scoring only.
    // The development server compiles the feedback route before the hold, so
    // the held time is spent on the page, not on the compiler.
    await fetch(new URL(`/session/${seeded.sessionId}/feedback`, app.baseUrl))
    const submittedAt = Date.now()
    const release = await holdScoringWorker()
    let releasedAt = Date.now()
    try {
      await submit(screen)
      await rateSelfAssessment(screen, 20_000)
      await expect(screen.getByText("Self-assessment saved")).toBeVisible({ timeout: 20_000 })
    } finally {
      release()
      releasedAt = Date.now()
    }
    await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 120_000 })
    await app.screenshot("assessment-performance-report")
    // A reload opens the ready report: the feedback page's own readiness.
    await browser.reload()
    await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 60_000 })
    await waitForOk(browser, ["feedback.ready"], "The reloaded feedback page sent its readiness.")
    // Leaving the page sends its Web Vitals.
    await app.open("/")

    const sends = await intakeSends(browser)
    await saveEvidence("assessment-performance", sends)
    const measurements = measurementsOf(sends)
    expectPrivateWire(sends, [seeded.sessionId, ASK])
    expect(sends.filter((send) => send.status !== null).map((send) => send.status), "The intake accepted every batch it answered.")
      .toEqual(sends.filter((send) => send.status !== null).map(() => 204))
    expect(measurements.filter((m) => m.outcome === "error"), "No operation failed.").toEqual([])
    expectActionTimes(measurements, startedAt, Date.now())

    const first = measurements.filter((m) => m.operation === "assistant.first_response")
    const complete = measurements.filter((m) => m.operation === "assistant.complete")
    expect(first, "One first-reply sample.").toHaveLength(1)
    expect(first[0].trace_parent, "The send's trace belongs to its complete timing.").toBeUndefined()
    expect(complete).toHaveLength(1)
    // Both start at the send; rounding can put the later-created one 1 ms short.
    expect(complete[0].duration_ms).toBeGreaterThanOrEqual(first[0].duration_ms! - 1)

    // One results wait, from the submit across the full page load to the report,
    // covering the held queue time.
    const results = measurements.filter((m) => m.operation === "assessment.results")
    expect(results.map((m) => m.outcome)).toEqual(["ok"])
    expect(results[0].duration_ms).toBeGreaterThanOrEqual(releasedAt - submittedAt - 1_000)
    expect(results[0].duration_ms).toBeLessThanOrEqual(Date.now() - submittedAt)

    // One sample of each vital per document: one workspace load, two feedback loads.
    const vitals = measurements.filter((m) => m.operation.startsWith("web.vital."))
    expect(vitals.some((m) => m.operation === "web.vital.lcp" && m.page === "workspace")).toBe(true)
    expect(vitals.some((m) => m.operation === "web.vital.lcp" && m.page === "feedback")).toBe(true)
    for (const [page, documents] of [["workspace", 1], ["feedback", 2]] as const) {
      for (const operation of ["web.vital.lcp", "web.vital.inp", "web.vital.cls"]) {
        expect(vitals.filter((m) => m.page === page && m.operation === operation).length).toBeLessThanOrEqual(documents)
      }
    }

    await checkPerformanceTrace([complete[0].trace_parent!], [seeded.sessionId, ASK])
  },
)

test(
  "the control arm's reflection, which waits on the self-assessment, reports no results wait",
  { tags: ["telemetry"], timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const startedAt = Date.now()
    // Only Task 1 of a two-attempt run opens the reflection.
    const seeded = await startSession(app, browser, "self_reflection", await twoAttemptManifest())
    await expect(screen.getByRole("textbox", "Ask the AI Assistant")).toBeVisible({ timeout: 60_000 })

    await submit(screen)
    // This family shows no score, so the reflection opens only after the rating.
    await expect(screen.getByText("Your feedback is ready")).toBeVisible({ timeout: 120_000 })
    await rateSelfAssessment(screen, 20_000)
    await expect(screen.getByRole("heading", "Reflect on Task 1")).toBeVisible({ timeout: 120_000 })
    await app.screenshot("assessment-performance-reflection")
    // The vitals name the page the document loaded: the reflection page when the
    // server redirected the request, the feedback page when the page redirected.
    const loadedPath = await browser.evaluate(() => new URL(performance.getEntriesByType("navigation")[0].name).pathname)
    await app.open("/")

    const sends = await intakeSends(browser)
    await saveEvidence("reflection-performance", sends)
    const measurements = measurementsOf(sends)
    expectPrivateWire(sends, [seeded.sessionId])
    expectActionTimes(measurements, startedAt, Date.now())
    expect(measurements.filter((m) => m.operation === "assessment.results"), "A wait a human step held up is not reported.").toEqual([])
    if (loadedPath.endsWith("/reflection")) {
      expect(measurements.some((m) => m.operation === "web.vital.lcp" && m.page === "results")).toBe(true)
    }
    expect(measurements.some((m) => m.operation === "feedback.ready"), "The withheld feedback page never counts as ready.").toBe(false)
  },
)
