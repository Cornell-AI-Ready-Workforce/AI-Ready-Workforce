import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
}))

import { GET as launchAssessment } from "@/app/assessment/start/route"
import { POST as startCandidateSession } from "@/app/(candidate)/session/[id]/start/route"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"

const cookieNames = assessmentSessionCookieNames("session-1")

describe("assessment start route production authentication", () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-07-30T06:00:00.000Z"))
    vi.stubEnv("NODE_ENV", "production")
    vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
    vi.stubEnv("AIW_APP_BASE_URL", "https://app.aiw.example.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    vi.stubEnv("AIW_BOOTSTRAP_AUTH_ENABLED", "false")
    vi.stubEnv("AIW_DEV_PORTAL_ENABLED", "false")
    vi.stubEnv("AIW_BOOTSTRAP_TOKEN", "")
    vi.stubEnv("AIW_DEV_ORGANIZATION_ID", "")
    vi.stubEnv("AIW_DEV_ADMIN_USER_ID", "")
    vi.stubEnv("AIW_DEV_CANDIDATE_USER_ID", "")
    mockCookies.mockReset()
    mockCookies.mockResolvedValue({ getAll: () => [] })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
    vi.useRealTimers()
  })

  it("consumes the assessment token into an authenticated candidate session without bootstrap auth", async () => {
    const apiFetch = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url

      if (url.endsWith("/v1/auth/token")) {
        throw new Error("production assessment launch must not call bootstrap auth")
      }
      if (url.endsWith("/v1/assessment-launch")) {
        expect(init?.method).toBe("POST")
        expect(init?.headers).toMatchObject({
          "X-Forwarded-For": "198.51.100.42",
        })
        expect(init?.headers).not.toMatchObject({
          "X-Bootstrap-Token": expect.any(String),
        })
        expect(JSON.parse(String(init?.body))).toEqual({
          token: "one-time-assessment-token",
        })
        return Response.json(
          {
            access_token: "candidate-session-jwt",
            token_type: "bearer",
            expires_at: "2026-07-30T12:00:00.000Z",
            kid: "prod-v1",
            organization_slug: "tenant-a",
            session_id: "session-1",
            candidate_id: "candidate-1",
            organization_id: "tenant-a-id",
            participant_id: "participant-1",
            run_id: "run-1",
            is_preview: false,
            session_start_url:
              "/session/session-1/start",
            session_bootstrap: {
              session_id: "session-1",
              candidate_id: "candidate-1",
              organization_id: "tenant-a-id",
              task_family_id: "family-1",
              runtime: "candidate_workspace",
            },
          },
          { status: 201 },
        )
      }
      if (url.endsWith("/v1/sessions/session-1")) {
        expect(init?.headers).toMatchObject({
          Authorization: "Bearer candidate-session-jwt",
          "X-AIW-Org-Slug": "tenant-a",
        })
        return Response.json({
          id: "session-1",
          organization_id: "tenant-a-id",
          candidate_id: "candidate-1",
          task_prompt: "Review the source pack.",
          status: "active",
          policy: {
            assessment_mode: "assessment",
          },
        })
      }
      if (url.endsWith("/v1/sessions/session-1/events")) {
        expect(JSON.parse(String(init?.body))).toEqual({
          events: [
            {
              event_type: "candidate_preflight_acknowledged",
              payload: {
                acknowledged_items: ["task_expectations", "ai_policy", "feedback_visibility"],
                surface: "cowork_workspace",
              },
            },
            { event_type: "preflight_completed", payload: { source: "entry_launch" } },
          ],
        })
        return Response.json({ accepted: 2 }, { status: 202 })
      }
      throw new Error(`unexpected API request: ${url}`)
    })
    vi.stubGlobal("fetch", apiFetch)

    const response = await launchAssessment(
      new Request(
        "https://tenant-a.aiw.example.test/assessment/start?token=one-time-assessment-token",
        {
          headers: {
            "x-forwarded-for": "203.0.113.9, 198.51.100.42",
          },
        },
      ),
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe(
      "/session/session-1/start",
    )
    const sessionCookies = response.headers.get("set-cookie") ?? ""
    expect(sessionCookies).toContain(`${cookieNames.token}=candidate-session-jwt`)
    expect(sessionCookies).toContain(`${cookieNames.sessionId}=session-1`)
    expect(sessionCookies).toContain(`${cookieNames.signature}=`)
    expect(sessionCookies).toContain(`${cookieNames.candidateId}=candidate-1`)
    expect(sessionCookies).toContain(
      `${cookieNames.organizationId}=tenant-a-id`,
    )
    expect(sessionCookies).toContain(`${cookieNames.orgSlug}=tenant-a`)
    expect(sessionCookies).toContain(
      `${cookieNames.expiresAt}=2026-07-30T12%3A00%3A00.000Z`,
    )
    expect(sessionCookies).toContain(`${cookieNames.csrf}=`)
    expect(sessionCookies).toContain("Secure")
    expect(sessionCookies).toContain("Path=/")
    expect(
      sessionCookies.match(
        new RegExp(`${cookieNames.token}=candidate-session-jwt.*?Max-Age=(\\d+)`),
      )?.[1],
    ).toBe("21600")

    const cookieHeader = [
      cookieNames.token,
      cookieNames.sessionId,
      cookieNames.signature,
      cookieNames.candidateId,
      cookieNames.organizationId,
      cookieNames.orgSlug,
      cookieNames.expiresAt,
    ]
      .map((name) => {
        const value = sessionCookies.match(new RegExp(`${name}=([^;,]+)`))?.[1]
        expect(value, `${name} cookie`).toBeTruthy()
        return `${name}=${value}`
      })
      .join("; ")
    const cookieValues = new Map(
      cookieHeader.split("; ").map((pair) => {
        const [name, ...valueParts] = pair.split("=")
        return [name, decodeURIComponent(valueParts.join("="))]
      }),
    )
    mockCookies.mockResolvedValue({
      getAll: () => [...cookieValues].map(([name, value]) => ({ name, value })),
      get: (name: string) => {
        const value = cookieValues.get(name)
        return value === undefined ? undefined : { name, value }
      },
    })
    const started = await startCandidateSession(
      new Request(
        "https://tenant-a.aiw.example.test/session/session-1/start",
        {
          method: "POST",
          headers: {
            cookie: cookieHeader,
            host: "tenant-a.aiw.example.test",
            "x-forwarded-proto": "https",
          },
        },
      ),
      { params: Promise.resolve({ id: "session-1" }) },
    )

    expect(started.status).toBe(307)
    expect(started.headers.get("location")).toBe(
      "https://tenant-a.aiw.example.test/session/session-1?attempt=1",
    )
    expect(
      (started.headers.get("set-cookie") ?? "").match(
        new RegExp(`${cookieNames.token}=candidate-session-jwt.*?Max-Age=(\\d+)`),
      )?.[1],
    ).toBe("21600")
    expect(apiFetch).toHaveBeenCalledTimes(3)
  })
})
