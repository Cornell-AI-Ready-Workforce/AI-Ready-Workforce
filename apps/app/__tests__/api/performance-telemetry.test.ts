import { createServer, type Server } from "node:http"
import { once } from "node:events"
import { context, trace } from "@opentelemetry/api"
import { ExportResultCode } from "@opentelemetry/core"
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockStaffSession } = vi.hoisted(() => ({ mockCookies: vi.fn(), mockStaffSession: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: mockCookies }))
vi.mock("@/lib/staff-session", () => ({ getCurrentStaffSession: mockStaffSession }))

import { POST } from "@/app/api/telemetry/performance/route"
import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { getTelemetry, OperationalTelemetry, registerTelemetry } from "@/lib/telemetry-server"

const parent = "00-0123456789abcdef0123456789abcdef-0123456789abcdef-00"
const measurement = { operation: "workspace.save" as const, duration_ms: 125, ended_at_ms: Date.now(), outcome: "ok" as const, trace_parent: parent }
function request(payload: unknown = { measurements: [measurement] }, headers: Record<string, string> = {}) {
  return new Request("http://app.test/api/telemetry/performance", {
    method: "POST", headers: { origin: "http://app.test", "content-type": "application/json", ...headers }, body: JSON.stringify(payload),
  })
}
let collector: Server
let endpoint: string
const exports: Record<string, unknown>[] = []
const upstreamParents: (string | string[] | undefined)[] = []
const logs = vi.spyOn(console, "log").mockImplementation(() => {})

function setCookies(values: Record<string, string>) {
  mockCookies.mockResolvedValue({
    get: (name: string) => values[name] === undefined ? undefined : { value: values[name] },
    getAll: () => Object.entries(values).map(([name, value]) => ({ name, value })),
  })
}

beforeAll(async () => {
  collector = createServer(async (req, res) => {
    if (req.url?.startsWith("/v1/sessions/")) {
      upstreamParents.push(req.headers.traceparent)
      if (req.headers["if-none-match"]) { res.statusCode = 304; res.end(); return }
      if (req.headers["x-test-status"]) res.statusCode = Number(req.headers["x-test-status"])
      res.setHeader("content-type", "application/json")
      res.end('{"artifacts":[]}')
      return
    }
    const chunks = []
    for await (const chunk of req) chunks.push(chunk)
    exports.push(JSON.parse(Buffer.concat(chunks).toString()))
    res.setHeader("content-type", "application/json")
    res.end("{}")
  }).listen(0, "127.0.0.1")
  await once(collector, "listening")
  const address = collector.address() as { port: number }
  endpoint = `http://127.0.0.1:${address.port}`
  vi.stubEnv("NODE_ENV", "test")
  vi.stubEnv("AIW_TELEMETRY_ENABLED", "true")
  vi.stubEnv("AIW_TELEMETRY_OTLP_ENDPOINT", endpoint)
  vi.stubEnv("AIW_TELEMETRY_SAMPLE_RATIO", "1")
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  vi.stubEnv("AIW_API_BASE_URL", endpoint)
  registerTelemetry()
})
beforeEach(() => { setCookies(candidateSessionCookies("secret-session")); mockStaffSession.mockResolvedValue(null) })
afterEach(() => { logs.mockClear() })
afterAll(async () => {
  await getTelemetry()?.provider.shutdown()
  context.disable(); trace.disable()
  collector.close(); await once(collector, "close")
  vi.unstubAllEnvs(); logs.mockRestore()
})

