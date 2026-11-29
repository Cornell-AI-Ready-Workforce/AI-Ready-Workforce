import { resumeAssessmentResults, startPageTimings } from "@/lib/aiw/page-timings"
import { installPerformanceReporting, markNavigationStart, navigationStartTime, performanceReportingEnabled } from "@/lib/aiw/performance"

installPerformanceReporting()
// The document load starts its page timings at the time origin; a submit's
// results wait may continue from the previous page.
resumeAssessmentResults(location.pathname)
startPageTimings(location.pathname, 0)

// A client-side navigation starts the next page's timings. A replace is a
// redirect, not the user leaving the page.
export function onRouterTransitionStart(url: string, navigationType: "push" | "replace" | "traverse") {
  if (!performanceReportingEnabled()) return
  markNavigationStart()
  startPageTimings(new URL(url, location.href).pathname, navigationStartTime(), navigationType === "replace")
}
