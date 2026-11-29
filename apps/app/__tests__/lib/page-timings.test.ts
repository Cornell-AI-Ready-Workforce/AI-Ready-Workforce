// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

type Timings = typeof import("@/lib/aiw/page-timings")
type Measurement = { operation: string; duration_ms: number; outcome: string; trace_parent?: string }

const FEEDBACK = "/session/s-1/feedback"
const HANDOFF_KEY = "aiw:performance:assessment-results"
let visibility: DocumentVisibilityState = "visible"

// A fresh document: the reporting module and the page timings are page state;
// sessionStorage stays with the tab, as across a full page load.
async function loadDocument(pathname: string, enabled = true): Promise<Timings> {
  vi.resetModules()
  vi.stubEnv("NEXT_PUBLIC_AIW_TELEMETRY_ENABLED", enabled ? "true" : "false")
  const reporting = await import("@/lib/aiw/performance")
  const timings = await import("@/lib/aiw/page-timings")
  reporting.installPerformanceReporting()
  timings.resumeAssessmentResults(pathname)
  timings.startPageTimings(pathname, 0)
  return timings
}

async function paint() {
  vi.advanceTimersToNextFrame()
  await vi.advanceTimersByTimeAsync(1)
}

// A duration that ends at the paint after `ms`: one or two frames later.
const paintedAfter = (ms: number) => expect.toSatisfy((duration: number) => duration > ms && duration <= ms + 33)

// The user leaves the document: its queue is sent at once.
function sent(operation?: string): Measurement[] {
  window.dispatchEvent(new Event("pagehide"))
  return vi
    .mocked(fetch)
    .mock.calls.flatMap(([, init]) => (JSON.parse(String(init?.body)) as { measurements: Measurement[] }).measurements)
    .filter((measurement) => !operation || measurement.operation === operation)
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "performance", "Date"] })
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
  visibility = "visible"
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility })
  sessionStorage.clear()
})