describe("operational browser intake", () => {
  it("accepts a verified staff session but never its identity in exports", async () => {
    setCookies({})
    mockStaffSession.mockResolvedValue({ userId: "private-user", organizationId: "private-org" })
    expect((await POST(request({ measurements: [{ ...measurement, operation: "organization.ready" }] }))).status).toBe(204)
    expect(JSON.stringify(logs.mock.calls)).not.toContain("private-")
    mockStaffSession.mockResolvedValue(null)
    expect((await POST(request())).status).toBe(401)
    mockStaffSession.mockRejectedValue(new Error("private-auth-error"))
    expect((await POST(request())).status).toBe(503)
  })

  it("emits web vitals with their own units and rejects identifying fields", async () => {
    const vitals = [
      { operation: "web.vital.lcp", value: 2500, page: "workspace", ended_at_ms: Date.now() },
      { operation: "web.vital.inp", value: 150, page: "organization", ended_at_ms: Date.now() },
      { operation: "web.vital.cls", value: 0.12, page: "feedback", ended_at_ms: Date.now() },
    ]
    expect((await POST(request({ measurements: vitals }))).status).toBe(204)
    const records = logs.mock.calls.map(([line]) => JSON.parse(line))
    expect(records[0]).toMatchObject({ "aiw.web_vital.lcp": 2.5, page: "workspace" })
    expect(records[1]).toMatchObject({ "aiw.web_vital.inp": 0.15, page: "organization" })
    expect(records[2]).toMatchObject({ "aiw.web_vital.cls": 0.12, page: "feedback" })
    expect(records.map((record) => record._aws.CloudWatchMetrics[0].Metrics[0].Unit)).toEqual(["Seconds", "Seconds", "None"])
    logs.mockClear()
    for (const entry of [{ ...vitals[0], url: "private-url" }, { ...vitals[0], page: "/session/private-id" }, { ...vitals[0], value: -1 }]) {
      expect((await POST(request({ measurements: [entry] }))).status).toBe(400)
    }
    expect(logs).not.toHaveBeenCalled()
  })

  it("rejects missing, forged, and mismatched bindings before consuming the intake quota", async () => {
    const valid = candidateSessionCookies("secret-session")
    const names = assessmentSessionCookieNames("secret-session")
    for (const values of [
      {},
      { ...valid, [names.signature]: "0".repeat(64) },
      { ...valid, [names.sessionId]: "another-session" },
      { ...valid, [names.token]: "" },
    ]) {
      setCookies(values)
      for (let i = 0; i < 30; i++) expect((await POST(request())).status).toBe(401)
    }
    expect(logs).not.toHaveBeenCalled()
    setCookies(valid)
    expect((await POST(request())).status).toBe(204)
  })

  it("exports exact positive samples in seconds without identifiers", async () => {
    expect((await POST(request())).status).toBe(204)
    const emf = JSON.parse(logs.mock.calls[0][0])
    expect(emf).toMatchObject({ "service.name": "aiw-browser", operation: "workspace.save", outcome: "ok", "aiw.operation.duration": 0.125 })
    expect(emf._aws.CloudWatchMetrics[0]).toMatchObject({ Namespace: "AIW/Service", Dimensions: [["service.name", "operation", "outcome"]] })
    expect(JSON.stringify(emf)).not.toContain(parent)
  })

  it.each([
    { measurements: [{ ...measurement, candidate_id: "secret" }] },
    { measurements: [{ ...measurement, operation: "arbitrary-secret" }] },
    { measurements: [{ ...measurement, duration_ms: -1 }] },
    { measurements: [{ ...measurement, duration_ms: 3600001 }] },
    { measurements: [{ ...measurement, ended_at_ms: Date.now() - 1000000 }] },
    { measurements: [{ ...measurement, ended_at_ms: Date.now() + 120000 }] },
    { measurements: [{ ...measurement, trace_parent: "00-00000000000000000000000000000000-0123456789abcdef-00" }] },
    { measurements: Array(21).fill(measurement) },
    { measurements: [] },
    { measurements: [measurement], session: "secret" },
  ])("rejects an invalid complete batch without exporting any row", async (payload) => {
    expect((await POST(request(payload))).status).toBe(400)
    expect(logs).not.toHaveBeenCalled()
  })

  it("rejects cross-origin, non-JSON, and oversized requests", async () => {
    expect((await POST(request(undefined, { origin: "http://other.test" }))).status).toBe(403)
    expect((await POST(request(undefined, { "content-type": "text/plain" }))).status).toBe(415)
    expect((await POST(request({ measurements: [measurement], extra: "x".repeat(8192) }))).status).toBe(413)
    expect(logs).not.toHaveBeenCalled()
  })

  it("does not export while disabled", async () => {
    vi.stubEnv("AIW_TELEMETRY_ENABLED", "false")
    try {
      expect((await POST(request())).status).toBe(503)
      expect(logs).not.toHaveBeenCalled()
    } finally { vi.stubEnv("AIW_TELEMETRY_ENABLED", "true") }
  })
})

