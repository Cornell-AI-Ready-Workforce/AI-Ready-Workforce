// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

type PerformanceModule = typeof import("@/lib/aiw/performance")

const TRACE_PARENT = /^00-[0-9a-f]{32}-[0-9a-f]{16}-00$/
const NOW = Date.parse("2026-10-28T12:00:00.000Z")

let visibility: DocumentVisibilityState = "visible"
const listeners: Array<[EventTarget, string, EventListenerOrEventListenerObject]> = []

// A fresh module per test: the queue and the install flag are page state.
async function loadReporting(enabled = true): Promise<PerformanceModule> {
  vi.resetModules()
  vi.stubEnv("NEXT_PUBLIC_AIW_TELEMETRY_ENABLED", enabled ? "true" : "false")
  const reporting = await import("@/lib/aiw/performance")
  reporting.installPerformanceReporting()
  return reporting
}

function setVisibility(next: DocumentVisibilityState) {
  visibility = next
  document.dispatchEvent(new Event("visibilitychange"))
}

function sentBatch(index: number) {
  return JSON.parse(String(vi.mocked(fetch).mock.calls[index][1]?.body))
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame", "performance", "Date"] })
  vi.setSystemTime(NOW)
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
  visibility = "visible"
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => visibility })
  for (const target of [window, document]) {
    const add = target.addEventListener.bind(target)
    vi.spyOn(target, "addEventListener").mockImplementation((type, listener, options) => {
      listeners.push([target, type, listener!])
      add(type, listener, options)
    })
  }
})

afterEach(() => {
  for (const [target, type, listener] of listeners.splice(0)) target.removeEventListener(type, listener)
  Reflect.deleteProperty(document, "visibilityState")
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("performance reporting", () => {
  it("sends one batch of durations, end times and outcomes, with a trace parent only for an action that sent requests", async () => {
    const reporting = await loadReporting()

    const save = reporting.startPerformanceMeasurement("workspace.save")!
    const traceParent = save.traceParent
    expect(traceParent).toMatch(TRACE_PARENT)
    vi.advanceTimersByTime(120)
    save.end("ok")
    const tab = reporting.startPerformanceMeasurement("workspace.tab")!
    vi.advanceTimersByTime(30)
    tab.end("ok")
    tab.end("error")
    expect(fetch).not.toHaveBeenCalled()

    vi.advanceTimersByTime(10_000)

    expect(fetch).toHaveBeenCalledTimes(1)
    const [url, init] = vi.mocked(fetch).mock.calls[0]
    expect(url).toBe("/api/telemetry/performance")
    expect(init).toMatchObject({ method: "POST", keepalive: true, headers: { "Content-Type": "application/json" } })
    expect(sentBatch(0)).toEqual({
      measurements: [
        { operation: "workspace.save", duration_ms: 120, ended_at_ms: NOW + 120, outcome: "ok", trace_parent: traceParent },
        { operation: "workspace.tab", duration_ms: 30, ended_at_ms: NOW + 150, outcome: "ok" },
      ],
    })
  })

  it("sends a full batch at once and never more than twenty measurements in one batch", async () => {
    const reporting = await loadReporting()

    for (let index = 0; index < 21; index += 1) {
      reporting.startPerformanceMeasurement("workspace.tab")!.end("ok")
    }
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(sentBatch(0).measurements).toHaveLength(20)

    vi.advanceTimersByTime(10_000)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(sentBatch(1).measurements).toHaveLength(1)
  })

  it("drops a batch whose send fails instead of sending it again", async () => {
    const reporting = await loadReporting()
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Failed to fetch"))

    reporting.startPerformanceMeasurement("workspace.file")!.end("ok")
    vi.advanceTimersByTime(10_000)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(fetch).toHaveBeenCalledTimes(1)

    reporting.startPerformanceMeasurement("workspace.save")!.end("error")
    vi.advanceTimersByTime(10_000)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(sentBatch(1).measurements).toEqual([
      { operation: "workspace.save", duration_ms: 0, ended_at_ms: NOW + 70_000, outcome: "error" },
    ])
  })

  it("reports an action the page was hidden during as cancelled, keeps its error, and sends the queue on hide", async () => {
    const reporting = await loadReporting()

    const shown = reporting.startPerformanceMeasurement("workspace.file")!
    const failed = reporting.startPerformanceMeasurement("workspace.save")!
    setVisibility("hidden")
    setVisibility("visible")
    shown.end("ok")
    failed.end("error")
    expect(fetch).not.toHaveBeenCalled()

    setVisibility("hidden")

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(sentBatch(0).measurements.map((measurement: { outcome: string }) => measurement.outcome)).toEqual([
      "cancelled",
      "error",
    ])
  })

  it("never reports the load of a page opened in a background tab as a success", async () => {
    visibility = "hidden"
    const reporting = await loadReporting()
    vi.advanceTimersByTime(500)
    setVisibility("visible")

    reporting.startPerformanceMeasurement("workspace.ready", reporting.navigationStartTime())!.end("ok")
    vi.advanceTimersByTime(10_000)

    expect(sentBatch(0).measurements).toEqual([
      { operation: "workspace.ready", duration_ms: 500, ended_at_ms: NOW + 500, outcome: "cancelled" },
    ])
  })

  it("cancels an action still waiting when the user leaves the page, and sends it at once", async () => {
    const reporting = await loadReporting()
    const open = reporting.startPerformanceMeasurement("workspace.file")!
    const traceParent = open.traceParent
    vi.advanceTimersByTime(300)

    window.dispatchEvent(new Event("pagehide"))
    open.end("ok")
    vi.advanceTimersByTime(10_000)

    expect(fetch).toHaveBeenCalledTimes(1)
    expect(sentBatch(0).measurements).toEqual([
      { operation: "workspace.file", duration_ms: 300, ended_at_ms: NOW + 300, outcome: "cancelled", trace_parent: traceParent },
    ])
  })

  it("keeps a one-hour duration and drops a longer one", async () => {
    const reporting = await loadReporting()

    const hour = reporting.startPerformanceMeasurement("workspace.ready", 0)!
    vi.advanceTimersByTime(3_600_000)
    hour.end("ok")
    const stale = reporting.startPerformanceMeasurement("workspace.ready", 0)!
    vi.advanceTimersByTime(1)
    stale.end("ok")
    vi.advanceTimersByTime(10_000)

    expect(sentBatch(0).measurements).toEqual([
      { operation: "workspace.ready", duration_ms: 3_600_000, ended_at_ms: NOW + 3_600_000, outcome: "ok" },
    ])
  })

  it("measures, listens and sends nothing when reporting is disabled", async () => {
    const reporting = await loadReporting(false)

    expect(reporting.startPerformanceMeasurement("workspace.file")).toBeNull()
    reporting.markNavigationStart()
    window.dispatchEvent(new Event("pagehide"))
    vi.advanceTimersByTime(60_000)

    expect(listeners).toEqual([])
    expect(fetch).not.toHaveBeenCalled()
  })
})
