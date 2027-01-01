// C-B1, C-B2: one retry classification for the two score-wait loaders. A 5xx
// or a transport failure (fetch rejects with a TypeError) is transient, so the
// page keeps polling. Authentication, session binding, retirement and
// navigation stay final.
import { createHmac } from "node:crypto"
import { redirect } from "next/navigation"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { cookieStore, client } = vi.hoisted(() => ({ cookieStore: vi.fn(), client: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: cookieStore, headers: async () => new Headers() }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: client }))

import { loadAssessmentDebrief, loadSelfReflection } from "@/actions/assessment-runs"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwTransportError } from "@/lib/aiw/transport-error"
import { AiwApiError } from "@/lib/aiw/types"

const SESSION = "session-1"
const NOT_READY = "Your feedback isn't ready for this session yet."
const RETRYABLE_DEBRIEF = {
  state: "error", debrief: null, selfAssessment: null, participantId: null, organizationId: null,
  error: NOT_READY, retryable: true,
}

const apiError = (status: number, errorDetail = "detail") =>
  new AiwApiError(errorDetail, { status, errorCode: errorDetail.split(":")[0], errorDetail })
const SECRET = "a".repeat(64)
// A valid binding for a different session than the route's.
const OTHER_BINDING = { sessionId: "session-2", signature: createHmac("sha256", SECRET).update("session-2").digest("hex") }
const transport = () => new AiwTransportError(new TypeError("fetch failed"))
const TRANSIENT: [string, () => Error][] = [["a 503", () => apiError(503)], ["a transport failure", transport]]

function bindCookies(overrides: Record<string, string | undefined> = {}) {
  const names = assessmentSessionCookieNames(SESSION)
  const values: Record<string, string | undefined> = {
    [names.token]: "jwt", [names.sessionId]: SESSION, [names.signature]: signSessionBinding(SESSION),
    [names.candidateId]: "candidate-1", [names.organizationId]: "org-1",
    ...Object.fromEntries(Object.entries(overrides).map(([key, value]) => [names[key as keyof typeof names], value])),
  }
  cookieStore.mockResolvedValue({ get: (key: string) => (values[key] ? { value: values[key] } : undefined) })
}

function navigationError(): unknown {
  try {
    redirect("/session/session-1")
  } catch (error) {
    return error
  }
}

beforeEach(() => {
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", SECRET)
  cookieStore.mockReset()
  client.mockReset()
})

afterEach(() => vi.unstubAllEnvs())

