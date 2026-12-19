import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockCreateAiwClientFromEnv } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import { loadSessionForCandidate, submitCoworkSession } from "@/actions/session"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"

const SESSION_ID = "11111111-1111-4111-8111-111111111111"
const cookieNames = assessmentSessionCookieNames(SESSION_ID)
const originalBindingSecret = process.env.AIW_SESSION_BINDING_SECRET

function cookieStore(values: Record<string, string>) {
  return {
    get: (name: string) => (values[name] === undefined ? undefined : { name, value: values[name] }),
    set: vi.fn(),
  }
}

describe("candidate submit action auth boundary", () => {
  const issueToken = vi.fn()

  beforeEach(() => {
    process.env.AIW_SESSION_BINDING_SECRET = "a".repeat(64)
    issueToken.mockReset()
    issueToken.mockRejectedValue(new Error("token minting must not be reached"))
    mockCreateAiwClientFromEnv.mockReset()
    mockCreateAiwClientFromEnv.mockReturnValue({
      config: {
        baseUrl: "http://api.test",
        candidateUserId: "candidate-1",
        organizationId: "tenant-a",
      },
      issueToken,
    })
    mockCookies.mockReset()
    mockCookies.mockResolvedValue(
      cookieStore({
        [cookieNames.sessionId]: SESSION_ID,
        [cookieNames.signature]: signSessionBinding(SESSION_ID),
      }),
    )
  })

  afterEach(() => {
    if (originalBindingSecret === undefined) {
      delete process.env.AIW_SESSION_BINDING_SECRET
    } else {
      process.env.AIW_SESSION_BINDING_SECRET = originalBindingSecret
    }
  })

  it("does not mint a replacement token for Candidate Workspace submit without an authenticated JWT", async () => {
    await expect(submitCoworkSession(SESSION_ID)).resolves.toEqual({ ok: false, error: "Session expired. Please reload the page." })
    expect(issueToken).not.toHaveBeenCalled()
  })
})

describe("candidate session loader auth boundary", () => {
  beforeEach(() => {
    process.env.AIW_SESSION_BINDING_SECRET = "a".repeat(64)
    mockCookies.mockReset()
  })

  afterEach(() => {
    if (originalBindingSecret === undefined) {
      delete process.env.AIW_SESSION_BINDING_SECRET
    } else {
      process.env.AIW_SESSION_BINDING_SECRET = originalBindingSecret
    }
  })

  it("rejects an invalid session binding signature", async () => {
    mockCookies.mockResolvedValue(
      cookieStore({
        [cookieNames.sessionId]: "22222222-2222-4222-8222-222222222222",
        [cookieNames.signature]: "invalid-signature",
      }),
    )

    await expect(loadSessionForCandidate(SESSION_ID)).resolves.toEqual({
      error: "Session bootstrap missing or invalid. Open the candidate handoff link again.",
    })
  })
})
