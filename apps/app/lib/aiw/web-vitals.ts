// Core Web Vitals of the document load (lib/aiw/performance), from Next's
// useReportWebVitals: LCP and INP in ms, CLS without a unit, each with its
// page group and nothing else. No URL, element, id or attribution leaves the
// browser.

import {
  enqueueWebVital,
  firstRouterNavigationTime,
  performancePageOf,
  type WebVitalOperation,
} from "./performance"

// The fields of the installed web-vitals metric this module reads. Next's
// bundled copy ships without types.
export type VitalMetric = {
  name: string
  value: number
  navigationType?: string
  navigationURL?: string
  entries: ReadonlyArray<{ startTime: number }>
}

const OPERATIONS: Record<string, WebVitalOperation | undefined> = {
  LCP: "web.vital.lcp",
  INP: "web.vital.inp",
  CLS: "web.vital.cls",
}

const reported = new Set<string>()

// One sample of each vital per document load. The installed web-vitals
// reports CLS and INP again under the same metric each time the page is
// hidden with a larger value; only the first report is kept, so a page never
// counts twice. A vital describes the page the document loaded: a soft
// navigation's or a back/forward cache restore's metric is dropped, and so is
// a value with an entry at or after the first App Router navigation, which
// belongs to a later page.
export function reportWebVital(metric: VitalMetric): void {
  const operation = OPERATIONS[metric.name]
  if (!operation || reported.has(metric.name) || !metric.navigationURL) return
  if (metric.navigationType === "soft-navigation" || metric.navigationType === "back-forward-cache") return
  const page = performancePageOf(new URL(metric.navigationURL, location.href).pathname)
  const routerNavigationAt = firstRouterNavigationTime()
  if (!page || !Number.isFinite(metric.value) || metric.value < 0) return
  if (routerNavigationAt !== null && metric.entries.some((entry) => entry.startTime >= routerNavigationAt)) return
  reported.add(metric.name)
  enqueueWebVital({
    operation,
    value: metric.name === "CLS" ? metric.value : Math.round(metric.value),
    page,
    ended_at_ms: Date.now(),
  })
}