describe("debrief loader", () => {
  it.each(TRANSIENT)("marks %s on the debrief read retryable", async (_name, failure) => {
    bindCookies()
    client.mockReturnValue({ getAssessmentDebrief: vi.fn().mockRejectedValue(failure()) })
    expect(await loadAssessmentDebrief(SESSION)).toEqual(RETRYABLE_DEBRIEF)
  })

  it.each(TRANSIENT)("marks %s on the scoring-job read retryable", async (_name, failure) => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "debrief_pending")),
      getSessionScoringJob: vi.fn().mockRejectedValue(failure()),
      getSelfAssessment: vi.fn().mockResolvedValue({ required: true, recorded: null }),
    })
    expect(await loadAssessmentDebrief(SESSION)).toEqual(RETRYABLE_DEBRIEF)
  })

  it.each(TRANSIENT)("keeps the slug unknown and retries after %s on the session read after a scoring-job 404", async (_name, failure) => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "debrief_pending")),
      getSessionScoringJob: vi.fn().mockRejectedValue(apiError(404)),
      getSelfAssessment: vi.fn().mockResolvedValue({ required: true, recorded: null }),
      getSession: vi.fn().mockRejectedValue(failure()),
    })
    expect(await loadAssessmentDebrief(SESSION)).toEqual(RETRYABLE_DEBRIEF)
  })

  it.each(TRANSIENT)("marks %s on the self-assessment gate read retryable", async (_name, failure) => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "self_assessment_required")),
      getSelfAssessment: vi.fn().mockRejectedValue(failure()),
    })
    expect(await loadAssessmentDebrief(SESSION)).toEqual(RETRYABLE_DEBRIEF)
  })

  it.each([false, true])("reads the study exit separately from the report (saved=%s)", async (saved) => {
    bindCookies()
    const status = {
      session_id: SESSION, attempt_index: 2, study_exit: true, required: !saved,
      recorded: saved ? { rating: 3 } : null,
      score_state: saved ? "pending" : undefined,
      completion_redirect_url: saved ? "https://survey.example.test/return" : undefined,
    }
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "study_exit")),
      getSelfAssessment: vi.fn().mockResolvedValue(status),
    })
    expect(await loadAssessmentDebrief(SESSION)).toMatchObject({
      state: "self_assessment", debrief: null, selfAssessment: status, studyExitUrl: status.completion_redirect_url,
    })
  })

  it("keeps a failed study return read out of the report wait", async () => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "study_exit")),
      getSelfAssessment: vi.fn().mockRejectedValue(apiError(503, "study_redirect_unavailable")),
    })
    const snapshot = await loadAssessmentDebrief(SESSION)
    expect(snapshot).toMatchObject({ state: "error", studyExitReadFailed: true, error: null })
    expect(snapshot.retryable).toBeUndefined()
  })

  it.each([null, "http://example.test"])("refuses an invalid study return %s", async (url) => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "study_exit")),
      getSelfAssessment: vi.fn().mockResolvedValue({
        session_id: SESSION, attempt_index: 2, study_exit: true, required: false,
        recorded: { rating: 3 }, completion_redirect_url: url, score_state: "pending",
      }),
    })
    expect((await loadAssessmentDebrief(SESSION)).state).toBe("error")
  })

  it.each([
    ["ready", null], ["ready", 6], ["pending", 3], ["failed", 2],
  ])("refuses an inconsistent study score %s / %s", async (state, score) => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "study_exit")),
      getSelfAssessment: vi.fn().mockResolvedValue({
        session_id: SESSION, attempt_index: 2, study_exit: true, required: false, recorded: { rating: 3 },
        completion_redirect_url: "https://survey.example.test/return", score_state: state, overall_score_out_of_5: score,
      }),
    })
    expect(await loadAssessmentDebrief(SESSION)).toMatchObject({ state: "error", studyExitReadFailed: true })
  })

  // The rating read beside the scoring-job read during the wait.
  const waitingRead = (
    getSelfAssessment: () => Promise<unknown>,
    getSessionScoringJob: () => Promise<unknown> = async () => ({ status: "running", stage: "evaluating" }),
  ) => {
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "debrief_pending")),
      getSessionScoringJob,
      getSession: async () => ({ status: "submitted", timebox_state: "expired", scenario_slug: "acme-hr" }),
      getSelfAssessment,
    })
    return loadAssessmentDebrief(SESSION)
  }
  const JOB_STATES: [string, () => Promise<unknown>][] = [
    ["running", async () => ({ status: "running", stage: "evaluating" })],
    ["completed", async () => ({ status: "completed", stage: "reviewing" })],
    ["not yet created", async () => { throw apiError(404, "not_found") }],
  ]

  it.each(TRANSIENT.flatMap(([name, failure]) => JOB_STATES.map(([job, read]) => [name, job, failure, read] as const)))(
    "marks %s on the waiting self-assessment read retryable (job %s)",
    async (_name, jobState, failure, job) => {
      bindCookies()
      expect(await waitingRead(async () => { throw failure() }, job)).toEqual({
        ...RETRYABLE_DEBRIEF,
        ...(jobState === "not yet created" ? { scenarioSlug: "acme-hr" } : {}),
      })
    },
  )

  it.each([
    ["a 401", apiError(401, "token_expired")],
    ["a 403", apiError(403, "forbidden")],
    ["a retired score", apiError(409, "scoring_protocol_retired:moves_v1")],
  ])("keeps %s on the waiting self-assessment read as the read error", async (_name, failure) => {
    bindCookies()
    const result = await waitingRead(async () => { throw failure })
    expect(result).toMatchObject({ state: "pending", selfAssessment: { state: "error" } })
    expect(result).not.toHaveProperty("retryable")
  })

  it.each([
    ["an invalid binding", { signature: "invalid" }, null],
    ["a binding to another session", OTHER_BINDING, null],
    ["a missing identity", { candidateId: undefined }, null],
    ["a missing token", { token: undefined }, null],
    ["a 401", {}, apiError(401, "token_expired")],
    ["a 403", {}, apiError(403, "forbidden")],
    ["a retired score", {}, apiError(409, "scoring_protocol_retired:moves_v1")],
    ["a withheld debrief", {}, apiError(409, "feedback_withheld")],
  ] as const)("keeps %s final", async (_name, cookies, failure) => {
    bindCookies(cookies)
    const getAssessmentDebrief = vi.fn().mockRejectedValue(failure)
    client.mockReturnValue({ getAssessmentDebrief })
    const result = await loadAssessmentDebrief(SESSION)
    expect(result.state).not.toBe("pending")
    expect(result).not.toHaveProperty("retryable")
    if (failure === null) expect(getAssessmentDebrief).not.toHaveBeenCalled()
  })

  it("rethrows a navigation error instead of retrying it", async () => {
    bindCookies()
    const navigation = navigationError()
    client.mockReturnValue({ getAssessmentDebrief: vi.fn().mockRejectedValue(navigation) })
    await expect(loadAssessmentDebrief(SESSION)).rejects.toBe(navigation)
  })
})

