import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockClient } = vi.hoisted(() => ({ mockCookies: vi.fn(), mockClient: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: mockCookies, headers: vi.fn() }))
vi.mock("next/cache", () => ({ revalidatePath: vi.fn() }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: mockClient }))

import { loadSessionForCandidate, submitSession, submitCoworkSession } from "@/actions/session"
import {
  loadAssessmentDebrief, loadSelfReflection, submitFeedbackReactionAction, submitSelfReflectionAction, submitSelfAssessmentAction,
} from "@/actions/assessment-runs"
import { candidateSessionCookies, legacyCandidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"

const actions = [
  { name: "session read", run: loadSessionForCandidate, expected: { session: expect.any(Object) }, method: null },
  { name: "standard submit", run: (id: string) => {
    const data = new FormData()
    data.set("session_id", id)
    data.set("final_response", "A completed response for scoring.")
    return submitSession({ success: false }, data)
  }, expected: { success: true }, method: "preflightCandidateScoring" },
  { name: "workspace submit", run: submitCoworkSession, expected: { ok: true }, method: "preflightCandidateScoring" },
  { name: "assessment debrief", run: loadAssessmentDebrief, expected: { state: "ready" }, method: "getAssessmentDebrief" },
  { name: "reflection read", run: loadSelfReflection, expected: { state: "ready" }, method: "getSelfReflection" },
  { name: "feedback reaction", run: (id: string) => submitFeedbackReactionAction(id, "very"), expected: { ok: true }, method: "submitFeedbackReaction" },
  { name: "reflection submit", run: (id: string) => submitSelfReflectionAction(id, {
    did_well: "Source checks", improve_next: "More checks",
  }), expected: { ok: true }, method: "submitSelfReflection" },
  { name: "self-assessment submit", run: (id: string) => submitSelfAssessmentAction(id, {
    rating: 3, comment: null,
  }), expected: { ok: true }, method: "submitSelfAssessment" },
] as const

describe.each(actions)("$name session cookies", ({ run, expected, method }) => {
  const calls: { token: string; id: string }[] = []
  let values: Record<string, string>

  beforeEach(() => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    calls.length = 0
    values = { ...candidateSessionCookies("a"), ...candidateSessionCookies("b") }
    mockCookies.mockResolvedValue({ get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
    const client: Record<string, unknown> = { config: { baseUrl: "https://api.test" } }
    for (const name of actions.map((action) => action.method).filter((name) => name !== null)) {
      client[name] = vi.fn(async (token: string, id: string) => {
        calls.push({ token, id })
        return { session_id: id }
      })
    }
    mockClient.mockReset()
    mockClient.mockReturnValue(client)
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const id = new URL(url).pathname.split("/")[3]
      const headers = new Headers(init.headers)
      calls.push({ token: headers.get("Authorization")!.slice(7), id })
      expect(headers.get("X-AIW-Org-Slug")).toBe(`org-${id}`)
      return Response.json(url.endsWith("/submit") ? { score_job_id: `score-${id}` } : {
        id, organization_id: `organization-${id}`, task_prompt: "Review the sources.",
        policy: { assessment_mode: "assessment" },
      })
    }))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it("uses each requested session's bearer when both sessions coexist", async () => {
    for (const id of ["a", "b"]) {
      calls.length = 0
      const result = await run(id)
      expect(result).toMatchObject(expected)
      expect(calls.length).toBeGreaterThan(0)
      expect(calls.every((call) => call.id === id && call.token === `token-${id}`)).toBe(true)
      if (method === "getAssessmentDebrief") {
        expect(result).toMatchObject({ organizationId: `organization-${id}` })
      }
    }
  })

  it.each(["other session only", "legacy only", "wrong signature", "wrong bound id"])("rejects %s before accessing the backend", async (kind) => {
    const names = assessmentSessionCookieNames("a")
    if (kind === "other session only") values = candidateSessionCookies("b")
    if (kind === "legacy only") values = legacyCandidateSessionCookies("a")
    if (kind === "wrong signature") values[names.signature] = signSessionBinding("b")
    if (kind === "wrong bound id") {
      values[names.sessionId] = "b"
      values[names.signature] = signSessionBinding("b")
    }

    expect(await run("a")).toMatchObject({ error: expect.any(String) })
    expect(mockClient).not.toHaveBeenCalled()
    expect(calls).toEqual([])
  })
})
