"use client"

import { useReportWebVitals } from "next/web-vitals"

import { performanceReportingEnabled } from "@/lib/aiw/performance"
import { reportWebVital } from "@/lib/aiw/web-vitals"

// Next's hook registers the web-vitals observers again for each new callback
// identity, so the callback is a module function: one registration per
// document.
function WebVitalsReporter() {
  useReportWebVitals(reportWebVital)
  return null
}

// A build without browser reporting registers no observer.
export function WebVitals() {
  return performanceReportingEnabled() ? <WebVitalsReporter /> : null
}
