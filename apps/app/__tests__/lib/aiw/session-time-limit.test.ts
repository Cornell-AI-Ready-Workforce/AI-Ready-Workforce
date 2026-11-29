import { beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockGetSession } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockGetSession: vi.fn(),
}))

vi.mock("next/headers", () => ({ cookies: mockCookies }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ getSession: mockGetSession }) }))

import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { readParticipantSession, sessionTimeLimitMinutes } from "@/lib/aiw/session-time-limit"
import { AiwApiError } from "@/lib/aiw/types"

const tokenCookie = assessmentSessionCookieNames("session-1").token

function installToken(token: string | undefined): void {
  mockCookies.mockResolvedValue({
    get: (name: string) => (name === tokenCookie && token !== undefined ? { name, value: token } : undefined),
  })
}

function apiError(status: number): AiwApiError {
  return new AiwApiError("session read failed", { status, errorCode: "error", errorDetail: "Session read failed." })
}

describe("readParticipantSession", () => {
  beforeEach(() => {
    mockCookies.mockReset()
    mockGetSession.mockReset()
    installToken("candidate-token")
  })

  it.each([45, null])("returns the slug and the session's own limit: %s", async (limit) => {
    mockGetSession.mockResolvedValue({ id: "session-1", policy: { time_limit_minutes: limit }, scenario_slug: "acme-hr" })

    const session = await readParticipantSession("session-1")
    expect(session?.scenario_slug).toBe("acme-hr")
    expect(sessionTimeLimitMinutes(session)).toBe(limit)
    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
  })

  it("returns null without a session token, and reads nothing", async () => {
    installToken(undefined)

    await expect(readParticipantSession("session-1")).resolves.toBeNull()
    expect(mockGetSession).not.toHaveBeenCalled()
  })

  it.each([401, 403])("returns null when the session read is refused with %s", async (status) => {
    mockGetSession.mockRejectedValue(apiError(status))

    await expect(readParticipantSession("session-1")).resolves.toBeNull()
  })

  it("keeps any other read failure explicit", async () => {
    mockGetSession.mockRejectedValue(apiError(503))

    await expect(readParticipantSession("session-1")).rejects.toThrow("session read failed")
  })
})
