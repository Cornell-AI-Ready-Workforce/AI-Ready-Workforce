import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import type { AuthenticatedAssessmentLaunchResponse } from "@/lib/aiw/types"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: mockCookies }))

function launch(sessionId: string): AuthenticatedAssessmentLaunchResponse {
  return {
    access_token: `token-${sessionId}`,
    token_type: "bearer",
    expires_at: "2026-10-07T13:00:00Z",
    kid: "test",
    session_id: sessionId,
    candidate_id: `candidate-${sessionId}`,
    organization_id: `organization-${sessionId}`,
    organization_slug: `org-${sessionId}`,
    participant_id: `participant-${sessionId}`,
    run_id: "run-1",
    is_preview: false,
    session_start_url: `/session/${sessionId}/start`,
    session_bootstrap: {
      session_id: sessionId,
      candidate_id: `candidate-${sessionId}`,
      organization_id: `organization-${sessionId}`,
      task_family_id: "family-1",
      runtime: "candidate_workspace",
    },
  }
}

beforeEach(() => {
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  vi.useFakeTimers()
  vi.setSystemTime(new Date("2026-10-07T12:00:00Z"))
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllEnvs()
})

it("keeps both sessions and their CSRF cookies at their own token expiry", async () => {
  const jar = new Map<string, { value: string; maxAge: number }>()
  mockCookies.mockImplementation(async () => ({
    getAll: () => [...jar].map(([name, cookie]) => ({ name, value: cookie.value })),
  }))
  const writer = {
    set: (name: string, value: string, options: { maxAge: number }) => {
      jar.set(name, { value, maxAge: options.maxAge })
    },
  }
  await setAssessmentSessionCookies(writer, launch("session-a"))
  const firstSession = new Map(jar)
  const preview = { ...launch("session-b"), is_preview: true, expires_at: "2026-10-07T14:00:00Z" }
  await setAssessmentSessionCookies(writer, preview)

  expect(jar.size).toBe(16)
  for (const [name, cookie] of firstSession) expect(jar.get(name)).toEqual(cookie)
  expect(jar.get(assessmentSessionCookieNames("session-a").csrf)?.maxAge).toBe(3600)
  expect(jar.get(assessmentSessionCookieNames("session-b").csrf)?.maxAge).toBe(7200)
})

it.each([3, 6])("caps a launch with %s existing sessions by expiring the earliest sessions", async (count) => {
  const existing = Array.from({ length: count }, (_, index) => ({
    name: assessmentSessionCookieNames(`session-${index}`).expiresAt,
    value: `2026-10-07T${18 - index}:00:00Z`,
  }))
  mockCookies.mockResolvedValue({ getAll: () => existing })
  const set = vi.fn()
  await setAssessmentSessionCookies({ set }, launch("new-session"))
  const expired = set.mock.calls.filter(([, , options]) => options.maxAge === 0)
  const evictedIds = Array.from({ length: Math.max(0, count - 3) }, (_, index) => `session-${count - index - 1}`)
  expect(expired.map(([name]) => name)).toEqual(evictedIds.flatMap((id) => Object.values(assessmentSessionCookieNames(id))))
  for (const [name, value, options] of expired) {
    expect(value).toBe("")
    expect(options).toEqual({
      maxAge: 0, path: "/", sameSite: "lax", secure: false,
      httpOnly: !evictedIds.some((id) => name === assessmentSessionCookieNames(id).csrf),
    })
  }
  expect(set.mock.calls.filter(([, , options]) => options.maxAge > 0)).toHaveLength(8)
})

it("never evicts the session being written even when it has the earliest expiry", async () => {
  mockCookies.mockResolvedValue({ getAll: () => ["a", "b", "c", "d", "e"].map((id, index) => ({
    name: assessmentSessionCookieNames(id).expiresAt,
    value: `2026-10-07T${13 + index}:00:00Z`,
  })) })
  const set = vi.fn()
  await setAssessmentSessionCookies({ set }, launch("a"))
  expect(set.mock.calls.filter(([, , options]) => options.maxAge === 0).map(([name]) => name))
    .toEqual(Object.values(assessmentSessionCookieNames("b")))
  expect(set.mock.calls.filter(([, , options]) => options.maxAge > 0).map(([name]) => name))
    .toEqual(Object.values(assessmentSessionCookieNames("a")))
})
