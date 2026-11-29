// Operational performance measurements of the candidate and organization
// surfaces. They go to the same-origin intake as durations, end times,
// outcomes and fixed page groups only: no URLs, ids, content, or error text.
// They are not candidate telemetry; the research events stay in
// use-candidate-telemetry and never share this queue.

export type PerformanceOperation =
  | "workspace.ready"
  | "workspace.tab"
  | "workspace.file"
  | "workspace.save"
  | "workspace.sheet"
  | "assistant.first_response"
  | "assistant.complete"
  | "assessment.results"
  | "feedback.ready"
  | "organization.ready"

export type PerformanceOutcome = "ok" | "error" | "cancelled"

// The page groups a Web Vital or a page timing may name.
export type PerformancePage = "workspace" | "feedback" | "organization" | "results"

export type WebVitalOperation = "web.vital.lcp" | "web.vital.inp" | "web.vital.cls"

type DurationEntry = {
  operation: PerformanceOperation
  duration_ms: number
  // Epoch ms of the end, so the server places the action where it happened,
  // not where its batch arrived. A performance timestamp only.
  ended_at_ms: number
  outcome: PerformanceOutcome
  trace_parent?: string
}

// LCP and INP in ms; CLS has no unit. No outcome and no trace parent.
export type WebVitalEntry = {
  operation: WebVitalOperation
  value: number
  page: PerformancePage
  ended_at_ms: number
}

export type PerformanceMeasurement = {
  // W3C traceparent for the requests of this action, made on first read. Its
  // flags are 00: the server decides sampling. A measurement whose action sent
  // no request reports no trace parent.
  readonly traceParent: string
  readonly ended: boolean
  // The first end wins; later calls change nothing.
  end: (outcome: PerformanceOutcome) => void
  // Ends once the browser has painted the committed content.
  endAfterPaint: (outcome: PerformanceOutcome) => void
  // Ends with no report: the action turned out not to be the operation
  // measured, such as a wait that a human step held up.
  drop: () => void
}

const INTAKE_PATH = "/api/telemetry/performance"
const MAX_BATCH = 20
// The intake's limit; it covers a scoring wait.
const MAX_DURATION_MS = 3_600_000
const FLUSH_DELAY_MS = 10_000

let queue: Array<DurationEntry | WebVitalEntry> = []
let flushTimer: ReturnType<typeof setTimeout> | null = null
const pending = new Set<PerformanceMeasurement>()
let installed = false
let lastHiddenAt = Number.NEGATIVE_INFINITY
// Start of the latest App Router navigation; 0 (the time origin) for the
// document load itself. The first one ends what the document load describes.
let navigationStartedAt = 0
let firstRouterNavigationAt: number | null = null

// Next.js inlines the NEXT_PUBLIC_ value at build time, so a disabled build
// stops every call here.
export function performanceReportingEnabled(): boolean {
  return process.env.NEXT_PUBLIC_AIW_TELEMETRY_ENABLED === "true"
}

// The page group of an app path; null for every other path.
export function performancePageOf(pathname: string): PerformancePage | null {
  if (pathname === "/dashboard") return "organization"
  const session = /^\/session\/[^/]+(?:\/(feedback|reflection))?\/?$/.exec(pathname)
  if (!session) return null
  return session[1] === "feedback" ? "feedback" : session[1] === "reflection" ? "results" : "workspace"
}

function randomHex(bytes: number): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (byte) => byte.toString(16).padStart(2, "0")).join("")
}

// The trace id starts with the current Unix seconds in 8 hex digits, then 12
// random bytes: the X-Ray format, which its exporter accepts even with trace
// id timestamp validation on. The span id is 8 random bytes.
function newTraceParent(): string {
  const seconds = Math.floor(Date.now() / 1000).toString(16).padStart(8, "0")
  return `00-${seconds}${randomHex(12)}-${randomHex(8)}-00`
}

function send(batch: Array<DurationEntry | WebVitalEntry>): void {
  // One attempt per batch: a failed send is dropped, never retried.
  void fetch(INTAKE_PATH, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ measurements: batch }),
    keepalive: true,
  }).catch(() => {})
}

function flush(): void {
  if (flushTimer !== null) {
    clearTimeout(flushTimer)
    flushTimer = null
  }
  if (queue.length === 0) return
  const batch = queue
  queue = []
  send(batch)
}

function enqueue(entry: DurationEntry | WebVitalEntry): void {
  queue.push(entry)
  if (queue.length >= MAX_BATCH) {
    flush()
    return
  }
  flushTimer ??= setTimeout(flush, FLUSH_DELAY_MS)
}

export function enqueueWebVital(entry: WebVitalEntry): void {
  if (performanceReportingEnabled()) enqueue(entry)
}

// Called once from instrumentation-client.ts, before hydration, so a page
// that opens in a background tab is already known to have been hidden.
export function installPerformanceReporting(): void {
  if (!performanceReportingEnabled() || installed) return
  installed = true
  if (document.visibilityState === "hidden") lastHiddenAt = performance.now()
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "hidden") return
    lastHiddenAt = performance.now()
    // A hidden page can be discarded without a pagehide.
    flush()
  })
  // The user left: an action still waiting did not finish for them.
  window.addEventListener("pagehide", () => {
    for (const measurement of [...pending]) measurement.end("cancelled")
    flush()
  })
}

export function markNavigationStart(): void {
  if (!performanceReportingEnabled()) return
  navigationStartedAt = performance.now()
  firstRouterNavigationAt ??= navigationStartedAt
}

export function navigationStartTime(): number {
  return navigationStartedAt
}

// When the document stopped showing only the page it loaded; null until then.
export function firstRouterNavigationTime(): number | null {
  return firstRouterNavigationAt
}

// A hidden page throttles timers and rendering, so time it spent hidden is
// not a success time.
export function pageHiddenSince(startTime: number): boolean {
  return document.visibilityState === "hidden" || lastHiddenAt >= startTime
}

// Returns null when reporting is disabled, so callers pay one guard and send
// no trace header. `startTime` lets a measurement begin at an earlier moment,
// such as the navigation that loads the page.
export function startPerformanceMeasurement(
  operation: PerformanceOperation,
  startTime: number = performance.now(),
): PerformanceMeasurement | null {
  if (!performanceReportingEnabled()) return null
  let ended = false
  let paintScheduled = false
  let traceParent: string | undefined
  const measurement: PerformanceMeasurement = {
    get traceParent() {
      traceParent ??= newTraceParent()
      return traceParent
    },
    get ended() {
      return ended
    },
    end(outcome) {
      if (ended) return
      ended = true
      pending.delete(measurement)
      const duration = Math.round(performance.now() - startTime)
      // Outside the intake range the value is dropped, not clamped.
      if (!Number.isFinite(duration) || duration < 0 || duration > MAX_DURATION_MS) return
      enqueue({
        operation,
        duration_ms: duration,
        ended_at_ms: Date.now(),
        outcome: outcome === "ok" && pageHiddenSince(startTime) ? "cancelled" : outcome,
        ...(traceParent ? { trace_parent: traceParent } : {}),
      })
    },
    endAfterPaint(outcome) {
      if (ended || paintScheduled) return
      paintScheduled = true
      // The frame callback runs before the paint; the task after it runs once
      // the frame is on screen. A hidden page runs neither until it is shown.
      requestAnimationFrame(() => {
        setTimeout(() => measurement.end(outcome), 0)
      })
    },
    drop() {
      ended = true
      pending.delete(measurement)
    },
  }
  pending.add(measurement)
  return measurement
}