describe("reflection loader", () => {
  it.each(TRANSIENT)("marks %s retryable with the route's session and no raw detail", async (_name, failure) => {
    bindCookies()
    client.mockReturnValue({ getSelfReflection: vi.fn().mockRejectedValue(failure()) })
    expect(await loadSelfReflection(SESSION)).toEqual({
      state: "error", status: null, error: null, retryable: true, sessionId: SESSION,
    })
  })

  it.each([
    ["an invalid binding", { signature: "invalid" }, null, "error"],
    ["a binding to another session", OTHER_BINDING, null, "error"],
    ["a missing token", { token: undefined }, null, "error"],
    ["a 401", {}, apiError(401, "token_expired"), "error"],
    ["a 403", {}, apiError(403, "forbidden"), "error"],
    ["a retired score", {}, apiError(409, "scoring_protocol_retired:legacy"), "retired"],
    ["a Task 2 session", {}, apiError(409, "self_reflection_not_applicable"), "not_applicable"],
    ["an active Task 1", {}, apiError(409, "session_not_submitted"), "not_submitted"],
  ] as const)("keeps %s final", async (_name, cookies, failure, state) => {
    bindCookies(cookies)
    const getSelfReflection = vi.fn().mockRejectedValue(failure)
    client.mockReturnValue({ getSelfReflection })
    const result = await loadSelfReflection(SESSION)
    expect(result.state).toBe(state)
    expect(result).not.toHaveProperty("retryable")
    if (failure === null) expect(getSelfReflection).not.toHaveBeenCalled()
  })

  it("rethrows a navigation error instead of retrying it", async () => {
    bindCookies()
    const navigation = navigationError()
    client.mockReturnValue({ getSelfReflection: vi.fn().mockRejectedValue(navigation) })
    await expect(loadSelfReflection(SESSION)).rejects.toBe(navigation)
  })
})

// Only a fetch rejection from the API client is a transport failure. A
// malformed base URL and a programming TypeError stay final on both loaders.
describe("TypeErrors through the real API client", () => {
  const realClient = async (baseUrl: string) => {
    const { AiwApiClient } = await vi.importActual<typeof import("@/lib/aiw/client")>("@/lib/aiw/client")
    return new AiwApiClient({ baseUrl, bootstrapToken: "b", organizationId: "o", adminUserId: "a", candidateUserId: "c" })
  }
  const readBoth = async () => [await loadAssessmentDebrief(SESSION), await loadSelfReflection(SESSION)]

  afterEach(() => vi.unstubAllGlobals())

  it("retries a fetch rejection on both loaders", async () => {
    bindCookies()
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")))
    client.mockReturnValue(await realClient("http://api.test"))
    for (const result of await readBoth()) expect(result).toHaveProperty("retryable", true)
  })

  it.each(["not a url", "api.internal:8000"])("keeps the API base URL %s final on both loaders", async (baseUrl) => {
    bindCookies()
    client.mockReturnValue(await realClient(baseUrl))
    for (const result of await readBoth()) {
      expect(result).toMatchObject({ state: "error", error: null })
      expect(result).not.toHaveProperty("retryable")
    }
  })

  it("keeps a body that cannot be serialized out of the transport class", async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal("fetch", fetchMock)
    const rating: Record<string, unknown> = {}
    rating.self = rating
    const failure = await (await realClient("http://api.test")).submitSelfAssessment("jwt", SESSION, { rating } as never).catch((error) => error)
    expect(failure).toBeInstanceOf(TypeError)
    expect(failure).not.toBeInstanceOf(AiwTransportError)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("keeps a null dereference in a loader final on both loaders", async () => {
    bindCookies()
    client.mockReturnValue(null)
    for (const result of await readBoth()) {
      expect(result).toMatchObject({ state: "error", error: null })
      expect(result).not.toHaveProperty("retryable")
    }
  })

  it("gives an unexpected self-assessment gate read failure no raw detail", async () => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "self_assessment_required")),
      getSelfAssessment: vi.fn().mockRejectedValue(new TypeError("Cannot read properties of undefined (reading 'rating')")),
    })
    expect(await loadAssessmentDebrief(SESSION)).toMatchObject({ state: "error", error: null })
  })

  it("keeps a null session read after a scoring-job 404 final", async () => {
    bindCookies()
    client.mockReturnValue({
      getAssessmentDebrief: vi.fn().mockRejectedValue(apiError(409, "debrief_pending")),
      getSessionScoringJob: vi.fn().mockRejectedValue(apiError(404)),
      getSelfAssessment: vi.fn().mockResolvedValue({ required: true, recorded: null }),
      getSession: vi.fn().mockResolvedValue(null),
    })
    const result = await loadAssessmentDebrief(SESSION)
    expect(result.state).toBe("error")
    expect(result).not.toHaveProperty("retryable")
  })
})
