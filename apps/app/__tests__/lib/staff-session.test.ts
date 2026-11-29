import { beforeEach, describe, expect, it, vi } from "vitest"

const { mockGetCurrentStaffSession, mockGetOrgPublic, mockCookies, mockHeaders } = vi.hoisted(() => ({
  mockGetCurrentStaffSession: vi.fn(),
  mockGetOrgPublic: vi.fn(),
  mockCookies: vi.fn(),
  mockHeaders: vi.fn(),
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
  headers: mockHeaders,
}))

vi.mock("next/navigation", () => ({ notFound: vi.fn(() => { throw new Error("notFound") }), redirect: vi.fn((url: string) => { throw new Error(`redirect:${url}`) }) }))
vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: () => ({ getCurrentStaffSession: mockGetCurrentStaffSession, getOrgPublic: mockGetOrgPublic }),
}))

import { redirect } from "next/navigation"
import { AiwApiError } from "@/lib/aiw/types"
import { getCurrentStaffSession, requireCurrentStaffSession } from "@/lib/staff-session"

describe("staff session lookup", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockGetCurrentStaffSession.mockReset()
    mockGetOrgPublic.mockReset()
    mockCookies.mockResolvedValue({
      get: (name: string) => ({ value: name === "aiw-staff-session" ? "staff-token" : "acme" }),
    })
    mockHeaders.mockResolvedValue(new Headers({ host: "acme.test", "x-aiw-org-slug": "acme" }))
  })

  it.each([
    ["password", "/sign-in"],
    ["sso", null],
  ])("redirects signed-out %s organizations to %s", async (mode, target) => {
    mockCookies.mockResolvedValue({ get: () => undefined })
    mockHeaders.mockResolvedValue(new Headers({ host: "acme.test:3024", "x-forwarded-proto": "https" }))
    mockGetOrgPublic.mockResolvedValue({ slug: "acme", name: "Acme", allowed_email_domain: "acme.test", staff_auth_mode: mode })

    await expect(requireCurrentStaffSession()).rejects.toThrow(target ? `redirect:${target}` : "notFound")
    if (target) expect(redirect).toHaveBeenCalledWith(target)
    else expect(redirect).not.toHaveBeenCalled()
    expect(mockGetOrgPublic).toHaveBeenCalledWith("acme")
  })

  it("propagates public organization lookup outages without redirecting", async () => {
    mockCookies.mockResolvedValue({ get: () => undefined })
    const error = new AiwApiError("unavailable", { status: 503, errorCode: "service_unavailable", errorDetail: "service unavailable" })
    mockGetOrgPublic.mockRejectedValue(error)

    await expect(requireCurrentStaffSession()).rejects.toBe(error)
    expect(redirect).not.toHaveBeenCalled()
  })

  it("treats an explicit API authentication rejection as no session", async () => {
    mockGetCurrentStaffSession.mockRejectedValue(new AiwApiError("unauthorized", {
      status: 401,
      errorCode: "unauthorized",
      errorDetail: "unauthorized",
    }))

    await expect(getCurrentStaffSession()).resolves.toBeNull()
  })

  it("does not turn an API outage into a logged-out session", async () => {
    const error = new AiwApiError("unavailable", {
      status: 503,
      errorCode: "service_unavailable",
      errorDetail: "service unavailable",
    })
    mockGetCurrentStaffSession.mockRejectedValue(error)

    await expect(getCurrentStaffSession()).rejects.toBe(error)
  })

  it("does not turn configuration or transport failures into a logged-out session", async () => {
    const error = new Error("transport unavailable")
    mockGetCurrentStaffSession.mockRejectedValue(error)

    await expect(getCurrentStaffSession()).rejects.toBe(error)
  })
})
