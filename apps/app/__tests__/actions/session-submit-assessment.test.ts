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

import { submitSession } from "@/actions/session"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"

const SESSION_ID = "11111111-1111-4111-8111-111111111111"
const cookieNames = assessmentSessionCookieNames(SESSION_ID)
const API_BASE = "http://api.test"

function cookieStore(values: Record<string, string>) {
  return {
    get: (name: string) =>
      values[name] === undefined ? undefined : { name, value: values[name] },
  }
}

describe("submitSession assessment branch", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    mockCookies.mockReset()
    mockCreateAiwClientFromEnv.mockReset()
    mockCookies.mockResolvedValue(
      cookieStore({
        [cookieNames.sessionId]: SESSION_ID,
        [cookieNames.signature]: signSessionBinding(SESSION_ID),
        [cookieNames.token]: "candidate-jwt",
        [cookieNames.orgSlug]: "acme",
      }),
    )
  })

  afterEach(() => {
    vi.unstubAllEnvs()
    vi.unstubAllGlobals()
  })

  it("preflights and redirects with the score job returned by submit", async () => {
    const calls: string[] = []
    const client = {
      config: { baseUrl: API_BASE },
      preflightCandidateScoring: vi.fn(async () => {
        calls.push("preflight")
      }),
      issueToken: vi.fn(),
    }
    mockCreateAiwClientFromEnv.mockReturnValue(client)
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url === `${API_BASE}/v1/sessions/${SESSION_ID}`) {
          calls.push("load")
          return Response.json({
            id: SESSION_ID,
            organization_id: "org-1",
            status: "in_progress",
            policy: { assessment_mode: "assessment" },
          })
        }
        if (url === `${API_BASE}/v1/sessions/${SESSION_ID}/submit`) {
          calls.push("submit")
          expect(init).toMatchObject({
            method: "POST",
            headers: {
              Authorization: "Bearer candidate-jwt",
              "X-AIW-Org-Slug": "acme",
            },
          })
          expect(JSON.parse(String(init?.body))).toEqual({
            final_response: "A complete assessment response.",
            primary_deliverable_id: null,
          })
          return Response.json({ status: "submitted", score_job_id: "score/job 1" })
        }
        throw new Error(`Unexpected fetch: ${url}`)
      }),
    )
    const formData = new FormData()
    formData.set("session_id", SESSION_ID)
    formData.set("final_response", "A complete assessment response.")

    const result = await submitSession({ success: false }, formData)

    expect(calls).toEqual(["load", "preflight", "submit"])
    expect(client.preflightCandidateScoring).toHaveBeenCalledWith(
      "candidate-jwt",
      SESSION_ID,
    )
    expect(client.issueToken).not.toHaveBeenCalled()
    expect(result).toEqual({
      success: true,
      redirectUrl: `/session/${SESSION_ID}/feedback?score_job_id=score%2Fjob%201`,
      message:
        "Scoring started. Your private debrief will refresh until feedback is ready.",
    })
  })
})
