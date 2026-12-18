import { NextRequest } from "next/server"
import { afterEach, expect, it, vi } from "vitest"

import { proxy } from "@/proxy"
import { GET } from "@/app/tryout/[key]/route"
import { AiwApiError } from "@/lib/aiw/types"

const openEntry = vi.hoisted(() => vi.fn())
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ openEntry }) }))
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.resetAllMocks() })

it("rewrites the public library before lookup or launch, stripping forged org context", async () => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.example.edu")
  const fetcher = vi.fn()
  vi.stubGlobal("fetch", fetcher)
  const result = await proxy(new NextRequest("https://app.example.edu/tryout", {
    headers: { host: "app.example.edu", "x-aiw-org-slug": "forged" },
  }))
  expect(result.headers.get("x-middleware-rewrite")).toBe("https://app.example.edu/tryout/library")
  expect(result.headers.has("x-middleware-request-x-aiw-org-slug")).toBe(false)
  expect(fetcher).not.toHaveBeenCalled()
  expect(openEntry).not.toHaveBeenCalled()
})

function visit(key: string, headers = {}) {
  return GET(new Request("https://app.example.edu/tryout/" + key, { headers }), { params: Promise.resolve({ key }) })
}

// Exercise the published links independently of the route allowlist.
it.each(["recovery-day", "customer-faq", "public-notice", "customer-complaints"])("launches %s on each visit", async key => {
  const url = "/assessment/start?token=test"
  openEntry.mockResolvedValue({ start_url: url })
  for (let i = 0; i < 2; i++) {
    const response = await visit(key)
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(url)
    expect(openEntry).toHaveBeenLastCalledWith({ key, visitorId: expect.any(String) }, undefined)
  }
  expect(openEntry.mock.calls[0][0].visitorId).not.toBe(openEntry.mock.calls[1][0].visitorId)
})

it("redirects an unknown shared key without attempting a launch", async () => {
  const response = await visit("nope")
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=scenario_unavailable")
  expect(openEntry).not.toHaveBeenCalled()
})

it("keeps the existing response for keyed organization requests", async () => {
  for (const key of ["nope", "customer-faq"]) {
    const response = await visit(key, { "x-aiw-org-slug": "other" })
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
  }
  expect(openEntry).not.toHaveBeenCalled()
})

it.each([
  [503, "scenario_unavailable", "scenario_unavailable"],
  [503, "http_error", "unavailable"],
  [500, "scenario_unavailable", "unavailable"],
  [404, "http_error", "missing_fields"],
  [422, "validation_error", "missing_fields"],
  [429, "http_error", "rate_limited"],
] as const)("maps shared entry %i %s to %s", async (status, errorCode, reason) => {
  openEntry.mockRejectedValue(new AiwApiError("entry failed", {
    status, errorCode, errorDetail: "entry failed", requestId: null,
  }))
  const response = await visit("customer-faq")
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toBe(`/tryout/unavailable?reason=${reason}`)
})

it("keeps transport failures separate from missing scenarios", async () => {
  openEntry.mockRejectedValue(new Error("network failure"))
  const response = await visit("customer-faq")
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
})
