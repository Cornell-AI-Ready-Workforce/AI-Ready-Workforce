import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const {
  mockRequireStaffApiContext,
  mockRevalidatePath,
  mockCookies,
  mockHeaders,
  mockCreateAiwClientFromEnv,
} = vi.hoisted(() => ({
  mockRequireStaffApiContext: vi.fn(),
  mockRevalidatePath: vi.fn(),
  mockCookies: vi.fn(),
  mockHeaders: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("@/lib/aiw/staff-api", () => ({
  requireStaffApiContext: mockRequireStaffApiContext,
}))

vi.mock("next/cache", () => ({
  revalidatePath: mockRevalidatePath,
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
  headers: mockHeaders,
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import {
  loadAssessmentDebrief,
  loadSelfReflection,
  submitSelfAssessmentAction,
  submitSelfReflectionAction,
} from "@/actions/assessment-runs"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError } from "@/lib/aiw/types"

const cookieNames = assessmentSessionCookieNames("attempt-2-session")

describe("assessment debrief and reflection binding", () => {
  const requestedSessionId = "11111111-1111-4111-8111-111111111111"
  const boundSessionId = "22222222-2222-4222-8222-222222222222"

  beforeEach(() => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    mockCookies.mockReset()
    mockCreateAiwClientFromEnv.mockReset()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  function bindCookies(signature: string) {
    const names = assessmentSessionCookieNames(requestedSessionId)
    const values: Record<string, string> = {
      [names.sessionId]: boundSessionId,
      [names.signature]: signature,
    }
    mockCookies.mockResolvedValue({
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: vi.fn(),
    })
  }

  it("rejects an invalid signature in the debrief loader", async () => {
    bindCookies("invalid-signature")

    await expect(loadAssessmentDebrief(requestedSessionId)).resolves.toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error:
        "This assessment debrief is only available from the original participant link on this device.",
    })
    expect(mockCreateAiwClientFromEnv).not.toHaveBeenCalled()
  })

  it("rejects an invalid signature in the reflection loader", async () => {
    bindCookies("invalid-signature")

    await expect(loadSelfReflection(requestedSessionId)).resolves.toEqual({
      state: "error",
      status: null,
      error:
        "This assessment debrief is only available from the original participant link on this device.",
    })
    expect(mockCreateAiwClientFromEnv).not.toHaveBeenCalled()
  })
})

describe("assessment debrief loading", () => {
  const NOT_READY_ERROR = "Your feedback isn't ready for this session yet."

  beforeEach(() => {
    vi.stubEnv("NODE_ENV", "production")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    mockHeaders.mockReset()
    mockHeaders.mockResolvedValue({ get: () => null })
    mockCookies.mockReset()
    mockCreateAiwClientFromEnv.mockReset()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  function boundCandidateCookies() {
    const values: Record<string, string> = {
      [cookieNames.sessionId]: "attempt-2-session",
      [cookieNames.signature]: signSessionBinding("attempt-2-session"),
      [cookieNames.candidateId]: "candidate-1",
      [cookieNames.organizationId]: "tenant-a-id",
      [cookieNames.token]: "candidate-jwt",
    }
    mockCookies.mockResolvedValue({
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: vi.fn(),
    })
  }

  const debriefPending = () =>
    new AiwApiError("debrief_pending", {
      status: 409,
      errorCode: "conflict",
      errorDetail: "debrief_pending",
      requestId: "request-1",
    })

  const scoringJobNotFound = () =>
    new AiwApiError("No scoring job for this session", {
      status: 404,
      errorCode: "not_found",
      errorDetail: "No scoring job for this session",
      requestId: "request-1",
    })

  it("keeps a scoring-job 403 as an error", async () => {
    boundCandidateCookies()
    const forbidden = new AiwApiError("forbidden", {
      status: 403, errorCode: "forbidden", errorDetail: "forbidden", requestId: "request-1",
    })
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(debriefPending()),
      getSessionScoringJob: vi.fn().mockRejectedValue(forbidden),
    })

    const result = await loadAssessmentDebrief("attempt-2-session")
    expect(result.state).toBe("error")
    expect(result).not.toHaveProperty("retryable")
  })

  it("maps the self-assessment gate without reading scoring progress", async () => {
    boundCandidateCookies()
    const status = { session_id: "attempt-2-session", attempt_index: 2, required: true, recorded: null }
    const getSelfAssessment = vi.fn().mockResolvedValue(status)
    const getSessionScoringJob = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(new AiwApiError("self_assessment_required", {
        status: 409, errorCode: "conflict", errorDetail: "self_assessment_required", requestId: "request-1",
      })), getSelfAssessment, getSessionScoringJob,
    })
    expect(await loadAssessmentDebrief("attempt-2-session")).toEqual({
      state: "self_assessment", debrief: null, selfAssessment: status, scoringStage: null,
      participantId: null, organizationId: null, error: null,
    })
    expect(getSelfAssessment).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session")
    expect(getSessionScoringJob).not.toHaveBeenCalled()
  })

  it.each([false, true])("returns an explicit self-assessment read result during the pending wait (failure: %s)", async (fails) => {
    boundCandidateCookies()
    const status = { session_id: "attempt-2-session", attempt_index: 2, required: false,
      recorded: { rating: 3, comment: null, recorded_at: "2026-10-16T10:00:00Z" } }
    const getSelfAssessment = fails ? vi.fn().mockRejectedValue(new Error("read_failed")) : vi.fn().mockResolvedValue(status)
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(debriefPending()),
      getSessionScoringJob: vi.fn().mockResolvedValue({ status: "running", stage: "summarizing" }),
      getSelfAssessment,
    })
    const result = await loadAssessmentDebrief("attempt-2-session")
    expect(result).toMatchObject({
      state: "pending", scoringStage: "summarizing",
    })
    expect(result.selfAssessment).toEqual(fails ? { state: "error" } : status)
    expect(getSelfAssessment).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session")
  })

  it("returns a ready debrief with no job or self-assessment read", async () => {
    boundCandidateCookies()
    const debrief = { session_id: "attempt-2-session", card_check: { status: "ok" } }
    const getJobStatus = vi.fn()
    const getSessionScoringJob = vi.fn()
    const getSelfAssessment = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockResolvedValue(debrief), getJobStatus, getSessionScoringJob, getSelfAssessment,
    })

    expect(await loadAssessmentDebrief("attempt-2-session", "score-job")).toEqual({
      state: "ready", debrief, selfAssessment: null, participantId: "candidate-1", organizationId: "tenant-a-id",
      error: null, scoringStage: null,
    })
    expect(getSelfAssessment).not.toHaveBeenCalled()
    expect(getJobStatus).not.toHaveBeenCalled()
    expect(getSessionScoringJob).not.toHaveBeenCalled()
  })

  // L541-2: a stored legacy or moves_v1 score is final, never a wait.
  const retired = (protocol: string) =>
    new AiwApiError(`scoring_protocol_retired:${protocol}`, {
      status: 409, errorCode: "scoring_protocol_retired", errorDetail: `scoring_protocol_retired:${protocol}`, requestId: "request-1",
    })
  const RETIRED = {
    state: "retired", debrief: null, selfAssessment: null, participantId: null, organizationId: null,
    error: "Feedback for this session is no longer available.",
  }

  it.each(["moves_v1", "legacy"])("returns the retired state for a %s debrief with no job read", async (protocol) => {
    boundCandidateCookies()
    const getSessionScoringJob = vi.fn()
    const getSelfAssessment = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(retired(protocol)), getSessionScoringJob, getSelfAssessment,
    })

    expect(await loadAssessmentDebrief("attempt-2-session", "score-job")).toEqual(RETIRED)
    expect(getSessionScoringJob).not.toHaveBeenCalled()
    expect(getSelfAssessment).not.toHaveBeenCalled()
  })

  it("returns the retired state when the self-assessment read is retired", async () => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(new AiwApiError("self_assessment_required", {
        status: 409, errorCode: "conflict", errorDetail: "self_assessment_required", requestId: "request-1",
      })),
      getSelfAssessment: vi.fn().mockRejectedValue(retired("moves_v1")),
    })

    expect(await loadAssessmentDebrief("attempt-2-session")).toEqual(RETIRED)
  })

  it("returns the retired state for a retired reflection read", async () => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({ getSelfReflection: vi.fn().mockRejectedValue(retired("moves_v1")) })

    expect(await loadSelfReflection("attempt-2-session")).toEqual({
      state: "retired", status: null, error: "Feedback for this session is no longer available.",
    })
  })

  it.each([
    ["self-reflection", () => submitSelfReflectionAction("attempt-2-session", { did_well: "a", improve_next: "b" })],
    ["self-assessment", () => submitSelfAssessmentAction("attempt-2-session", { rating: 3 })],
  ])("maps a retired %s save to the fixed message", async (_name, submit) => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({
      submitSelfReflection: vi.fn().mockRejectedValue(retired("legacy")),
      submitSelfAssessment: vi.fn().mockRejectedValue(retired("legacy")),
    })

    expect(await submit()).toEqual({ ok: false, status: null, error: "Feedback for this session is no longer available." })
  })

  it("returns pending when the scoring-job 404 lands while the session has expired", async () => {
    boundCandidateCookies()
    const getSession = vi.fn().mockResolvedValue({ status: "active", timebox_state: "expired", scenario_slug: "acme-hr" })
    const selfAssessment = { session_id: "attempt-2-session", attempt_index: 2, required: true, recorded: null }
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(debriefPending()),
      getSessionScoringJob: vi.fn().mockRejectedValue(scoringJobNotFound()),
      getSelfAssessment: vi.fn().mockResolvedValue(selfAssessment),
      getSession,
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "pending",
      debrief: null,
      selfAssessment,
      participantId: null,
      organizationId: null,
      error: null,
      scoringStage: null,
      scenarioSlug: "acme-hr",
    })
    expect(getSession).toHaveBeenCalledExactlyOnceWith("candidate-jwt", "attempt-2-session")
  })

  it("keeps today's error when a still-running session 404s on the scoring job", async () => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(debriefPending()),
      getSessionScoringJob: vi.fn().mockRejectedValue(scoringJobNotFound()),
      getSession: vi.fn().mockResolvedValue({ status: "active", timebox_state: "running" }),
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error: NOT_READY_ERROR,
    })
  })

  // Issue #395: the view keeps polling after a 5xx; a 4xx stays final.
  it.each([
    { status: 500, retryable: true },
    { status: 403, retryable: false },
  ])("marks only a 5xx debrief read retryable ($status)", async ({ status, retryable }) => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(new AiwApiError("request failed", {
        status, errorCode: "server_error", errorDetail: "Request failed", requestId: "request-1",
      })),
    })

    expect(await loadAssessmentDebrief("attempt-2-session")).toEqual({
      state: "error", debrief: null, selfAssessment: null, participantId: null, organizationId: null,
      error: retryable ? NOT_READY_ERROR : "server_error: Request failed",
      ...(retryable ? { retryable: true } : {}),
    })
  })

  it("keeps today's error when the session read itself fails after a scoring-job 404", async () => {
    boundCandidateCookies()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(debriefPending()),
      getSessionScoringJob: vi.fn().mockRejectedValue(scoringJobNotFound()),
      getSession: vi.fn().mockRejectedValue(new Error("session read failed")),
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error: NOT_READY_ERROR,
    })
  })
})
