import { afterEach, expect, it, vi } from "vitest"

const { enabled, mark, start } = vi.hoisted(() => ({ enabled: { value: false }, mark: vi.fn(), start: vi.fn() }))
vi.mock("@/lib/aiw/performance", () => ({
  installPerformanceReporting: () => {}, performanceReportingEnabled: () => enabled.value,
  markNavigationStart: mark, navigationStartTime: () => 42,
}))
vi.mock("@/lib/aiw/page-timings", () => ({ resumeAssessmentResults: () => {}, startPageTimings: start }))

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

it("skips navigation URL parsing when disabled and preserves enabled timing arguments", async () => {
  vi.stubGlobal("location", { pathname: "/dashboard", href: "https://app.test/dashboard" })
  const { onRouterTransitionStart } = await import("@/instrumentation-client")
  const URLConstructor = vi.spyOn(globalThis, "URL")
  start.mockClear()
  enabled.value = false
  onRouterTransitionStart("/team?tab=recent", "push")
  expect(URLConstructor).not.toHaveBeenCalled()
  expect(mark).not.toHaveBeenCalled()
  expect(start).not.toHaveBeenCalled()
  enabled.value = true
  onRouterTransitionStart("/session/session-1/feedback?refresh=1", "replace")
  expect(URLConstructor).toHaveBeenCalledOnce()
  expect(mark).toHaveBeenCalledOnce()
  expect(start).toHaveBeenCalledExactlyOnceWith("/session/session-1/feedback", 42, true)
})
