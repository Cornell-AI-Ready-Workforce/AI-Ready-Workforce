// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, render } from "@testing-library/react"

const { useReportWebVitals } = vi.hoisted(() => ({ useReportWebVitals: vi.fn() }))
vi.mock("next/web-vitals", () => ({ useReportWebVitals }))

type Vitals = typeof import("@/lib/aiw/web-vitals")
type Reporting = typeof import("@/lib/aiw/performance")

// The fields the installed web-vitals reports, including the ones that must
// never leave the browser.
function metric(name: string, value: number, overrides: Record<string, unknown> = {}) {
  return {
    name,
    value,
    delta: value,
    id: "v6-1793245179399-5551234567890",
    rating: "poor",
    navigationType: "navigate",
    navigationId: 1,
    navigationURL: "https://app.test/session/secret-session?token=secret-token",
    navigationStartTime: 0,
    entries: [{ startTime: 900, element: "div#secret-element", url: "https://app.test/secret.png" }],
    attribution: { target: "secret-target" },
    ...overrides,
  }
}

async function load(enabled = true): Promise<Vitals & Reporting> {
  vi.resetModules()
  vi.stubEnv("NEXT_PUBLIC_AIW_TELEMETRY_ENABLED", enabled ? "true" : "false")
  const reporting = await import("@/lib/aiw/performance")
  reporting.installPerformanceReporting()
  return { ...reporting, ...(await import("@/lib/aiw/web-vitals")) }
}

function sentBodies(): string[] {
  window.dispatchEvent(new Event("pagehide"))
  return vi.mocked(fetch).mock.calls.map(([, init]) => String(init?.body))
}

const sent = () => sentBodies().flatMap((body) => (JSON.parse(body) as { measurements: unknown[] }).measurements)

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
})

afterEach(() => {
  cleanup()
  window.dispatchEvent(new Event("pagehide"))
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  useReportWebVitals.mockClear()
})

describe("Core Web Vitals", () => {
  it("sends each vital with its unit, page group and end time only", async () => {
    const vitals = await load()
    vitals.reportWebVital(metric("LCP", 1834.6))
    vitals.reportWebVital(metric("INP", 216))
    vitals.reportWebVital(metric("CLS", 0.0731, { navigationURL: "https://app.test/session/s/feedback" }))

    const bodies = sentBodies()
    expect(JSON.parse(bodies[0]).measurements).toEqual([
      { operation: "web.vital.lcp", value: 1835, page: "workspace", ended_at_ms: expect.any(Number) },
      { operation: "web.vital.inp", value: 216, page: "workspace", ended_at_ms: expect.any(Number) },
      { operation: "web.vital.cls", value: 0.0731, page: "feedback", ended_at_ms: expect.any(Number) },
    ])
    expect(bodies.join()).not.toMatch(/secret|v6-|poor|https?:/)
  })

  it("keeps the first report of a vital the library reports again when the page is hidden", async () => {
    const vitals = await load()
    vitals.reportWebVital(metric("CLS", 0.05))
    vitals.reportWebVital(metric("CLS", 0.21))
    vitals.reportWebVital(metric("INP", 120))
    vitals.reportWebVital(metric("INP", 480))

    expect(sent()).toEqual([
      expect.objectContaining({ operation: "web.vital.cls", value: 0.05 }),
      expect.objectContaining({ operation: "web.vital.inp", value: 120 }),
    ])
  })

  it("sends no vital of a later page: a soft navigation, a restore from the back/forward cache, or entries after an App Router navigation", async () => {
    const vitals = await load()
    vitals.reportWebVital(metric("LCP", 900, { navigationType: "soft-navigation" }))
    vitals.reportWebVital(metric("INP", 300, { navigationType: "back-forward-cache" }))
    vi.spyOn(performance, "now").mockReturnValue(1_000)
    vitals.markNavigationStart()
    vitals.reportWebVital(metric("CLS", 0.3, { entries: [{ startTime: 400 }, { startTime: 1_200 }] }))
    // The first input ended the load's LCP before the navigation it started.
    vitals.reportWebVital(metric("LCP", 950, { entries: [{ startTime: 950 }] }))

    expect(sent()).toEqual([expect.objectContaining({ operation: "web.vital.lcp", value: 950 })])
  })

  it("sends nothing for a page outside the four groups, or while reporting is disabled", async () => {
    let vitals = await load()
    vitals.reportWebVital(metric("LCP", 900, { navigationURL: "https://app.test/practice/ai-use-mirror" }))
    vitals.reportWebVital(metric("INP", 120, { navigationURL: undefined }))
    vitals.reportWebVital(metric("TTFB", 80))
    vitals = await load(false)
    vitals.reportWebVital(metric("LCP", 900))

    expect(sent()).toEqual([])
  })

  it("registers no observer while reporting is disabled", async () => {
    await load(false)
    const { WebVitals } = await import("@/components/web-vitals")
    render(<WebVitals />)
    expect(useReportWebVitals).not.toHaveBeenCalled()
  })
})