it("exports a real OTLP proxy trace connected to browser and API, without sensitive data", async () => {
  const telemetry = getTelemetry()!
  await telemetry.provider.forceFlush()
  // Earlier tests in any order also record exports and upstream requests.
  exports.length = 0
  upstreamParents.length = 0
  const values = candidateSessionCookies("secret-session")
  mockCookies.mockResolvedValue({ get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
  const handler = createCandidateRouteHandler("workspace/artifacts")
  const response = await handler(new Request("http://app.test/api/candidate/secret-session/workspace/artifacts?token=secret-token", {
    headers: { traceparent: parent, tracestate: "private=secret-state", baggage: "email=secret-email" },
  }), { params: Promise.resolve({ sessionId: "secret-session" }) })
  expect(response.status).toBe(200)
  const completed = { ...measurement, ended_at_ms: Date.now() }
  telemetry.browser(completed)
  const sensitive = telemetry.provider.getTracer("aiw").startSpan("next.proxy")
  sensitive.setAttribute("url.full", "secret-url")
  sensitive.recordException(new Error("secret-exception"))
  sensitive.end()
  telemetry.provider.getTracer("next").startSpan("secret-automatic-span").end()
  await telemetry.provider.forceFlush()
  const serialized = JSON.stringify(exports)
  expect(serialized).not.toContain("secret-")
  const spans = exports.flatMap((item) => (item.resourceSpans as { scopeSpans: { spans: { name: string; traceId: string; spanId: string; parentSpanId: string; endTimeUnixNano: string }[] }[] }[]).flatMap((r) => r.scopeSpans.flatMap((s) => s.spans)))
  const proxy = spans.find((s) => s.name === "next.proxy" && s.traceId === parent.split("-")[1])!
  const upstream = spans.find((s) => s.name === "next.upstream")!
  const browser = spans.find((s) => s.name === "workspace.save")!
  expect(proxy.parentSpanId).toBe(parent.split("-")[2])
  expect(browser.spanId).toBe(proxy.parentSpanId)
  expect(browser.parentSpanId).toBeUndefined()
  expect(BigInt(browser.endTimeUnixNano)).toBe(BigInt(completed.ended_at_ms) * BigInt(1000000))
  expect(upstream.parentSpanId).toBe(proxy.spanId)
  expect(upstreamParents[0]).toBe(`00-${proxy.traceId}-${upstream.spanId}-01`)
})

it("does not let a browser sampling flag force collection", async () => {
  const disabledSampling = new OperationalTelemetry(endpoint, 0)
  const before = exports.length
  await disabledSampling.proxy(parent.replace(/00$/, "01"), async () => {
    return new Response(null, { status: 204 })
  })
  await disabledSampling.provider.shutdown()
  expect(exports).toHaveLength(before)
})

it("separates ordinary responses, service failures and caller cancellation", async () => {
  const response = await getTelemetry()!.proxy(parent, () => getTelemetry()!.upstream(`${endpoint}/v1/sessions/cached`, { headers: { "If-None-Match": '"cached"' } }))
  expect(response.status).toBe(304)
  expect(logs.mock.calls.map(([line]) => JSON.parse(line).outcome)).toEqual(["ok", "ok"])
  for (const [status, outcome] of [[409, "ok"], [503, "error"]] as const) {
    logs.mockClear()
    await getTelemetry()!.proxy(parent, () => getTelemetry()!.upstream(`${endpoint}/v1/sessions/status`, { headers: { "X-Test-Status": String(status) } }))
    expect(logs.mock.calls.map(([line]) => JSON.parse(line).outcome)).toEqual([outcome, outcome])
  }
  for (const [reason, outcome] of [["AbortError", "cancelled"], ["TimeoutError", "error"]] as const) {
    logs.mockClear()
    const signal = AbortSignal.abort(new DOMException("test abort", reason))
    await getTelemetry()!.proxy(parent, async () => {
      await getTelemetry()!.upstream(endpoint, { signal }).catch(() => {})
      return new Response(null, { status: 502 })
    }, signal)
    expect(logs.mock.calls.map(([line]) => JSON.parse(line).outcome)).toEqual([outcome, outcome])
  }
})

it("keeps requests successful when the collector fails and sanitizes its error", async () => {
  const errors = vi.spyOn(console, "error").mockImplementation(() => {})
  const failing = new OperationalTelemetry(endpoint, 1, {
    export: (_spans, callback) => callback({ code: ExportResultCode.FAILED, error: new Error("secret-export-detail") }),
    shutdown: async () => {},
  })
  try {
    const response = await failing.proxy(parent, async () => new Response(null, { status: 204 }))
    expect(response.status).toBe(204)
    await expect(failing.provider.forceFlush()).rejects.toBeDefined()
    expect(JSON.stringify(errors.mock.calls)).not.toContain("secret-export-detail")
    expect(errors).toHaveBeenCalledWith("Operational trace export failed")
  } finally { await failing.provider.shutdown(); errors.mockRestore() }
})
