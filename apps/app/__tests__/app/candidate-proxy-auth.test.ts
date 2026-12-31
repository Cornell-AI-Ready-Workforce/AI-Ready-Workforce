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

import { GET as listCandidateArtifacts } from "@/app/api/candidate/[sessionId]/workspace/artifacts/route"
import { GET as getCandidateConversation } from "@/app/api/candidate/[sessionId]/workspace/conversation/route"
import { GET as getCandidateProgress } from "@/app/api/candidate/[sessionId]/workspace/progress/route"
import { GET as getCandidateDebrief } from "@/app/api/candidate/[sessionId]/debrief/route"
import { GET as getCandidateScoringJob } from "@/app/api/candidate/[sessionId]/scoring-job/route"
import { GET as getCandidateFeedbackChat } from "@/app/api/candidate/[sessionId]/feedback-chat/route"
import { GET as getCandidateSelfAssessment } from "@/app/api/candidate/[sessionId]/self-assessment/route"
import { POST as recordFeedbackDisplay } from "@/app/api/candidate/[sessionId]/feedback-instance/[instanceId]/displayed/route"
import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { candidateSessionCookies, legacyCandidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"

const cookieNames = assessmentSessionCookieNames("session-1")

describe("candidate API proxy authentication", () => {
  const issueToken = vi.fn()

  beforeEach(() => {
    vi.stubEnv("NODE_ENV", "production")
    vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    issueToken.mockReset()
    issueToken.mockResolvedValue({ access_token: "bootstrap-replacement-jwt" })
    mockCreateAiwClientFromEnv.mockReset()
    mockCreateAiwClientFromEnv.mockReturnValue({
      config: {
        candidateUserId: "candidate-dev",
        organizationId: "organization-dev",
      },
      issueToken,
    })
    const values: Record<string, string> = {
      [cookieNames.csrf]: "csrf-token",
      [cookieNames.token]: "expired-candidate-jwt",
      [cookieNames.sessionId]: "session-1",
      [cookieNames.signature]: signSessionBinding("session-1"),
      [cookieNames.candidateId]: "candidate-1",
      [cookieNames.organizationId]: "tenant-a-id",
      [cookieNames.orgSlug]: "tenant-a",
    }
    mockCookies.mockReset()
    mockCookies.mockResolvedValue({
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: vi.fn(),
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  describe.each([
    ["workspace/artifacts", listCandidateArtifacts, "sessions"],
    ["workspace/conversation", getCandidateConversation, "sessions"],
    ["workspace/progress", getCandidateProgress, "sessions"],
    ["debrief", getCandidateDebrief, "assessment-sessions"],
    ["scoring-job", getCandidateScoringJob, "sessions"],
    ["self-assessment", getCandidateSelfAssessment, "assessment-sessions"],
    ["feedback-chat", getCandidateFeedbackChat, "sessions"],
  ] as const)("%s conditional polling", (path, handler, resource) => {
    it("forwards If-None-Match and preserves a changed 200 body and ETag", async () => {
      const body = { items: [{ id: "new-item" }] }
      const apiFetch = vi.fn().mockResolvedValue(Response.json(body, {
        headers: { ETag: '"new-version"', "Cache-Control": "private, no-cache" },
      }))
      vi.stubGlobal("fetch", apiFetch)

      const response = await handler(new Request(
        `https://app.test/api/candidate/session-1/${path}`,
        { headers: { "If-None-Match": '"old-version"' } },
      ), { params: Promise.resolve({ sessionId: "session-1" }) })

      expect(response.status).toBe(200)
      await expect(response.json()).resolves.toEqual(body)
      expect(response.headers.get("ETag")).toBe('"new-version"')
      expect(response.headers.get("Cache-Control")).toBe("private, no-cache")
      expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
        `https://api.aiw.example.test/v1/${resource}/session-1/${path}`,
        expect.objectContaining({ headers: expect.objectContaining({ "If-None-Match": '"old-version"' }) }),
      )
    })

    it("passes a matching 304 through with ETag and no body", async () => {
      const apiFetch = vi.fn().mockResolvedValue(new Response(null, {
        status: 304,
        headers: { ETag: '"same-version"', "Cache-Control": "private, no-cache" },
      }))
      vi.stubGlobal("fetch", apiFetch)

      const response = await handler(new Request(
        `https://app.test/api/candidate/session-1/${path}`,
        { headers: { "If-None-Match": '"same-version"' } },
      ), { params: Promise.resolve({ sessionId: "session-1" }) })

      expect(response.status).toBe(304)
      expect(response.body).toBeNull()
      expect(await response.text()).toBe("")
      expect(response.headers.get("ETag")).toBe('"same-version"')
      expect(response.headers.get("Cache-Control")).toBe("private, no-cache")
      expect(response.headers.get("X-Request-Id")).toBeTruthy()
      expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
        `https://api.aiw.example.test/v1/${resource}/session-1/${path}`,
        expect.objectContaining({ headers: expect.objectContaining({ "If-None-Match": '"same-version"' }) }),
      )
    })
  })

  it.each(["feedback_withheld", "self_assessment_required", "study_exit"])("preserves the debrief gate %s", async (detail) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail }, { status: 409 })))
    const response = await getCandidateDebrief(new Request("https://app.test/api/candidate/session-1/debrief"), {
      params: Promise.resolve({ sessionId: "session-1" }),
    })
    expect(response.status).toBe(409)
    expect(await response.json()).toMatchObject({ error_code: detail })
  })

  it("forwards each session's bearer and organization when both cookie sets coexist", async () => {
    const values = { ...candidateSessionCookies("a"), ...candidateSessionCookies("b") }
    mockCookies.mockResolvedValue({ get: (name: string) => values[name as keyof typeof values] === undefined ? undefined : { value: values[name as keyof typeof values] } })
    const apiFetch = vi.fn().mockImplementation(async () => Response.json({ recorded: true }))
    vi.stubGlobal("fetch", apiFetch)
    for (const id of ["a", "b"]) {
      const response = await recordFeedbackDisplay(new Request(`https://app.test/api/candidate/${id}/feedback-instance/instance-1/displayed`, {
        method: "POST", headers: { "X-CSRF-Token": `csrf-${id}` }, body: JSON.stringify({ outcome: "displayed" }),
      }), { params: Promise.resolve({ sessionId: id, instanceId: "instance-1" }) })
      expect(response.status).toBe(200)
      expect(apiFetch).toHaveBeenLastCalledWith(expect.stringContaining(`/sessions/${id}/`), expect.objectContaining({
        headers: expect.objectContaining({ Authorization: `Bearer token-${id}`, "X-AIW-Org-Slug": `org-${id}` }),
      }))
    }
  })

  it.each(["other session only", "legacy only", "wrong signature", "wrong bound id"])("rejects %s without forwarding", async (kind) => {
    const names = assessmentSessionCookieNames("a")
    const values = kind === "legacy only" ? legacyCandidateSessionCookies("a") : candidateSessionCookies(kind === "other session only" ? "b" : "a")
    if (kind === "wrong signature") values[names.signature] = signSessionBinding("b")
    if (kind === "wrong bound id") {
      values[names.sessionId] = "b"
      values[names.signature] = signSessionBinding("b")
    }
    mockCookies.mockResolvedValue({ get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    const response = await listCandidateArtifacts(new Request("https://app.test/api/candidate/a/workspace/artifacts"), {
      params: Promise.resolve({ sessionId: "a" }),
    })
    expect(response.status).toBe(kind === "wrong bound id" ? 403 : 401)
    await expect(response.json()).resolves.toEqual({ detail: kind === "wrong bound id" ? "Session mismatch" : kind === "wrong signature" ? "Session binding is invalid" : "Reopen your emailed assessment link." })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("refuses a mutation for session A with session B's CSRF token", async () => {
    const values = { ...candidateSessionCookies("a"), ...candidateSessionCookies("b") }
    mockCookies.mockResolvedValue({ get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    const response = await recordFeedbackDisplay(new Request("https://app.test/api/candidate/a/feedback-instance/instance-1/displayed", {
      method: "POST", headers: { "X-CSRF-Token": "csrf-b" }, body: JSON.stringify({ outcome: "displayed" }),
    }), { params: Promise.resolve({ sessionId: "a", instanceId: "instance-1" }) })
    expect(response.status).toBe(403)
    await expect(response.json()).resolves.toEqual({ detail: "CSRF token mismatch" })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("maps an upstream 401 without retrying through bootstrap token minting", async () => {
    const apiFetch = vi.fn().mockResolvedValue(
      Response.json({ detail: "Candidate session expired" }, { status: 401 }),
    )
    vi.stubGlobal("fetch", apiFetch)
    const handler = createCandidateRouteHandler("workspace/artifacts")

    const response = await handler(
      new Request(
        "https://app.aiw.example.test/api/candidate/sessions/session-1/workspace/artifacts",
      ),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(401)
    await expect(response.json()).resolves.toEqual({
      detail: "Candidate session expired. Reopen your emailed assessment link.",
      error_code: "candidate_session_expired",
      request_id: expect.any(String),
    })
    expect(response.headers.get("X-Request-Id")).toBeTruthy()
    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(issueToken).not.toHaveBeenCalled()
  })

  it("sanitizes missing configuration and includes a correlation id", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "")
    const handler = createCandidateRouteHandler("workspace/artifacts")

    const response = await handler(new Request("https://app.test/api/candidate/session-1"), {
      params: Promise.resolve({ sessionId: "session-1" }),
    })

    expect(response.status).toBe(503)
    const body = await response.json()
    expect(body).toEqual({
      detail: "The assessment service is temporarily unavailable. Try again.",
      error_code: "candidate_service_unavailable",
      request_id: expect.any(String),
    })
    expect(response.headers.get("X-Request-Id")).toBe(body.request_id)
    expect(JSON.stringify(body)).not.toContain("AIW_API_BASE_URL")
  })

  it("sanitizes transport failures and malformed upstream failure bodies", async () => {
    const handler = createCandidateRouteHandler("workspace/artifacts")
    for (const failure of [
      new Error("provider DNS failure containing secret text"),
      new Response("provider stack trace containing secret text", { status: 500 }),
    ]) {
      vi.stubGlobal("fetch", vi.fn().mockImplementation(() =>
        failure instanceof Response ? Promise.resolve(failure) : Promise.reject(failure),
      ))
      const response = await handler(new Request("https://app.test/api/candidate/session-1"), {
        params: Promise.resolve({ sessionId: "session-1" }),
      })
      expect(response.status).toBe(502)
      expect(await response.text()).not.toContain("secret text")
      expect(response.headers.get("X-Request-Id")).toBeTruthy()
    }
  })

  it("preserves a typed assistant provider failure instead of reporting whole-service unavailability", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: {
        detail: "assistant_turn_provider_unavailable",
        error_code: "assistant_turn_provider_unavailable",
      },
    }, { status: 503 })))
    const handler = createCandidateRouteHandler("workspace/assistant/turn")

    const response = await handler(new Request("https://app.test/api/candidate/session-1"), {
      params: Promise.resolve({ sessionId: "session-1" }),
    })

    expect(response.status).toBe(503)
    await expect(response.json()).resolves.toEqual({
      detail: "The AI Assistant couldn’t respond. Try again.",
      error_code: "assistant_turn_provider_unavailable",
      request_id: expect.any(String),
    })
  })

  it("rejects malformed successful responses with a stable envelope", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response("provider stack trace containing secret text", { status: 200 }),
    ))
    const handler = createCandidateRouteHandler("workspace/artifacts")

    const response = await handler(new Request("https://app.test/api/candidate/session-1"), {
      params: Promise.resolve({ sessionId: "session-1" }),
    })

    expect(response.status).toBe(502)
    expect(await response.text()).not.toContain("secret text")
    expect(response.headers.get("X-Request-Id")).toBeTruthy()
  })

  it("preserves a stale-revision conflict without forwarding raw error prose", async () => {
    const currentRevision = { revision_id: "revision-2", content: "candidate draft" }
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "provider detail containing secret text",
      error_code: "stale_base_revision",
      current_revision: currentRevision,
    }, { status: 409 })))
    const handler = createCandidateRouteHandler("workspace/artifacts/artifact-1/revisions")

    const response = await handler(new Request("https://app.test/api/candidate/session-1"), {
      params: Promise.resolve({ sessionId: "session-1" }),
    })

    expect(response.status).toBe(409)
    await expect(response.json()).resolves.toEqual({
      detail: "The file changed since you started editing.",
      error_code: "stale_base_revision",
      request_id: expect.any(String),
      current_revision: currentRevision,
    })
  })

  it.each(["candidate_session_time_expired", "candidate_workspace_deliverable_artifact_ineligible"])("preserves %s as a stable error_code", async (code) => {
    // WS19 P-2/P-3: the backend resolves the time-expired detail to the generic
    // status error_code "conflict"; the proxy re-derives the marker from
    // error_detail so the workspace can route forward instead of erroring.
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: code,
      error_code: "conflict",
      error_detail: code,
    }, { status: 409 })))
    const handler = createCandidateRouteHandler("workspace/progress")

    const response = await handler(
      new Request("https://app.test/api/candidate/session-1/workspace/progress"),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(409)
    const body = await response.json()
    expect(body.error_code).toBe(code)
  })

  it.each(["error_detail", "detail"])("maps a conversation conflict from %s without exposing the detail", async (field) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      error_code: "conflict",
      [field]: "candidate_workspace_conversation_malformed",
    }, { status: 409 })))

    const response = await getCandidateConversation(
      new Request("https://app.test/api/candidate/session-1/workspace/conversation"),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(409)
    await expect(response.json()).resolves.toEqual({
      detail: "The workspace request could not be completed.",
      error_code: "candidate_workspace_conversation_malformed",
      request_id: expect.any(String),
    })
  })

  it("tells a candidate with an expired session cookie to reopen the emailed assessment link", async () => {
    mockCookies.mockResolvedValue({
      get: () => undefined,
    })

    const response = await listCandidateArtifacts(
      new Request("http://localhost:3031/api/candidate/session-1/workspace/artifacts"),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(401)
    const body = await response.json()
    expect(body.detail).toMatch(/link/i)
    expect(body.detail.length).toBeGreaterThan(0)
  })

  it("returns 400 without forwarding when a mutation body cannot be read", async () => {
    const values: Record<string, string> = {
      [cookieNames.token]: "candidate-jwt",
      [cookieNames.sessionId]: "session-1",
      [cookieNames.signature]: signSessionBinding("session-1"),
      [cookieNames.orgSlug]: "tenant-a",
      [cookieNames.csrf]: "csrf-token",
    }
    mockCookies.mockResolvedValue({
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
    })
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    const request = new Request(
      "https://app.aiw.example.test/api/candidate/session-1/workspace/messages",
      {
        method: "POST",
        headers: { "X-CSRF-Token": "csrf-token" },
        body: "message",
      },
    )
    vi.spyOn(request, "arrayBuffer").mockRejectedValue(new Error("body stream failed"))
    const handler = createCandidateRouteHandler("workspace/messages")

    const response = await handler(request, {
      params: Promise.resolve({ sessionId: "session-1" }),
    })

    expect(response.status).toBe(400)
    await expect(response.json()).resolves.toEqual({
      detail: "Request body could not be read.",
    })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("forwards feedback display observations and preserves an empty 204", async () => {
    const apiFetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal("fetch", apiFetch)
    const body = JSON.stringify({ outcome: "displayed" })
    const response = await recordFeedbackDisplay(new Request(
      "https://app.test/api/candidate/session-1/feedback-instance/instance-1/displayed",
      { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": "csrf-token" }, body },
    ), { params: Promise.resolve({ sessionId: "session-1", instanceId: "instance-1" }) })

    expect(response.status).toBe(204)
    expect(await response.text()).toBe("")
    expect(response.headers.get("X-Request-Id")).toBeTruthy()
    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
      "https://api.aiw.example.test/v1/sessions/session-1/feedback-instance/instance-1/displayed",
      expect.objectContaining({ method: "POST", headers: expect.objectContaining({ Authorization: "Bearer expired-candidate-jwt" }) }),
    )
    expect(new TextDecoder().decode(apiFetch.mock.calls[0][1].body)).toBe(body)
  })

})
