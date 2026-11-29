import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockCreateAiwClientFromEnv, mockHeaders } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
  mockHeaders: vi.fn(),
}))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
  headers: mockHeaders,
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import {
  launchNextAssessmentAttemptAction,
  loadAssessmentDebrief,
  loadSelfReflection,
  submitFeedbackReactionAction,
  submitSelfReflectionAction,
  submitSelfAssessmentAction,
} from "@/actions/assessment-runs"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError } from "@/lib/aiw/types"

const cookieNames = assessmentSessionCookieNames("attempt-2-session")

describe("next assessment attempt authentication", () => {
  const setCookie = vi.fn()
  const issueToken = vi.fn()
  const launchAssessment = vi.fn()

  beforeEach(() => {
    vi.stubEnv("NODE_ENV", "production")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    setCookie.mockReset()
    issueToken.mockReset()
    issueToken.mockRejectedValue(new Error("bootstrap token minting must not be reached"))
    launchAssessment.mockReset()
    launchAssessment.mockResolvedValue({
      access_token: "attempt-2-candidate-jwt",
      token_type: "bearer",
      expires_at: "2099-07-29T12:00:00Z",
      kid: "prod-v1",
      organization_slug: "tenant-a",
      session_id: "attempt-2-session",
      candidate_id: "candidate-1",
      organization_id: "tenant-a-id",
      participant_id: "participant-1",
      run_id: "run-1",
      is_preview: false,
      session_start_url:
        "/session/attempt-2-session/start",
      session_bootstrap: {
        session_id: "attempt-2-session",
        candidate_id: "candidate-1",
        organization_id: "tenant-a-id",
        task_family_id: "family-1",
        runtime: "candidate_workspace",
      },
    })
    mockCookies.mockReset()
    mockCookies.mockResolvedValue({ getAll: () => [], get: vi.fn(), set: setCookie })
    mockHeaders.mockReset()
    mockHeaders.mockResolvedValue({
      get: (name: string) =>
        name === "x-forwarded-for"
          ? "203.0.113.8, 198.51.100.51"
          : null,
    })
    mockCreateAiwClientFromEnv.mockReset()
    mockCreateAiwClientFromEnv.mockReturnValue({
      launchAssessment,
      issueToken,
    })
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it("stores the candidate JWT returned by the consumed attempt token without bootstrap auth", async () => {
    const result = await launchNextAssessmentAttemptAction(
      "/assessment/start?token=attempt-2-token",
    )

    expect(result).toEqual({
      ok: true,
      error: null,
      sessionStartUrl:
        "/session/attempt-2-session/start",
      resumeUrl:
        "/session/attempt-2-session/start",
    })
    expect(launchAssessment).toHaveBeenCalledWith(
      "attempt-2-token",
      "198.51.100.51",
    )
    expect(issueToken).not.toHaveBeenCalled()
    expect(setCookie).toHaveBeenCalledWith(
      cookieNames.token,
      "attempt-2-candidate-jwt",
      expect.objectContaining({
        httpOnly: true,
        secure: true,
        sameSite: "lax",
        path: "/",
      }),
    )
    expect(setCookie).toHaveBeenCalledWith(
      cookieNames.sessionId,
      "attempt-2-session",
      expect.any(Object),
    )
    expect(setCookie).toHaveBeenCalledWith(
      cookieNames.candidateId,
      "candidate-1",
      expect.any(Object),
    )
    expect(setCookie).toHaveBeenCalledWith(
      cookieNames.organizationId,
      "tenant-a-id",
      expect.any(Object),
    )
  })

  it("fails explicitly when an assessment JWT is missing instead of minting through bootstrap auth", async () => {
    const values: Record<string, string> = {
      [cookieNames.sessionId]: "attempt-2-session",
      [cookieNames.signature]: signSessionBinding("attempt-2-session"),
      [cookieNames.candidateId]: "candidate-1",
      [cookieNames.organizationId]: "tenant-a-id",
    }
    mockCookies.mockResolvedValue({
      getAll: () => [],
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: setCookie,
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: "candidate-1",
      organizationId: "tenant-a-id",
      error:
        "This assessment debrief is only available from the original participant link on this device.",
    })
    expect(issueToken).not.toHaveBeenCalled()
  })

  it("surfaces a matching permanently failed score job with candidate-safe guidance", async () => {
    const values: Record<string, string> = {
      [cookieNames.sessionId]: "attempt-2-session",
      [cookieNames.signature]: signSessionBinding("attempt-2-session"),
      [cookieNames.candidateId]: "candidate-1",
      [cookieNames.organizationId]: "tenant-a-id",
      [cookieNames.token]: "candidate-jwt",
    }
    mockCookies.mockResolvedValue({
      getAll: () => [],
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: setCookie,
    })
    const getSessionScoringJob = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(
        new AiwApiError("debrief_pending", {
          status: 409,
          errorCode: "debrief_pending",
          errorDetail: "debrief_pending",
          requestId: "request-1",
        }),
      ),
      getJobStatus: vi.fn().mockResolvedValue({
        target_type: "session",
        target_id: "attempt-2-session",
        status: "failed_permanent",
        error_detail: "provider_ssl_certificate_failure",
        last_error_detail: null,
      }),
      getSessionScoringJob,
    })

    const result = await loadAssessmentDebrief(
      "attempt-2-session",
      "score-job-1",
    )

    expect(result).toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error:
        "Your feedback couldn't be generated. Your facilitator can retry it — there's nothing you need to do.",
    })
    expect(getSessionScoringJob).not.toHaveBeenCalled()
  })

  it("returns a candidate-safe error when scoring status cannot be checked", async () => {
    const values: Record<string, string> = {
      [cookieNames.sessionId]: "attempt-2-session",
      [cookieNames.signature]: signSessionBinding("attempt-2-session"),
      [cookieNames.candidateId]: "candidate-1",
      [cookieNames.organizationId]: "tenant-a-id",
      [cookieNames.token]: "candidate-jwt",
    }
    mockCookies.mockResolvedValue({
      getAll: () => [],
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: setCookie,
    })
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(
        new AiwApiError("debrief_pending", {
          status: 409,
          errorCode: "debrief_pending",
          errorDetail: "debrief_pending",
          requestId: "request-1",
        }),
      ),
      getSessionScoringJob: vi.fn().mockRejectedValue(
        new Error("private provider status detail"),
      ),
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error: "Your feedback isn't ready for this session yet.",
    })
    expect(result.error).not.toContain("provider")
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
      getAll: () => [],
      get: (name: string) =>
        values[name] === undefined ? undefined : { name, value: values[name] },
      set: setCookie,
    })
  }

  it("folds a 409 already-recorded reaction into a successful action result", async () => {
    boundCandidateCookies()
    const submitFeedbackReaction = vi.fn().mockRejectedValue(
      new AiwApiError("feedback_reaction_already_recorded", {
        status: 409,
        errorCode: "conflict",
        errorDetail: "feedback_reaction_already_recorded",
        requestId: "request-1",
      }),
    )
    mockCreateAiwClientFromEnv.mockReturnValue({ submitFeedbackReaction })

    const result = await submitFeedbackReactionAction("attempt-2-session", "very")

    expect(result).toEqual({ ok: true, error: null })
    expect(submitFeedbackReaction).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session", {
      usefulness: "very",
    })
  })

  it("routes a withheld control-arm debrief to the self-reflection step, not a scoring wait", async () => {
    boundCandidateCookies()
    const getSessionScoringJob = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(
        new AiwApiError("feedback_withheld", {
          status: 409,
          errorCode: "conflict",
          errorDetail: "feedback_withheld",
          requestId: "request-1",
        }),
      ),
      getSessionScoringJob,
    })

    const result = await loadAssessmentDebrief("attempt-2-session")

    expect(result).toEqual({
      state: "withheld",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error: null,
      reflectionPath: "/session/attempt-2-session/reflection",
    })
    expect(getSessionScoringJob).not.toHaveBeenCalled()
  })

  it("names the two self-reflection 409s the route redirects on", async () => {
    boundCandidateCookies()
    const notApplicable = new AiwApiError("self_reflection_not_applicable", {
      status: 409,
      errorCode: "conflict",
      errorDetail: "self_reflection_not_applicable",
      requestId: "request-1",
    })
    mockCreateAiwClientFromEnv.mockReturnValue({
      getSelfReflection: vi.fn().mockRejectedValue(notApplicable),
    })
    expect(await loadSelfReflection("attempt-2-session")).toEqual({
      state: "not_applicable",
      status: null,
      error: null,
    })

    mockCreateAiwClientFromEnv.mockReturnValue({
      getSelfReflection: vi.fn().mockRejectedValue(
        new AiwApiError("session_not_submitted", {
          status: 409,
          errorCode: "conflict",
          errorDetail: "session_not_submitted",
          requestId: "request-1",
        }),
      ),
    })
    expect(await loadSelfReflection("attempt-2-session")).toEqual({
      state: "not_submitted",
      status: null,
      error: null,
    })
  })

  const REFLECTION_ANSWERS = { did_well: "Kept judgement.", improve_next: "Scope earlier." }

  function reflectionStatus(reflection: typeof REFLECTION_ANSWERS) {
    return {
      session_id: "attempt-2-session",
      attempt_index: 1,
      feedback_condition: "self_reflection",
      recorded: true,
      recorded_at: "2026-09-02T10:00:00Z",
      reflection,
      feedback_reaction_recorded: false,
      dimensions: [],
      next_attempt_start_url: "/assessment/start?token=minted-token",
      next_attempt_label: "Start Task 2",
    }
  }

  it("returns the server's canonical record when the reflection is accepted", async () => {
    boundCandidateCookies()
    // Distinct from what was submitted, so an action that echoed its own
    // request instead of the response would fail here.
    const stored = { ...REFLECTION_ANSWERS, did_well: `${REFLECTION_ANSWERS.did_well} (stored)` }
    const status = reflectionStatus(stored)
    const submitSelfReflection = vi.fn().mockResolvedValue(status)
    mockCreateAiwClientFromEnv.mockReturnValue({ submitSelfReflection })

    const result = await submitSelfReflectionAction("attempt-2-session", REFLECTION_ANSWERS)

    expect(result).toEqual({ ok: true, status, error: null })
    expect(result.status?.reflection).not.toEqual(REFLECTION_ANSWERS)
    expect(submitSelfReflection).toHaveBeenCalledWith(
      "candidate-jwt",
      "attempt-2-session",
      REFLECTION_ANSWERS,
    )
  })

  it("returns an error when self-assessment is required before reflection", async () => {
    boundCandidateCookies()
    const getSelfReflection = vi.fn()
    mockCreateAiwClientFromEnv.mockReturnValue({
      submitSelfReflection: vi.fn().mockRejectedValue(new AiwApiError("self_assessment_required", {
        status: 409, errorCode: "conflict", errorDetail: "self_assessment_required", requestId: "request-1",
      })),
      getSelfReflection,
    })
    const result = await submitSelfReflectionAction("attempt-2-session", REFLECTION_ANSWERS)
    expect(result.ok).toBe(false)
    expect(result.status).toBeNull()
    expect(result.error).toBeTruthy()
    expect(getSelfReflection).not.toHaveBeenCalled()
  })

  it("re-reads the canonical record on a 409 already-recorded self-reflection", async () => {
    // The 409 is success — the reflection exists — but this submission is NOT
    // evidence of what was recorded (stale tab, lost response), so the action
    // returns the GET's record rather than echoing the draft it just sent.
    boundCandidateCookies()
    const recorded = {
      ...REFLECTION_ANSWERS,
      did_well: `${REFLECTION_ANSWERS.did_well} (first submission)`,
    }
    const submitSelfReflection = vi.fn().mockRejectedValue(
      new AiwApiError("self_reflection_already_recorded", {
        status: 409,
        errorCode: "conflict",
        errorDetail: "self_reflection_already_recorded",
        requestId: "request-1",
      }),
    )
    const getSelfReflection = vi.fn().mockResolvedValue(reflectionStatus(recorded))
    mockCreateAiwClientFromEnv.mockReturnValue({ submitSelfReflection, getSelfReflection })

    const result = await submitSelfReflectionAction("attempt-2-session", REFLECTION_ANSWERS)

    expect(result).toEqual({ ok: true, status: reflectionStatus(recorded), error: null })
    expect(result.status?.reflection).not.toEqual(REFLECTION_ANSWERS)
    expect(submitSelfReflection).toHaveBeenCalledWith(
      "candidate-jwt",
      "attempt-2-session",
      REFLECTION_ANSWERS,
    )
    expect(getSelfReflection).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session")
  })

  it("fails the self-reflection action when the canonical record cannot be re-read", async () => {
    boundCandidateCookies()
    const submitSelfReflection = vi.fn().mockRejectedValue(
      new AiwApiError("self_reflection_already_recorded", {
        status: 409,
        errorCode: "conflict",
        errorDetail: "self_reflection_already_recorded",
        requestId: "request-1",
      }),
    )
    mockCreateAiwClientFromEnv.mockReturnValue({
      submitSelfReflection,
      getSelfReflection: vi.fn().mockRejectedValue(new Error("record read failed")),
    })

    const result = await submitSelfReflectionAction("attempt-2-session", REFLECTION_ANSWERS)

    expect(result.ok).toBe(false)
    expect(result.status).toBeNull()
    expect(result.error).toBeTruthy()
  })

  const SELF_ASSESSMENT = { rating: 4, comment: "synthetic-comment" }

  function selfAssessmentStatus(recorded: typeof SELF_ASSESSMENT) {
    return { session_id: "attempt-2-session", attempt_index: 2, required: false,
      recorded: { ...recorded, recorded_at: "2026-10-16T10:00:00Z" } }
  }

  it("returns the server's canonical record when the self-assessment is accepted", async () => {
    boundCandidateCookies()
    // Distinct from what was submitted, so an action that echoed its own
    // request instead of the response would fail here.
    const stored = { ...SELF_ASSESSMENT, rating: 2 }
    const status = selfAssessmentStatus(stored)
    const submitSelfAssessment = vi.fn().mockResolvedValue(status)
    mockCreateAiwClientFromEnv.mockReturnValue({ submitSelfAssessment })

    const result = await submitSelfAssessmentAction("attempt-2-session", SELF_ASSESSMENT)

    expect(result).toEqual({ ok: true, status, error: null })
    expect(result.status?.recorded).not.toEqual(SELF_ASSESSMENT)
    expect(submitSelfAssessment).toHaveBeenCalledWith(
      "candidate-jwt",
      "attempt-2-session",
      SELF_ASSESSMENT,
    )
  })

  it("re-reads the canonical record on a 409 already-recorded self-assessment", async () => {
    // The 409 is success — the reflection exists — but this submission is NOT
    // evidence of what was recorded (stale tab, lost response), so the action
    // returns the GET's record rather than echoing the draft it just sent.
    boundCandidateCookies()
    const recorded = {
      ...SELF_ASSESSMENT,
      rating: 1,
    }
    const submitSelfAssessment = vi.fn().mockRejectedValue(
      new AiwApiError("self_assessment_already_recorded", {
        status: 409,
        errorCode: "conflict",
        errorDetail: "self_assessment_already_recorded",
        requestId: "request-1",
      }),
    )
    const getSelfAssessment = vi.fn().mockResolvedValue(selfAssessmentStatus(recorded))
    mockCreateAiwClientFromEnv.mockReturnValue({ submitSelfAssessment, getSelfAssessment })

    const result = await submitSelfAssessmentAction("attempt-2-session", SELF_ASSESSMENT)

    expect(result).toEqual({ ok: true, status: selfAssessmentStatus(recorded), error: null })
    expect(result.status?.recorded).not.toEqual(SELF_ASSESSMENT)
    expect(submitSelfAssessment).toHaveBeenCalledWith(
      "candidate-jwt",
      "attempt-2-session",
      SELF_ASSESSMENT,
    )
    expect(getSelfAssessment).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session")
  })

  it("fails the self-assessment action when the canonical record cannot be re-read", async () => {
    boundCandidateCookies()
    const submitSelfAssessment = vi.fn().mockRejectedValue(
      new AiwApiError("self_assessment_already_recorded", {
        status: 409,
        errorCode: "conflict",
        errorDetail: "self_assessment_already_recorded",
        requestId: "request-1",
      }),
    )
    mockCreateAiwClientFromEnv.mockReturnValue({
      submitSelfAssessment,
      getSelfAssessment: vi.fn().mockRejectedValue(new Error("record read failed")),
    })

    const result = await submitSelfAssessmentAction("attempt-2-session", SELF_ASSESSMENT)

    expect(result.ok).toBe(false)
    expect(result.status).toBeNull()
    expect(result.error).toBeTruthy()
  })

  it("sends only the usefulness value for the reaction", async () => {
    boundCandidateCookies()
    const submitFeedbackReaction = vi.fn().mockResolvedValue({ recorded: true })
    mockCreateAiwClientFromEnv.mockReturnValue({ submitFeedbackReaction })

    const result = await submitFeedbackReactionAction("attempt-2-session", "not_at_all")

    expect(result).toEqual({ ok: true, error: null })
    expect(submitFeedbackReaction).toHaveBeenCalledWith("candidate-jwt", "attempt-2-session", {
      usefulness: "not_at_all",
    })
  })
})
