import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))

vi.mock("next/headers", () => ({ cookies: mockCookies }))

import { GET as getDebrief } from "@/app/api/candidate/[sessionId]/debrief/route"
import { GET as getFeedbackChat } from "@/app/api/candidate/[sessionId]/feedback-chat/route"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"

// The same cookie setup as candidate-proxy-save-refusals.test.ts, kept local so
// each refusal file reads on its own.
describe("candidate proxy retired score (L541-2)", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    const values = candidateSessionCookies("session-1")
    mockCookies.mockResolvedValue({
      get: (name: string) => values[name] === undefined ? undefined : { value: values[name] },
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  function retired(protocol: string) {
    return Response.json({
      detail: `scoring_protocol_retired:${protocol}`,
      error_code: "scoring_protocol_retired",
      request_id: "upstream-request-id",
    }, { status: 409 })
  }

  it.each([
    ["debrief", getDebrief, "moves_v1"],
    ["feedback-chat", getFeedbackChat, "legacy"],
  ] as const)("answers a retired %s read with the fixed message and code", async (path, handler, protocol) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(retired(protocol)))

    const response = await handler(
      new Request(`https://app.test/api/candidate/session-1/${path}`),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(409)
    await expect(response.json()).resolves.toEqual({
      detail: "Feedback for this session is no longer available.",
      error_code: "scoring_protocol_retired",
      request_id: expect.any(String),
    })
  })

  it("keeps other 409s generic", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "conflict",
      error_code: "conflict",
      request_id: "upstream-request-id",
    }, { status: 409 })))

    const response = await getDebrief(
      new Request("https://app.test/api/candidate/session-1/debrief"),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    await expect(response.json()).resolves.toEqual({
      detail: "The workspace request could not be completed.",
      error_code: "conflict",
      request_id: expect.any(String),
    })
  })
})
