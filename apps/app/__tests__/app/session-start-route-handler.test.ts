import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockCreateAiwClientFromEnv, mockIssueToken, mockIngestEvents } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
  mockIssueToken: vi.fn(),
  mockIngestEvents: vi.fn(),
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import {
  GET as showCandidateSessionLaunch,
  POST as startCandidateSession,
} from "@/app/(candidate)/session/[id]/start/route"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { candidateSessionCookies, legacyCandidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { AiwApiError } from "@/lib/aiw/types"

const cookieNames = assessmentSessionCookieNames("session-1")

const originalSessionBindingSecret = process.env.AIW_SESSION_BINDING_SECRET
const originalDevSessionTokenMint = process.env.AIW_DEV_SESSION_TOKEN_MINT

function restoreEnv(): void {
  if (originalSessionBindingSecret === undefined) {
    delete process.env.AIW_SESSION_BINDING_SECRET
  } else {
    process.env.AIW_SESSION_BINDING_SECRET = originalSessionBindingSecret
  }
  if (originalDevSessionTokenMint === undefined) {
    delete process.env.AIW_DEV_SESSION_TOKEN_MINT
  } else {
    process.env.AIW_DEV_SESSION_TOKEN_MINT = originalDevSessionTokenMint
  }
}

function buildSession(overrides: Record<string, unknown> = {}) {
  return {
    id: "session-1",
    organization_id: "tenant_a",
    candidate_id: "candidate-1",
    task_prompt: "Analyze the corrected campaign data.",
    status: "active",
    policy: {
      assessment_mode: "assessment",
      assessment_type: "pro_intake_kickoff_v1",
      workspace_runtime: "candidate_workspace",
      retention_ttl_days: 30,
      raw_content_opt_in: true,
    },
    ...overrides,
  }
}

function assessmentSessionPolicy(overrides: Record<string, unknown> = {}) {
  return {
    assessment_mode: "assessment",
    assessment_type: "pro_intake_kickoff_v1",
    workspace_runtime: "candidate_workspace",
    retention_ttl_days: 30,
    raw_content_opt_in: true,
    preflight_acknowledged: false,
    ...overrides,
  }
}

function assessmentHeaders(
  cookieOverrides: Record<string, string | null> = {},
  headerOverrides: Record<string, string> = {},
): Record<string, string> {
  const cookieValues: Record<string, string> = {
    [cookieNames.token]: "candidate-token",
    [cookieNames.sessionId]: "session-1",
    [cookieNames.signature]: signSessionBinding("session-1"),
    [cookieNames.candidateId]: "candidate-1",
    [cookieNames.organizationId]: "tenant_a",
    [cookieNames.expiresAt]: "2099-07-30T18:00:00.000Z",
  }
  for (const [name, value] of Object.entries(cookieOverrides)) {
    if (value === null) {
      delete cookieValues[name]
    } else {
      cookieValues[name] = value
    }
  }
  mockCookies.mockResolvedValue({
    getAll: () => Object.entries(cookieValues).map(([name, value]) => ({ name, value })),
    get: (name: string) => {
      const value = cookieValues[name]
      return value === undefined ? undefined : { name, value }
    },
  })
  return {
    host: "localhost:3031",
    cookie: Object.entries(cookieValues)
      .map(([name, value]) => `${name}=${encodeURIComponent(value)}`)
      .join("; "),
    ...headerOverrides,
  }
}

describe("candidate session start route handler", () => {
  beforeEach(() => {
    process.env.AIW_SESSION_BINDING_SECRET = "a".repeat(64)
    delete process.env.AIW_DEV_SESSION_TOKEN_MINT
    mockCookies.mockReset()
    mockCookies.mockResolvedValue({ getAll: () => [], get: () => undefined })
    mockCreateAiwClientFromEnv.mockReset()
    mockIssueToken.mockReset()
    mockIngestEvents.mockReset()
    mockIssueToken.mockImplementation(async () => ({
      access_token: "candidate-token",
      expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    }))
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify(buildSession()), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    )
    mockCreateAiwClientFromEnv.mockReturnValue({
      config: {
        baseUrl: "http://api.test",
        candidateUserId: "candidate-1",
        organizationId: "tenant_a",
      },
      issueToken: mockIssueToken,
      ingestEvents: mockIngestEvents,
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    vi.useRealTimers()
    restoreEnv()
  })

  it("starts the URL's session while another session's cookies coexist", async () => {
    const response = await startCandidateSession(new Request("http://localhost:3031/session/session-1/start", {
      method: "POST", headers: assessmentHeaders(candidateSessionCookies("other")),
    }), { params: Promise.resolve({ id: "session-1" }) })
    expect(response.status).toBe(307)
    expect(fetch).toHaveBeenCalledWith("http://api.test/v1/sessions/session-1", expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer candidate-token" }),
    }))
    const writtenNames = response.headers.getSetCookie().map((cookie) => cookie.split("=")[0])
    expect(writtenNames).toEqual(Object.values(cookieNames))
  })

  it.each(["other session only", "legacy only"])("uses the existing unavailable path with %s", async (kind) => {
    const values = kind === "legacy only" ? legacyCandidateSessionCookies("session-1") : candidateSessionCookies("other")
    mockCookies.mockResolvedValue({ getAll: () => Object.entries(values).map(([name, value]) => ({ name, value })), get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
    const response = await startCandidateSession(new Request("http://localhost:3031/session/session-1/start?assessment=1", { method: "POST" }), {
      params: Promise.resolve({ id: "session-1" }),
    })
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe("/link-unavailable?reason=expired")
    expect(fetch).not.toHaveBeenCalled()
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it.each([
    ["", "/session/session-1/launch"],
    ["?candidate_id=candidate-1&organization_id=tenant_a&assessment=1&org_slug=tenant-a&next=%2Fsession%2Fsession-1&source=link", "/session/session-1/launch?next=%2Fsession%2Fsession-1&source=link"],
  ])("redirects GET %s to the side-effect-free launch confirmation", async (query, destination) => {
    const response = await showCandidateSessionLaunch(
      new Request(
        `http://localhost:3031/session/session-1/start${query}`,
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe(destination)
    expect(response.headers.get("set-cookie")).toBeNull()
    expect(mockCreateAiwClientFromEnv).not.toHaveBeenCalled()
    expect(fetch).not.toHaveBeenCalled()
  })

  it.each(["?assessment=1", "?candidate_id=candidate-1&organization_id=tenant_a&assessment=1"])("rejects assessment launch %s when the authentication cookies are missing without minting a token", async (query) => {
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined)
    const response = await startCandidateSession(
      new Request(
        `http://localhost:3031/session/session-1/start${query}`,
        {
          headers: assessmentHeaders({
            [cookieNames.token]: null,
            [cookieNames.sessionId]: null,
            [cookieNames.signature]: null,
            [cookieNames.candidateId]: null,
            [cookieNames.organizationId]: null,
          }),
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(
      "/link-unavailable?reason=expired",
    )
    expect(consoleError).toHaveBeenCalledWith(
      "[candidate/launch] link unavailable",
      {
        reason: "expired",
        sessionId: "session-1",
      },
    )
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it.each([
    [cookieNames.candidateId, "candidate-attacker"],
    [cookieNames.organizationId, "tenant-attacker"],
  ])("explicit query identity that differs from the bound cookies is rejected without minting a token: %s", async (cookieName, value) => {
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        {
          headers: assessmentHeaders({ [cookieName]: value }),
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(
      "/link-unavailable?reason=expired",
    )
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it("rejects assessment launch when the session binding signature is forged without minting a token", async () => {
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        {
          headers: assessmentHeaders({
            [cookieNames.signature]: "forged-signature",
          }),
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(
      "/link-unavailable?reason=expired",
    )
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it.each([
    ["missing", null],
    ["past", "2026-07-30T11:59:59.000Z"],
  ])(
    "routes an otherwise-valid assessment binding with a %s expiry cookie to the branded expired-link path",
    async (_case, expiresAt) => {
      vi.useFakeTimers()
      vi.setSystemTime(new Date("2026-07-30T12:00:00.000Z"))

      const response = await startCandidateSession(
        new Request(
          "http://localhost:3031/session/session-1/start",
          {
            headers: assessmentHeaders({
              [cookieNames.expiresAt]: expiresAt,
            }),
          },
        ),
        { params: Promise.resolve({ id: "session-1" }) },
      )

      expect(response.status).toBe(303)
      expect(response.headers.get("location")).toBe(
        "/link-unavailable?reason=expired",
      )
      expect(response.headers.get("set-cookie")).toBeNull()
      expect(mockIssueToken).not.toHaveBeenCalled()
    },
  )

  it("rejects non-assessment token minting when the dev-only flag is absent", async () => {
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined)
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a",
        { headers: { host: "localhost:3031" } },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(403)
    expect(await response.json()).toEqual({
      detail: "This session isn't available.",
    })
    expect(consoleError).toHaveBeenCalledWith(
      "[candidate/start] session unavailable",
      {
        reason: "AIW_DEV_SESSION_TOKEN_MINT is not enabled",
        sessionId: "session-1",
      },
    )
    expect(mockCreateAiwClientFromEnv).not.toHaveBeenCalled()
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it("logs bootstrap failures server-side without returning the internal message", async () => {
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined)
    mockCreateAiwClientFromEnv.mockImplementationOnce(() => {
      throw new Error(
        "Missing required environment variable: AIW_BOOTSTRAP_TOKEN",
      )
    })

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        { headers: { host: "localhost:3031" } },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(500)
    expect(await response.json()).toEqual({
      detail: "Session could not be started.",
    })
    expect(consoleError).toHaveBeenCalledWith(
      "Candidate session bootstrap failed.",
      expect.objectContaining({
        message:
          "Missing required environment variable: AIW_BOOTSTRAP_TOKEN",
      }),
    )
  })

  it("fails explicitly before setting cookies when the loaded session candidate differs from the cookie identity", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify(buildSession({ candidate_id: "other-candidate" })), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start",
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(403)
    expect(await response.json()).toEqual({ detail: "Session bootstrap identity mismatch." })
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("fails explicitly before setting cookies when the loaded session organization differs from the cookie identity", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify(buildSession({ organization_id: "tenant_b" })), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start",
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(403)
    expect(await response.json()).toEqual({ detail: "Session bootstrap identity mismatch." })
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("accepts a bare assessment POST with bound cookie identity", async () => {
    mockCreateAiwClientFromEnv.mockReturnValue({
      config: { baseUrl: "http://api.test", candidateUserId: "dev-candidate", organizationId: "dev-tenant" },
      issueToken: mockIssueToken,
      ingestEvents: mockIngestEvents,
    })
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          buildSession({
            policy: {
              assessment_mode: "assessment",
              assessment_type: "pro_intake_kickoff_v1",
              workspace_runtime: "candidate_workspace",
              retention_ttl_days: 30,
              raw_content_opt_in: true,
            },
          }),
        ),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      ),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start",
        { method: "POST", headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(mockIssueToken).not.toHaveBeenCalled()
    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.sessionId}=session-1`)
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.candidateId}=candidate-1`)
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.organizationId}=tenant_a`)
  })

  it.each(["?candidate_id=candidate-1", "?organization_id=tenant_a"])("resolves the remaining identity from cookies for %s", async (query) => {
    const response = await startCandidateSession(
      new Request(`http://localhost:3031/session/session-1/start${query}`, {
        method: "POST", headers: assessmentHeaders(),
      }),
      { params: Promise.resolve({ id: "session-1" }) },
    )
    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it("rejects cookie-authenticated assessment entry for a practice session", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(Response.json(buildSession({ policy: { assessment_mode: "practice" } })))
    const response = await startCandidateSession(
      new Request("http://localhost:3031/session/session-1/start", { method: "POST", headers: assessmentHeaders() }),
      { params: Promise.resolve({ id: "session-1" }) },
    )
    expect(response.status).toBe(409)
    expect(response.headers.get("set-cookie")).toBeNull()
    expect(mockIssueToken).not.toHaveBeenCalled()
  })

  it("rejects dev entry to an assessment session without an assessment request", async () => {
    process.env.AIW_DEV_SESSION_TOKEN_MINT = "1"
    const response = await startCandidateSession(
      new Request("http://localhost:3031/session/session-1/start", { method: "POST", headers: { host: "localhost:3031" } }),
      { params: Promise.resolve({ id: "session-1" }) },
    )
    expect(response.status).toBe(400)
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("writes the workspace URL with the current attempt and drops the assessment mode flag", async () => {
    // DEFECT 2: the workspace URL must reflect the current attempt (attempt=2 on
    // Attempt 2), never the leaked assessment=1 mode flag that reads as "attempt 1".
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          buildSession({
            policy: {
              assessment_mode: "assessment",
              assessment_type: "pro_intake_kickoff_v1",
              workspace_runtime: "candidate_workspace",
              retention_ttl_days: 30,
              raw_content_opt_in: true,
              attempt_index: 2,
              attempt_role: "final_memo",
            },
          }),
        ),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=2")
    expect(response.headers.get("location")).not.toContain("assessment=")
  })

  it("strips an assessment flag embedded in an allowed next path and writes only attempt", async () => {
    // DEFECT 2 / P2: the `next` path may embed forbidden params
    // (next=/session/{id}?assessment=1); the outer-param filter does not catch those,
    // so the destination itself is scrubbed. Final URL carries attempt, never assessment.
    const encodedNext = encodeURIComponent("/session/session-1?assessment=1")
    const response = await startCandidateSession(
      new Request(
        `http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1&next=${encodedNext}`,
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
    expect(response.headers.get("location")).not.toContain("assessment=")
  })

  it("posts both preflight events without form values before redirecting", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify(buildSession({ policy: assessmentSessionPolicy() })), {
        status: 200, headers: { "Content-Type": "application/json" },
      }),
    )
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        { method: "POST", headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )
    expect(mockIngestEvents).toHaveBeenCalledWith("candidate-token", "session-1", [
      {
        event_type: "candidate_preflight_acknowledged",
        payload: {
          acknowledged_items: ["task_expectations", "ai_policy", "feedback_visibility"],
          surface: "cowork_workspace",
          assessment_type: "pro_intake_kickoff_v1",
        },
      },
      { event_type: "preflight_completed", payload: { source: "entry_launch" } },
    ])
    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
  })

  it("skips the acknowledgement relay when the session is already acknowledged", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          buildSession({ policy: assessmentSessionPolicy({ preflight_acknowledged: true }) }),
        ),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        { method: "POST", headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(mockIngestEvents).not.toHaveBeenCalled()
  })

  it.each([409])(
    "surfaces an acknowledgement relay status %i without redirecting",
    async (status) => {
      vi.mocked(fetch).mockResolvedValueOnce(
        new Response(
          JSON.stringify(buildSession({ policy: assessmentSessionPolicy() })),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      mockIngestEvents.mockRejectedValueOnce(
        new AiwApiError("conflict", {
          status,
          errorCode: "preflight_conflict",
          errorDetail: "assessment preflight acknowledgement failed",
        }),
      )

      const response = await startCandidateSession(
        new Request(
          "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
          { method: "POST", headers: assessmentHeaders() },
        ),
        { params: Promise.resolve({ id: "session-1" }) },
      )

      expect(response.status).toBe(status)
      expect(await response.json()).toEqual({
        detail: "assessment preflight acknowledgement failed",
      })
      expect(response.headers.get("location")).toBeNull()
    },
  )

  it("sets assessment cookies to the remaining backend token lifetime", async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-07-30T12:00:00.000Z"))

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        {
          headers: assessmentHeaders({
            [cookieNames.expiresAt]: "2026-07-30T18:00:00.000Z",
          }),
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    const setCookie = response.headers.get("set-cookie") ?? ""
    expect(response.status).toBe(307)
    expect(
      setCookie.match(new RegExp(`${cookieNames.token}=candidate-token.*?Max-Age=(\\d+)`))?.[1],
    ).toBe("21600")
    expect(setCookie).not.toContain("Max-Age=7200")
  })

  it("routes a token that expires during the session lookup to the branded expired-link path", async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-07-30T12:00:00.000Z"))
    vi.mocked(fetch).mockImplementationOnce(async () => {
      vi.setSystemTime(new Date("2026-07-30T12:00:02.000Z"))
      return new Response(JSON.stringify(buildSession()), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    })

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        {
          headers: assessmentHeaders({
            [cookieNames.expiresAt]: "2026-07-30T12:00:01.000Z",
          }),
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(
      "/link-unavailable?reason=expired",
    )
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("falls back to the session route when next is protocol-relative", async () => {
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1&next=//evil.test/session/session-1",
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.sessionId}=session-1`)
  })

  it("falls back to the session route when next targets the dev login handoff", async () => {
    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1&next=/dev/complete-login?access_token=attacker-token",
        { headers: assessmentHeaders() },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1?attempt=1")
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.sessionId}=session-1`)
  })

  async function startWithUpstreamStatus(
    status: number,
    headerOverrides: Record<string, string> = {},
  ) {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: `upstream ${status}` }), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    )
    return startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a&assessment=1",
        { headers: assessmentHeaders({}, headerOverrides) },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )
  }

  // ADR 0014 D39 / rule 6: only genuine link-lifecycle failures degrade to the
  // branded page; everything else surfaces an explicit error (never masked as
  // "expired"). The branded Location is RELATIVE (open-redirect safe).
  describe("upstream status → behavior matrix", () => {
    it.each([
      [404, "/link-unavailable?reason=not_found"],
      [410, "/link-unavailable?reason=expired"],
      [401, "/link-unavailable?reason=expired"],
    ])("status %i redirects to the branded page with a relative Location and no cookies", async (status, location) => {
      const response = await startWithUpstreamStatus(status)
      expect(response.status).toBe(303)
      expect(response.headers.get("location")).toBe(location)
      expect(response.headers.get("set-cookie")).toBeNull()
    })

    it.each([403, 503])("status %i surfaces an explicit error, not a link-unavailable redirect", async (status) => {
      const response = await startWithUpstreamStatus(status)
      expect(response.status).toBe(status)
      const body = await response.json()
      expect(typeof body.detail).toBe("string")
      expect(body.detail.length).toBeGreaterThan(0)
      expect(response.headers.get("location")).toBeNull()
    })
  })

  it("does not build the branded redirect from a forged Host / X-Forwarded-Host header (no open redirect)", async () => {
    const response = await startWithUpstreamStatus(404, {
      host: "evil.example",
      "x-forwarded-host": "attacker.test",
      "x-forwarded-proto": "https",
    })
    expect(response.status).toBe(303)
    const location = response.headers.get("location")
    // Relative path only — never an attacker-controlled absolute origin.
    expect(location).toBe("/link-unavailable?reason=not_found")
    expect(location).not.toMatch(/^https?:\/\//)
    expect(location).not.toContain("evil.example")
    expect(location).not.toContain("attacker.test")
  })

  it("preserves non-assessment token minting when the dev-only flag is enabled", async () => {
    process.env.AIW_DEV_SESSION_TOKEN_MINT = "1"
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          buildSession({
            policy: {
              assessment_mode: "assessment_ai_assisted",
              retention_ttl_days: 30,
              raw_content_opt_in: true,
            },
          }),
        ),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      ),
    )

    const response = await startCandidateSession(
      new Request(
        "http://localhost:3031/session/session-1/start?candidate_id=candidate-1&organization_id=tenant_a",
        { headers: { host: "localhost:3031" } },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3031/session/session-1")
    expect(response.headers.get("set-cookie")).toContain(`${cookieNames.sessionId}=session-1`)
    expect(mockIssueToken).toHaveBeenCalledWith("candidate", "candidate-1", {
      organizationId: "tenant_a",
      expiresInSeconds: 3600,
    })
  })
})
