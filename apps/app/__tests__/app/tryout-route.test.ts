import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { createHash } from "node:crypto"

const { mockCookies, mockHeaders, mockRead, mockEntry, mockLaunch, mockSession, mockEvents } = vi.hoisted(() => ({
  mockCookies: vi.fn(), mockHeaders: vi.fn(), mockRead: vi.fn(), mockEntry: vi.fn(),
  mockLaunch: vi.fn(), mockSession: vi.fn(), mockEvents: vi.fn(),
}))

vi.mock("next/headers", () => ({ cookies: mockCookies, headers: mockHeaders }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({
  getOpenEntryView: mockRead, openEntry: mockEntry, launchAssessment: mockLaunch, getSession: mockSession,
  ingestEvents: mockEvents,
}) }))

import { POST } from "@/app/tryout/start/route"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { readTryoutLaunch } from "@/lib/aiw/tryout-launch"
import { TRYOUT_VISITOR_HEADER } from "@/lib/aiw/tryout-visitor"
import { AiwApiError } from "@/lib/aiw/types"

const ORIGIN = "https://aiw.test"
const SESSION = "56331363-fde3-49b1-bd43-7667044c75db"
const VISITOR = "4b632b0f-f450-402e-b10d-f9af6b12f18f"
const VERSION = "1".repeat(64)
const view = { mode: "begin", time_limit_minutes: 20, second_task: false, version: VERSION }
const session = {
  id: SESSION, candidate_id: "candidate", organization_id: "org", task_prompt: "Synthetic local task",
  policy: { assessment_mode: "assessment", attempt_role: "single", attempt_index: 1, time_limit_minutes: 20 },
}

function submit(offer: string, headers: Record<string, string> = { Origin: ORIGIN }) {
  return POST(new Request(`${ORIGIN}/tryout/start`, {
    method: "POST", headers, body: new URLSearchParams({ offer }),
  }))
}

