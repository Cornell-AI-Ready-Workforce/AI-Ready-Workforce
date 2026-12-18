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

it("refuses an unknown key, an organization host and a missing assignment", async () => {
  openEntry.mockRejectedValue(new AiwApiError("unavailable", {
    status: 503, errorCode: "http_error", errorDetail: "unavailable", requestId: null,
  }))
  for (const response of [await visit("unknown"), await visit("customer-faq", { "x-aiw-org-slug": "other" }), await visit("customer-faq")]) {
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
  }
  expect(openEntry).toHaveBeenCalledTimes(1)
})
