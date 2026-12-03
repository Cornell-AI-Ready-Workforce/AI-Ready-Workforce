import type { Browser } from "@e2e-dev/web"
import { expect } from "e2e"

export type IntakeMeasurement = {
  operation: string
  duration_ms?: number
  value?: number
  page?: string
  ended_at_ms: number
  outcome?: string
  trace_parent?: string
}
// `status` stays null for a send the page made while it unloaded.
export type IntakeSend = { body: string; status: number | null }
type PerformanceReceipt = { ready: boolean; missing: string[]; privacyViolations: string[] }

const SENDS_KEY = "e2e-performance-intake-sends"

// Test-only observer, installed before the page's own scripts in every
// document. It records each request the page sends to the intake and its
// response status in this tab's sessionStorage, so the record survives a full
// page load, and it returns the real response unchanged: nothing is held,
// changed or dropped.
export function observeIntakeSends(key: string) {
  const read = (): IntakeSend[] => JSON.parse(sessionStorage.getItem(key) ?? "[]")
  const send = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url
    if (new URL(url, location.href).pathname !== "/api/telemetry/performance") return send(input, init)
    const index = read().length
    sessionStorage.setItem(key, JSON.stringify([...read(), { body: typeof init?.body === "string" ? init.body : "", status: null }]))
    const response = await send(input, init)
    sessionStorage.setItem(key, JSON.stringify(read().map((record, at) => (at === index ? { ...record, status: response.status } : record))))
    return response
  }
}

export const installIntakeObserver = (browser: Browser) => browser.addInitScript(observeIntakeSends, SENDS_KEY)

export const intakeSends = (browser: Browser) =>
  browser.evaluate((key: string) => JSON.parse(sessionStorage.getItem(key) ?? "[]") as IntakeSend[], SENDS_KEY)

export const measurementsOf = (sends: IntakeSend[]) =>
  sends.flatMap((send) => (JSON.parse(send.body) as { measurements: IntakeMeasurement[] }).measurements)

// The collector checks each traced action: the browser action, next.proxy,
// next.upstream, aiw-api and its database queries, with no forbidden value
// in any export.
export async function checkPerformanceTrace(traceParents: string[], forbiddenValues: string[]) {
  const endpoint = process.env.E2E_TELEMETRY_URL ?? "http://127.0.0.1:4319"
  let receipt: PerformanceReceipt | undefined
  await expect.poll(async () => {
    const response = await fetch(new URL("/performance-check", endpoint), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ traceParents, forbiddenValues }),
      signal: AbortSignal.timeout(5_000),
    })
    if (!response.ok) throw new Error(`The OTLP collector answered ${response.status}.`)
    receipt = await response.json() as PerformanceReceipt
    return receipt.ready || receipt.privacyViolations.length > 0
  }, { timeout: 45_000, intervals: [500], message: "The collector received each action's linked browser, Next and API spans." }).toBe(true)
  expect(receipt?.privacyViolations, "Performance exports exclude the session id and candidate content.").toEqual([])
  expect(receipt?.missing, "Every span of each traced action arrived.").toEqual([])
}

// X-Ray format: the trace id starts with the Unix seconds of the action.
export function expectActionTimes(measurements: IntakeMeasurement[], startedAt: number, finishedAt: number) {
  for (const measurement of measurements) {
    expect(measurement.ended_at_ms).toBeGreaterThanOrEqual(startedAt)
    expect(measurement.ended_at_ms).toBeLessThanOrEqual(finishedAt)
    if (!measurement.trace_parent) continue
    expect(measurement.trace_parent).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-00$/)
    const seconds = Number.parseInt(measurement.trace_parent.slice(3, 11), 16)
    expect(seconds).toBeGreaterThanOrEqual(Math.floor(startedAt / 1000))
    expect(seconds).toBeLessThanOrEqual(Math.ceil(finishedAt / 1000))
  }
}