describe("tryout launch", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    mockCookies.mockResolvedValue({ get: () => ({ value: VISITOR }), getAll: () => [] })
    mockHeaders.mockResolvedValue(new Headers({ [TRYOUT_VISITOR_HEADER]: VISITOR }))
    mockRead.mockResolvedValue(view)
    mockEntry.mockResolvedValue({ start_url: "/assessment/start?token=fixture-token" })
    mockLaunch.mockResolvedValue({
      session_id: SESSION, access_token: "fixture-access", candidate_id: "candidate", organization_id: "org",
      session_start_url: `/session/${SESSION}/start`, expires_at: new Date(Date.now() + 3600000).toISOString(),
    })
    mockSession.mockResolvedValue(session)
  })

  afterEach(() => {
    vi.unstubAllEnvs()
    vi.clearAllMocks()
  })

  it("reads the launch policy and starts only after the participant submits the form", async () => {
    mockHeaders.mockResolvedValue(new Headers({
      [TRYOUT_VISITOR_HEADER]: VISITOR, "x-aiw-org-slug": "pilot", "x-forwarded-for": "198.51.100.9",
    }))
    const offer = await readTryoutLaunch()
    expect(offer).toMatchObject({ mode: "begin", timeLimitMinutes: 20, secondTask: false })
    expect(mockRead).toHaveBeenCalledWith({ visitorId: null, orgSlug: "pilot" }, "198.51.100.9")
    expect(mockEntry).not.toHaveBeenCalled()
    expect(mockLaunch).not.toHaveBeenCalled()
    expect(mockEvents).not.toHaveBeenCalled()

    const headers = { Origin: ORIGIN, "x-aiw-org-slug": "pilot", "x-forwarded-for": "198.51.100.9" }
    const response = await submit(offer.offer, headers)
    const visitor = mockEntry.mock.calls[0][0].visitorId
    expect(mockEntry).toHaveBeenCalledWith({ visitorId: visitor, orgSlug: "pilot", viewVersion: VERSION }, "198.51.100.9")
    expect(response.status).toBe(303)
    expect(response.headers.get("location")).toBe(`/session/${SESSION}?attempt=1`)
    expect(response.headers.get("set-cookie")).toContain(`aiw_open_visitor=${visitor}; Path=/tryout;`)
    expect(response.headers.get("set-cookie")).toContain(`aiw-session.${SESSION}=fixture-access`)
    expect(mockEvents).toHaveBeenCalledWith("fixture-access", SESSION, expect.arrayContaining([
      expect.objectContaining({ event_type: "candidate_preflight_acknowledged" }),
    ]))

    mockSession.mockResolvedValue({ ...session, policy: { ...session.policy, preflight_acknowledged: true } })
    const retried = await submit(offer.offer, headers)
    expect(retried.headers.get("location")).toBe(response.headers.get("location"))
    expect(mockEntry.mock.calls[1][0].visitorId).toBe(visitor)
    expect(mockEvents).toHaveBeenCalledTimes(1)
  })

  it("refreshes the displayed policy when a run changes between view and start", async () => {
    const offer = await readTryoutLaunch()
    mockEntry.mockRejectedValueOnce(new AiwApiError("changed", {
      status: 409, errorCode: "conflict", errorDetail: "open_entry_view_changed",
    }))
    const stale = await submit(offer.offer)
    expect(stale.headers.get("location")).toBe("/tryout")
    expect(mockLaunch).not.toHaveBeenCalled()

    mockSession.mockResolvedValue({ ...session, policy: { ...session.policy, time_limit_minutes: 30 } })
    const changed = await submit(offer.offer)
    expect(changed.headers.get("location")).toBe("/tryout")
    expect(changed.headers.get("set-cookie")).toContain("aiw_open_visitor=")
    expect(mockEvents).not.toHaveBeenCalled()
  })

  it("continues an existing visitor to feedback with its existing identifier", async () => {
    mockHeaders.mockResolvedValue(new Headers())
    mockRead.mockResolvedValue({ ...view, mode: "continue" })
    mockLaunch.mockImplementation(async () => ({
      session_id: SESSION, access_token: "fixture-access", candidate_id: "candidate", organization_id: "org",
      session_start_url: `/session/${SESSION}/feedback`, expires_at: new Date(Date.now() + 3600000).toISOString(),
    }))
    const offer = await readTryoutLaunch()
    const response = await submit(offer.offer)
    expect(offer.mode).toBe("continue")
    expect(mockEntry.mock.calls[0][0].visitorId).toBe(VISITOR)
    expect(response.headers.get("location")).toBe(`/session/${SESSION}/feedback`)
    expect(mockEvents).not.toHaveBeenCalled()
  })

  it("requires the form's origin, organization, and browser cookie", async () => {
    const offer = await readTryoutLaunch()
    expect((await submit(offer.offer, {})).status).toBe(403)
    expect((await submit(offer.offer, { Origin: ORIGIN, "x-aiw-org-slug": "pilot" })).headers.get("location")).toBe("/tryout")
    expect((await submit("stale")).headers.get("location")).toBe("/tryout")
    mockCookies.mockResolvedValue({ get: () => undefined, getAll: () => [] })
    expect((await submit(offer.offer)).headers.get("location")).toBe("/tryout")
    expect(mockEntry).not.toHaveBeenCalled()
  })

  it.each([[409, "not_ready"], [410, "expired"]])("preserves the branded link refusal for launch %s", async (status, reason) => {
    mockLaunch.mockRejectedValueOnce(new AiwApiError("refused", {
      status, errorCode: "conflict", errorDetail: "refused",
    }))
    const offer = await readTryoutLaunch()
    const response = await submit(offer.offer)
    expect(response.headers.get("location")).toBe(`/link-unavailable?reason=${reason}`)
    expect(mockEvents).not.toHaveBeenCalled()
  })

  it("presents an expired launch link without starting a session", async () => {
    mockRead.mockRejectedValueOnce(new AiwApiError("expired", {
      status: 410, errorCode: "gone", errorDetail: "assessment link expired",
    }))
    await expect(readTryoutLaunch()).rejects.toMatchObject({
      digest: expect.stringContaining("/link-unavailable?reason=expired"),
    })
    expect(mockEntry).not.toHaveBeenCalled()
  })

  it("redirects an authenticated visitor without submitting the form", async () => {
    mockHeaders.mockResolvedValue(new Headers())
    const names = assessmentSessionCookieNames(SESSION)
    const cookies = new Map([
      ["aiw_open_visitor", VISITOR],
      [names.sessionId, SESSION],
      [names.signature, signSessionBinding(SESSION)],
      [names.token, "fixture-access"],
      [names.expiresAt, new Date(Date.now() + 3600000).toISOString()],
    ])
    mockCookies.mockResolvedValue({
      get: (name: string) => cookies.has(name) ? { value: cookies.get(name) } : undefined,
      getAll: () => [...cookies].map(([name, value]) => ({ name, value })),
    })
    mockRead.mockResolvedValue({ ...view, resume_surface: "launch", resume_key: createHash("sha256").update(SESSION).digest("hex") })
    await expect(readTryoutLaunch()).rejects.toMatchObject({ digest: expect.stringContaining(`/session/${SESSION}/launch`) })
    cookies.set(names.expiresAt, new Date(Date.now() - 1000).toISOString())
    expect((await readTryoutLaunch()).mode).toBe("begin")
    expect(mockEntry).not.toHaveBeenCalled()
  })
})
