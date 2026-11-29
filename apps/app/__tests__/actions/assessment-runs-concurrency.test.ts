import { afterEach, expect, it, vi } from "vitest"

const { cookieStore, client } = vi.hoisted(() => ({ cookieStore: vi.fn(), client: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: cookieStore, headers: async () => new Headers() }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: client }))

import { loadAssessmentDebrief } from "@/actions/assessment-runs"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError } from "@/lib/aiw/types"

afterEach(() => vi.unstubAllEnvs())

it.each(["running", "completed", "expired", "failed_permanent"])("overlaps self-assessment with scoring and preserves the %s result", async (status) => {
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  const names = assessmentSessionCookieNames("session-1")
  const values: Record<string, string> = {
    [names.token]: "jwt", [names.sessionId]: "session-1", [names.signature]: signSessionBinding("session-1"),
    [names.candidateId]: "candidate-1", [names.organizationId]: "org-1",
  }
  cookieStore.mockResolvedValue({ get: (key: string) => values[key] ? { value: values[key] } : undefined })
  const job = Promise.withResolvers<unknown>()
  const started = Promise.withResolvers<void>()
  const selfAssessment = Promise.withResolvers<unknown>()
  const getSelfAssessment = vi.fn(() => selfAssessment.promise)
  const getSessionScoringJob = vi.fn(() => { started.resolve(); return job.promise })
  const getSession = vi.fn().mockResolvedValue({ status: "active", timebox_state: "expired" })
  const getAssessmentDebrief = vi.fn().mockRejectedValue(new AiwApiError("pending", { status: 409, errorCode: "conflict", errorDetail: "debrief_pending" }))
  client.mockReturnValue({ getAssessmentDebrief, getSessionScoringJob, getSelfAssessment, getSession })
  const pending = loadAssessmentDebrief("session-1")
  await started.promise
  try {
    expect(getSelfAssessment).toHaveBeenCalledExactlyOnceWith("jwt", "session-1")
  } finally {
    if (status === "expired") job.reject(new AiwApiError("missing", { status: 404, errorCode: "not_found", errorDetail: "missing" }))
    else job.resolve({ status, stage: "summarizing" })
    selfAssessment.resolve({ required: false, recorded: null })
  }
  const result = await pending
  expect(result.state).toBe(status === "failed_permanent" ? "error" : "pending")
  expect(result.selfAssessment).toEqual(status === "failed_permanent" ? null : { required: false, recorded: null })
  expect(getAssessmentDebrief).toHaveBeenCalledOnce()
  expect(getSessionScoringJob).toHaveBeenCalledOnce()
  expect(getSelfAssessment).toHaveBeenCalledOnce()
  expect(getSession).toHaveBeenCalledTimes(status === "expired" ? 1 : 0)
})
