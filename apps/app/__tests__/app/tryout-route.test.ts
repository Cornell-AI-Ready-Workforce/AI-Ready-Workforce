import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockOpenEntry, mockCreateAiwClientFromEnv } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockOpenEntry: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("next/headers", () => ({ cookies: mockCookies }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: mockCreateAiwClientFromEnv }))

import { GET } from "@/app/tryout/route"
import { AiwApiError } from "@/lib/aiw/types"

const VISITOR_ID = "7f3b9921-179a-4b38-ab38-8bba067d7e4f"
const START_URL = "/assessment/start?token=launch-1"

describe("open entry route", () => {
  beforeEach(() => {
    mockCookies.mockResolvedValue({ get: vi.fn() })
    mockCreateAiwClientFromEnv.mockReturnValue({ openEntry: mockOpenEntry })
    mockOpenEntry.mockResolvedValue({ start_url: START_URL })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllEnvs()
    vi.clearAllMocks()
  })

  it.each(["development", "production"])("creates a visitor with a scoped cookie in %s", async (mode) => {
    vi.stubEnv("NODE_ENV", mode)
    const response = await GET(new Request("https://aiw.test/tryout", {
      headers: { "x-forwarded-for": "198.51.100.9" },
    }))

    const visitorId = mockOpenEntry.mock.calls[0][0].visitorId
    expect(visitorId).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/)
    expect(mockOpenEntry).toHaveBeenCalledWith({ visitorId }, "198.51.100.9")
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(START_URL)
    const cookie = response.headers.get("set-cookie")!
    expect(cookie).toContain(`aiw_open_visitor=${visitorId}`)
    expect(cookie).toContain("Path=/tryout")
    expect(cookie).toContain("Max-Age=2592000")
    expect(cookie).toContain("HttpOnly")
    expect(cookie).toContain("SameSite=lax")
    expect(cookie.includes("Secure")).toBe(mode === "production")
  })

  it("forwards the proxy org slug for tryout", async () => {
    mockCookies.mockResolvedValue({ get: vi.fn().mockReturnValue({ value: VISITOR_ID }) })
    const response = await GET(new Request("https://cc.aiw.test/tryout", {
      headers: { "x-aiw-org-slug": "cc" },
    }))
    expect(mockOpenEntry).toHaveBeenCalledWith({ visitorId: VISITOR_ID, orgSlug: "cc" }, undefined)
    expect(response.headers.get("location")).toBe(START_URL)
  })

  it("reuses an existing visitor without generating another id", async () => {
    mockCookies.mockResolvedValue({ get: vi.fn().mockReturnValue({ value: VISITOR_ID }) })
    const randomUUID = vi.spyOn(crypto, "randomUUID")
    const response = await GET(new Request("https://aiw.test/tryout"))

    expect(mockOpenEntry).toHaveBeenCalledWith({ visitorId: VISITOR_ID }, undefined)
    expect(randomUUID).not.toHaveBeenCalled()
    expect(response.status).toBe(303)
    expect(response.headers.get("set-cookie")).toContain(VISITOR_ID)
  })

  it.each(["invalid", VISITOR_ID.toUpperCase(), `${VISITOR_ID}\n`])("replaces an invalid visitor cookie: %s", async (value) => {
    mockCookies.mockResolvedValue({ get: vi.fn().mockReturnValue({ value }) })
    await GET(new Request("https://aiw.test/tryout"))
    expect(mockOpenEntry.mock.calls[0][0].visitorId).not.toBe(value)
    expect(mockOpenEntry.mock.calls[0][0].visitorId).toMatch(/^[0-9a-f-]{36}$/)
  })

  it.each(["https://evil.test/assessment/start", "//evil.test/assessment/start", "/\\evil.test/assessment/start", "/dashboard"])("refuses unsafe start_url %s", async (start_url) => {
    mockOpenEntry.mockResolvedValue({ start_url })
    const response = await GET(new Request("https://aiw.test/tryout"))
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it.each([
    [409, "closed"],
  ])("maps API %s to %s", async (status, reason) => {
    mockOpenEntry.mockRejectedValue(new AiwApiError("entry failed", {
      status: status as number,
      errorCode: "http_error",
      errorDetail: "entry failed",
      requestId: null,
    }))
    const response = await GET(new Request("https://aiw.test/tryout"))
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(`/tryout/unavailable?reason=${reason}`)
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("maps transport failure to unavailable", async () => {
    mockOpenEntry.mockRejectedValue(new Error("connection refused"))
    const response = await GET(new Request("https://aiw.test/tryout"))
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
  })
})