afterEach(() => {
  window.dispatchEvent(new Event("pagehide"))
  Reflect.deleteProperty(document, "visibilityState")
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe("feedback and organization readiness", () => {
  it("ends feedback readiness at the report's paint, or as an error at the unavailable state", async () => {
    let timings = await loadDocument(FEEDBACK)
    vi.advanceTimersByTime(400)
    timings.endResultsTimings("feedback", "ok")
    await paint()
    expect(sent("feedback.ready")).toEqual([
      { operation: "feedback.ready", duration_ms: paintedAfter(400), ended_at_ms: expect.any(Number), outcome: "ok" },
    ])

    vi.mocked(fetch).mockClear()
    timings = await loadDocument(FEEDBACK)
    timings.endResultsTimings("feedback", "error")
    await paint()
    expect(sent("feedback.ready").map((measurement) => measurement.outcome)).toEqual(["error"])
  })

  it("drops feedback readiness when the page opens on a score wait, a scoring wait or human step", async () => {
    const timings = await loadDocument(FEEDBACK)
    timings.noteScoreWait("rate", false)
    timings.endResultsTimings("feedback", "ok")
    await paint()

    expect(sent()).toEqual([])
  })

  it("times each dashboard navigation, cancels one the user leaves before its paint, and drops one a redirect replaces", async () => {
    const timings = await loadDocument("/dashboard")
    vi.advanceTimersByTime(300)
    // The dashboard committed, but the user left before it was painted.
    timings.endPageReady("organization", "ok")
    timings.startPageTimings("/team", performance.now())
    timings.startPageTimings("/dashboard", performance.now())
    timings.startPageTimings("/sign-in", performance.now(), true)
    timings.startPageTimings("/dashboard", performance.now())
    vi.advanceTimersByTime(150)
    timings.endPageReady("organization", "ok")
    timings.endPageReady("organization", "ok")
    await paint()

    expect(sent().map(({ operation, duration_ms, outcome }) => [operation, duration_ms, outcome])).toEqual([
      ["organization.ready", 300, "cancelled"],
      ["organization.ready", paintedAfter(150), "ok"],
    ])
  })

  it("starts nothing for other pages or while reporting is disabled", async () => {
    let timings = await loadDocument("/operator/organizations/org-1/view/dashboard")
    timings.endPageReady("organization", "ok")
    timings = await loadDocument("/dashboard", false)
    timings.endPageReady("organization", "ok")
    await paint()

    expect(sent()).toEqual([])
  })
})

describe("assessment results wait", () => {
  async function submitAndLand(destination = `${FEEDBACK}?score_job_id=job-secret`, landing = FEEDBACK) {
    const workspace = await loadDocument("/session/s-1")
    const submittedAt = performance.now()
    vi.advanceTimersByTime(2_000)
    workspace.handOffAssessmentResults(submittedAt, destination)
    const handOff = sessionStorage.getItem(HANDOFF_KEY)
    window.dispatchEvent(new Event("pagehide"))
    vi.advanceTimersByTime(1_000)
    return { handOff, timings: await loadDocument(landing) }
  }

  it("carries only the submit's start time across the full page load, and ends at the report's paint", async () => {
    const { handOff, timings } = await submitAndLand()
    expect(JSON.parse(handOff!)).toEqual([expect.any(Number), expect.any(Number)])
    expect(handOff).not.toMatch(/s-1|job-secret|session|feedback/)
    expect(sessionStorage.getItem(HANDOFF_KEY)).toBeNull()

    vi.advanceTimersByTime(30_000)
    timings.noteScoreWait("rate", false)
    timings.noteScoreWait("saved", false)
    vi.advanceTimersByTime(30_000)
    timings.endResultsTimings("feedback", "ok")
    await paint()

    expect(sent("assessment.results")).toEqual([
      { operation: "assessment.results", duration_ms: paintedAfter(63_000), ended_at_ms: expect.any(Number), outcome: "ok" },
    ])
  })

  it("survives the redirect to the reflection page and ends at its score, or as an error when scoring failed", async () => {
    const { timings } = await submitAndLand(`${FEEDBACK}?score_job_id=job-1`, "/session/s-1/reflection")
    timings.startPageTimings("/session/s-1/reflection", performance.now(), true)
    timings.endResultsTimings("results", "error")
    await paint()

    expect(sent("assessment.results").map((measurement) => measurement.outcome)).toEqual(["error"])
  })

  it.each([
    ["the report waited on a self-assessment after scoring", (timings: Timings) => timings.noteScoreWait("ready", false)],
    ["the report opened straight from a self-assessment save", (timings: Timings) => timings.noteScoreWait("rate", false)],
    ["the wait stopped polling until a Refresh", (timings: Timings) => timings.noteScoreWait(null, true)],
  ])("drops the wait when %s", async (_case, humanStep) => {
    const { timings } = await submitAndLand()
    humanStep(timings)
    timings.endResultsTimings("feedback", "ok")
    await paint()

    expect(sent("assessment.results")).toEqual([])
  })

  it("drops the wait for a reflection page that shows no score", async () => {
    const { timings } = await submitAndLand(FEEDBACK, "/session/s-1/reflection")
    timings.endResultsTimings("results", null)
    await paint()

    expect(sent()).toEqual([])
  })

  it("cancels the wait when the candidate goes to an unrelated page, even before the report's paint, or leaves", async () => {
    let { timings } = await submitAndLand()
    timings.endResultsTimings("feedback", "ok")
    timings.startPageTimings("/session/s-2", performance.now())
    await paint()
    expect(sent("assessment.results").map((measurement) => measurement.outcome)).toEqual(["cancelled"])

    vi.mocked(fetch).mockClear()
    ;({ timings } = await submitAndLand())
    expect(sent("assessment.results").map((measurement) => measurement.outcome)).toEqual(["cancelled"])
  })

  it("reports a submit the page was hidden during as cancelled, and hands nothing over", async () => {
    const workspace = await loadDocument("/session/s-1")
    const submittedAt = performance.now()
    visibility = "hidden"
    document.dispatchEvent(new Event("visibilitychange"))
    visibility = "visible"
    workspace.handOffAssessmentResults(submittedAt, FEEDBACK)

    expect(sessionStorage.getItem(HANDOFF_KEY)).toBeNull()
    expect(sent("assessment.results").map((measurement) => measurement.outcome)).toEqual(["cancelled"])
  })

  it("hands nothing to a practice page, and ignores a stale or misplaced hand-off", async () => {
    const workspace = await loadDocument("/session/s-1")
    workspace.handOffAssessmentResults(performance.now(), "/practice/ai-use-mirror?session_id=s-1")
    expect(sessionStorage.getItem(HANDOFF_KEY)).toBeNull()

    const { timings } = await submitAndLand(FEEDBACK, "/session/s-1")
    timings.endResultsTimings("feedback", "ok")
    sessionStorage.setItem(HANDOFF_KEY, JSON.stringify([Date.now() - 120_000, Date.now() - 90_000]))
    const late = await loadDocument(FEEDBACK)
    late.endResultsTimings("feedback", "ok")
    await paint()

    expect(sent("assessment.results")).toEqual([])
  })
})
