import { cookies } from "next/headers"

import { assessmentSessionCookieNames, ASSESSMENT_SESSION_COOKIE_CAP } from "@/lib/aiw/assessment-session-cookies"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import { sameOrigin } from "@/lib/aiw/portal-bff"
import { getCurrentStaffSession } from "@/lib/staff-session"
import { BROWSER_OPERATIONS, WEB_VITAL_OPERATIONS, PERFORMANCE_PAGES, getTelemetry, traceParentContext, type PerformanceMeasurement, type WebVitalMeasurement } from "@/lib/telemetry-server"

const LIMIT = 8192
let windowStart = 0
let requests = 0

function validMeasurement(value: unknown): value is PerformanceMeasurement | WebVitalMeasurement {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false
  const m = value as Record<string, unknown>
  if (typeof m.ended_at_ms !== "number" || !Number.isSafeInteger(m.ended_at_ms) || m.ended_at_ms < Date.now() - 900000 || m.ended_at_ms > Date.now() + 60000) return false
  if (WEB_VITAL_OPERATIONS.includes(m.operation as WebVitalMeasurement["operation"])) {
    return Object.keys(m).every((key) => ["operation", "value", "page", "ended_at_ms"].includes(key))
      && PERFORMANCE_PAGES.includes(m.page as WebVitalMeasurement["page"])
      && typeof m.value === "number" && Number.isFinite(m.value) && m.value >= 0
      && m.value <= (m.operation === "web.vital.cls" ? 1000 : 3600000)
  }
  return Object.keys(m).every((key) => ["operation", "duration_ms", "ended_at_ms", "outcome", "trace_parent"].includes(key))
    && BROWSER_OPERATIONS.includes(m.operation as PerformanceMeasurement["operation"])
    && typeof m.duration_ms === "number" && Number.isFinite(m.duration_ms) && m.duration_ms >= 0 && m.duration_ms <= 3600000
    && ["ok", "error", "cancelled"].includes(m.outcome as string)
    && (m.trace_parent === undefined || (typeof m.trace_parent === "string" && !!traceParentContext(m.trace_parent)))
}

export async function POST(request: Request): Promise<Response> {
  if (!getTelemetry()) return new Response(null, { status: 503 })
  if (!sameOrigin(request)) return new Response(null, { status: 403 })
  if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return new Response(null, { status: 415 })
  const cookieStore = await cookies()
  // Require an issued assessment binding or a verified staff session. Never
  // export identity or use this intake to select tenant data; timings are advisory.
  const bindings = cookieStore.getAll().filter(({ name }) => name.startsWith("aiw-session-id."))
  const bound = bindings.length <= ASSESSMENT_SESSION_COOKIE_CAP && bindings.some(({ name, value }) => {
    const names = assessmentSessionCookieNames(value)
    const signature = cookieStore.get(names.signature)?.value
    return name === names.sessionId && !!cookieStore.get(names.token)?.value
      && !!signature && verifySessionBinding(value, signature)
  })
  if (!bound) {
    try {
      if (!await getCurrentStaffSession()) return new Response(null, { status: 401 })
    } catch { return new Response(null, { status: 503 }) }
  }
  if (Date.now() - windowStart >= 1000) { windowStart = Date.now(); requests = 0 }
  if (++requests > 100) return new Response(null, { status: 429 })
  const reader = request.body?.getReader()
  if (!reader) return new Response(null, { status: 400 })
  const chunks: Uint8Array[] = []
  let size = 0
  const timer = setTimeout(() => { void reader.cancel().catch(() => {}) }, 2000)
  let payload: unknown
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > LIMIT) { await reader.cancel(); return new Response(null, { status: 413 }) }
      chunks.push(value)
    }
    payload = JSON.parse(Buffer.concat(chunks).toString("utf8"))
  } catch { return new Response(null, { status: 400 }) }
  finally { clearTimeout(timer); reader.releaseLock() }
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || Object.keys(payload).some((key) => key !== "measurements")) return new Response(null, { status: 400 })
  const measurements = (payload as { measurements?: unknown }).measurements
  if (!Array.isArray(measurements) || measurements.length < 1 || measurements.length > 20 || !measurements.every(validMeasurement)) return new Response(null, { status: 400 })
  for (const measurement of measurements) {
    if ("value" in measurement) getTelemetry()!.vital(measurement)
    else getTelemetry()!.browser(measurement)
  }
  return new Response(null, { status: 204, headers: { "Cache-Control": "no-store" } })
}
