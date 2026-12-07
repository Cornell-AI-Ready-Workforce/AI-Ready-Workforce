import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockOpenEntry, mockCreateAiwClientFromEnv } = vi.hoisted(() => ({
  mockOpenEntry: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: mockCreateAiwClientFromEnv }))

import { GET } from "@/app/tryout/route"
import { AiwApiError } from "@/lib/aiw/types"

const OLD_VISITOR_ID = "7f3b9921-179a-4b38-ab38-8bba067d7e4f"
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const START_URL = "/assessment/start?token=launch-1"

describe("open entry route", () => {
  beforeEach(() => {
    mockCreateAiwClientFromEnv.mockReturnValue({ openEntry: mockOpenEntry })
    mockOpenEntry.mockResolvedValue({ start_url: START_URL })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.clearAllMocks()
  })

  it("starts a new attempt on each visit", async () => {
    const visit = () => GET(new Request("https://aiw.test/tryout", {
      headers: { "x-forwarded-for": "198.51.100.9" },
    }))
    const first = await visit()
    const second = await visit()

    expect(mockOpenEntry).toHaveBeenCalledTimes(2)
    const [[{ visitorId: firstId }], [{ visitorId: secondId }]] = mockOpenEntry.mock.calls
    expect(firstId).not.toBe(secondId)
    for (const [index, response] of [first, second].entries()) {
      expect(mockOpenEntry).toHaveBeenNthCalledWith(
        index + 1, { visitorId: expect.stringMatching(UUID_PATTERN) }, "198.51.100.9",
      )
      expect(response.status).toBe(303)
      expect(response.headers.get("location")).toBe(START_URL)
      expect(response.headers.get("set-cookie")).toBeNull()
    }
  })

  it("forwards the proxy org slug for tryout", async () => {
    const response = await GET(new Request("https://cc.aiw.test/tryout", {
      headers: { "x-aiw-org-slug": "cc" },
    }))
    expect(mockOpenEntry).toHaveBeenCalledWith(
      { visitorId: expect.stringMatching(UUID_PATTERN), orgSlug: "cc" }, undefined,
    )
    expect(response.headers.get("location")).toBe(START_URL)
  })

  it("ignores a valid legacy visitor cookie", async () => {
    const response = await GET(new Request("https://aiw.test/tryout", {
      headers: { cookie: `aiw_open_visitor=${OLD_VISITOR_ID}` },
    }))

    const visitorId = mockOpenEntry.mock.calls[0][0].visitorId
    expect(visitorId).toMatch(UUID_PATTERN)
    expect(visitorId).not.toBe(OLD_VISITOR_ID)
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it.each(["https://evil.test/assessment/start", "//evil.test/assessment/start", "/\\evil.test/assessment/start", "/dashboard"])("refuses unsafe start_url %s", async (start_url) => {
    mockOpenEntry.mockResolvedValue({ start_url })
    const response = await GET(new Request("https://aiw.test/tryout"))
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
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
  })

  it("maps transport failure to unavailable", async () => {
    mockOpenEntry.mockRejectedValue(new Error("connection refused"))
    const response = await GET(new Request("https://aiw.test/tryout"))
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/tryout/unavailable?reason=unavailable")
  })
})
