// Page timings that a navigation starts (lib/aiw/performance): the feedback
// and organization pages' readiness, and the results wait of an accepted
// assessment submit. They exclude human steps: a wait that a
// self-assessment, a Refresh or the in-page preflight holds up is dropped, not
// reported.

import {
  pageHiddenSince,
  performancePageOf,
  performanceReportingEnabled,
  startPerformanceMeasurement,
  type PerformanceMeasurement,
  type PerformanceOutcome,
} from "./performance"

type ReadyPage = "feedback" | "organization"
type ResultsPage = "feedback" | "results"

const READY_OPERATIONS = { feedback: "feedback.ready", organization: "organization.ready" } as const
// The submit's full page load must start within this time of the hand-off.
const HANDOFF_WINDOW_MS = 60_000
const HANDOFF_KEY = "aiw:performance:assessment-results"

// A timing stays owned until the next navigation replaces it, so a navigation
// before its scheduled paint still cancels it. `settling`: its paint is
// scheduled, and nothing but a cancellation may change it.
type Owned = { measurement: PerformanceMeasurement; settling: boolean }
let pageReady: (Owned & { page: ReadyPage }) | null = null
// `rating`: a self-assessment the candidate has not saved is on screen.
let resultsWait: (Owned & { rating: boolean }) | null = null

function settle(owner: Owned, outcome: PerformanceOutcome): void {
  owner.settling = true
  owner.measurement.endAfterPaint(outcome)
}

const isResultsPage = (page: string | null): page is ResultsPage => page === "feedback" || page === "results"

// At the document load (start time 0) and at each App Router navigation. A
// navigation ends a page timing that did not finish: the user left it. A
// redirect replaces a page the user did not leave, so its timing is dropped.
// The results wait goes on to a feedback or results page only.
export function startPageTimings(pathname: string, startTime: number, redirect = false): void {
  if (!performanceReportingEnabled()) return
  const page = performancePageOf(pathname)
  const leave = (measurement: PerformanceMeasurement | undefined) =>
    redirect ? measurement?.drop() : measurement?.end("cancelled")
  leave(pageReady?.measurement)
  pageReady = null
  if (!isResultsPage(page)) {
    leave(resultsWait?.measurement)
    resultsWait = null
  }
  if (page === "feedback" || page === "organization") {
    const measurement = startPerformanceMeasurement(READY_OPERATIONS[page], startTime)
    pageReady = measurement ? { page, measurement, settling: false } : null
  }
}

// An accepted submit hands its results wait to the page the browser loads
// next. Only its start time crosses the load, in this tab's sessionStorage.
// A page hidden since the submit reports the wait as cancelled here instead.
export function handOffAssessmentResults(startTime: number, destination: string): void {
  if (!performanceReportingEnabled()) return
  if (!isResultsPage(performancePageOf(new URL(destination, location.href).pathname))) return
  if (pageHiddenSince(startTime)) {
    startPerformanceMeasurement("assessment.results", startTime)?.end("cancelled")
    return
  }
  try {
    sessionStorage.setItem(HANDOFF_KEY, JSON.stringify([performance.timeOrigin + startTime, Date.now()]))
  } catch {
    // Without storage this wait is not measured.
  }
}

// At the document load, before startPageTimings: takes the hand-off once,
// for a feedback or results page that loaded soon after it.
export function resumeAssessmentResults(pathname: string): void {
  if (!performanceReportingEnabled()) return
  let handOff: unknown
  try {
    handOff = JSON.parse(sessionStorage.getItem(HANDOFF_KEY) ?? "null")
    sessionStorage.removeItem(HANDOFF_KEY)
  } catch {
    return
  }
  if (!Array.isArray(handOff) || !isResultsPage(performancePageOf(pathname))) return
  const [startedAt, handedOffAt] = handOff
  if (typeof startedAt !== "number" || typeof handedOffAt !== "number") return
  if (Math.abs(performance.timeOrigin - handedOffAt) > HANDOFF_WINDOW_MS) return
  const measurement = startPerformanceMeasurement("assessment.results", startedAt - performance.timeOrigin)
  resultsWait = measurement ? { measurement, rating: false, settling: false } : null
}

// Callback-ref body for a page's first usable commit, or its error state.
export function endPageReady(page: ReadyPage, outcome: PerformanceOutcome): void {
  if (pageReady?.page === page && !pageReady.settling) settle(pageReady, outcome)
}

// Callback-ref body for each commit of a score wait card. A wait card is not
// the feedback page's content, so feedback readiness is dropped. A
// self-assessment that the report waits on once scoring ended, or a wait that
// stopped polling until a Refresh, puts a human step in the results wait.
export function noteScoreWait(selfAssessment: "rate" | "ready" | "saved" | "error" | null, timedOut: boolean): void {
  if (pageReady?.page === "feedback" && !pageReady.settling) {
    pageReady.measurement.drop()
    pageReady = null
  }
  if (!resultsWait || resultsWait.settling) return
  if (selfAssessment === "ready" || timedOut) {
    resultsWait.measurement.drop()
    resultsWait = null
  } else if (selfAssessment === "rate" || selfAssessment === "saved") {
    resultsWait.rating = selfAssessment === "rate"
  }
}

// Callback-ref body for the first commit of the feedback report or the
// reflection's score (ok), or their unavailable state (error); null for a
// results page with no score. A report that opened straight from a
// self-assessment save may include the candidate's rating time, so it is
// dropped.
export function endResultsTimings(page: ResultsPage, outcome: "ok" | "error" | null): void {
  if (page === "feedback" && outcome) endPageReady(page, outcome)
  if (!resultsWait || resultsWait.settling) return
  if (outcome !== null && !(outcome === "ok" && resultsWait.rating)) {
    settle(resultsWait, outcome)
    return
  }
  resultsWait.measurement.drop()
  resultsWait = null
}
