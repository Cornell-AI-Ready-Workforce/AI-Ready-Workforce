/**
 * submitCoworkSession — the PRO Intake score-preflight → submit →
 * debrief-redirect chain (WS2 criterion 7). The real action runs with fetch
 * mocked at the HTTP boundary and the SDK client mocked at the module boundary.
 *
 * Deliverable selections are resolved and validated by the backend at submit;
 * the action does not read workspace content or author final_response.
 */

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

import { submitCoworkSession } from "@/actions/session"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError } from "@/lib/aiw/types"

const SESSION_ID = "11111111-1111-4111-8111-111111111111"
const cookieNames = assessmentSessionCookieNames(SESSION_ID)
const BASE = "http://api.test"

const originalBindingSecret = process.env.AIW_SESSION_BINDING_SECRET

function cookieStore(values: Record<string, string>) {
  return {
    get: (name: string) => (values[name] === undefined ? undefined : { name, value: values[name] }),
    set: vi.fn(),
  }
}

function sessionPayload() {
  return {
    id: SESSION_ID,
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: true,
      retention_ttl_days: 30,
      time_limit_minutes: 90,
      assessment_mode: "assessment",
      assessment_type: "pro_intake_kickoff_v1",
      workspace_runtime: "candidate_workspace",
    },
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the proposal summary and kickoff email.",
    workspace_modes: [],
  }
}

interface FetchCall {
  url: string
  method: string
  body: unknown
}

function installFetchRouter(options: {
  submitStatus?: number
  submitErrorBody?: Record<string, unknown>
  submitScoreJobId?: string | null
}) {
  const calls: FetchCall[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined
      calls.push({ url, method, body })
      if (url === `${BASE}/v1/sessions/${SESSION_ID}/submit` && method === "POST") {
        const submitStatus = options.submitStatus ?? 200
        return new Response(
          JSON.stringify(
            submitStatus === 200
              ? {
                  ...sessionPayload(),
                  status: "submitted",
                  ...(options.submitScoreJobId === null
                    ? {}
                    : { score_job_id: options.submitScoreJobId ?? "job-1" }),
                }
              : options.submitErrorBody ?? { detail: "Submit failed." },
          ),
          { status: submitStatus },
        )
      }
      throw new Error(`Unexpected fetch in test: ${method} ${url}`)
    }),
  )
  return calls
}

function installClient() {
  const client = {
    config: {
      baseUrl: BASE,
      candidateUserId: "cand-1",
      organizationId: "org-1",
    },
    preflightCandidateScoring: vi.fn().mockResolvedValue({
      status: "ready",
      detail: "Live scoring worker is ready for this candidate assessment session.",
      missing_event_groups: [],
      expected_event_groups: [],
    }),
  }
  mockCreateAiwClientFromEnv.mockReturnValue(client)
  return client
}

beforeEach(() => {
  process.env.AIW_SESSION_BINDING_SECRET = "a".repeat(64)
  mockCookies.mockReset()
  mockCreateAiwClientFromEnv.mockReset()
  mockCookies.mockResolvedValue(
    cookieStore({
      [cookieNames.sessionId]: SESSION_ID,
      [cookieNames.signature]: signSessionBinding(SESSION_ID),
      [cookieNames.token]: "jwt-1",
      [cookieNames.candidateId]: "cand-1",
      [cookieNames.organizationId]: "org-1",
    }),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
  if (originalBindingSecret === undefined) {
    delete process.env.AIW_SESSION_BINDING_SECRET
  } else {
    process.env.AIW_SESSION_BINDING_SECRET = originalBindingSecret
  }
})

describe("submitCoworkSession — preflight → submit → debrief redirect", () => {
  it("leaves selected-artifact resolution to the backend and redirects with the score job", async () => {
    const calls = installFetchRouter({})
    const client = installClient()

    const result = await submitCoworkSession(SESSION_ID)

    // Preflight ran before submit (worker-readiness gate).
    expect(client.preflightCandidateScoring).toHaveBeenCalledWith("jwt-1", SESSION_ID)

    // The browser sends no artifact content; the backend builds final_response
    // from its persisted selections after revalidating them atomically.
    const submitCall = calls.find((call) => call.url.endsWith("/submit"))
    expect(submitCall).toBeDefined()
    expect(submitCall!.body).toEqual({})
    expect(calls.some((call) => call.url.endsWith("/workspace/artifacts"))).toBe(false)

    expect(result).toEqual({
      ok: true,
      redirectUrl: `/session/${SESSION_ID}/feedback?score_job_id=job-1`,
    })
  })

  it("does not map an unknown 409 to removed deliverable guidance", async () => {
    installFetchRouter({
      submitStatus: 409,
      submitErrorBody: {
        detail: "Submission conflict.",
        error_code: "candidate_workspace_unknown_conflict",
        error_detail: "candidate_workspace_unknown_conflict",
        request_id: "req-1",
      },
    })
    installClient()

    const result = await submitCoworkSession(SESSION_ID)

    expect(result).toEqual({
      ok: false,
      error: "Submission conflict.",
    })
    expect(result.error).not.toContain("Revise every required deliverable")
  })

  // Lineage corruption and a missing instrument are operator-class data
  // problems, not candidate mistakes: the candidate gets the same neutral
  // sentence and never the bare snake_case code.
  it.each([
    "candidate_workspace_artifact_lineage_corrupt",
    "candidate_workspace_instrument_unavailable",
  ])("reports %s as a workspace data problem, not a candidate error", async (errorCode) => {
    installFetchRouter({
      submitStatus: 409,
      submitErrorBody: {
        detail: errorCode,
        error_code: errorCode,
        error_detail: errorCode,
        request_id: "req-3",
      },
    })
    installClient()

    const result = await submitCoworkSession(SESSION_ID)

    expect(result).toEqual({
      ok: false,
      error: "Submission is unavailable due to a workspace data problem. Contact the program team.",
    })
  })

  it("surfaces a scoring-preflight failure instead of submitting anyway", async () => {
    const calls = installFetchRouter({})
    const client = installClient()
    client.preflightCandidateScoring.mockRejectedValue(
      new AiwApiError("Worker not ready", {
        status: 409,
        errorCode: "scoring_worker_not_ready",
        errorDetail:
          "Live scoring is temporarily unavailable because the scoring worker is not ready. "
          + "Ask the AI-Ready Workforce team to restart the scoring worker, then try Submit again.",
      }),
    )

    const result = await submitCoworkSession(SESSION_ID)

    expect(result.ok).toBe(false)
    expect(result.error).toContain("scoring worker is not ready")
    expect(calls.some((call) => call.url.endsWith("/submit"))).toBe(false)
  })
})
