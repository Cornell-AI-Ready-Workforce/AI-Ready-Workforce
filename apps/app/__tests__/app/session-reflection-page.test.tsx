import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockConnection, mockLoadSelfReflection, mockRedirect, mockGetSession } = vi.hoisted(() => ({
  mockConnection: vi.fn(),
  mockLoadSelfReflection: vi.fn(),
  mockGetSession: vi.fn(),
  mockRedirect: vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`)
  }),
}))

vi.mock("next/server", () => ({ connection: mockConnection }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/actions/assessment-runs", () => ({
  loadSelfReflection: mockLoadSelfReflection,
}))
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "candidate-token" }) }),
}))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ getSession: mockGetSession }) }))
// The stand-in view prints the hand-off sentence the real view renders.
vi.mock("@/components/candidate/session-reflection-view", () => ({
  SessionReflectionView: ({ snapshot, timeLimitMinutes, filmName }: { snapshot: { state: string }; timeLimitMinutes: number | null; filmName: string | null | undefined }) => (
    <>
      <div data-film-name={filmName === null ? "" : filmName}>reflection state: {snapshot.state}</div>
      <div>{nextTaskSentence(timeLimitMinutes)}</div>
    </>
  ),
}))

import SessionReflectionPage from "@/app/(candidate)/session/[id]/reflection/page"
import { nextTaskSentence } from "@/components/candidate/begin-task-2"
import { AiwTransportError } from "@/lib/aiw/transport-error"
import { AiwApiError } from "@/lib/aiw/types"

// No self-assessment asked: the reflection opens once the score allows it.
const NOT_REQUIRED = { self_assessment: { required: false, recorded: null } }
const PENDING = { state: "ready", status: { ...NOT_REQUIRED, score_state: "pending" }, error: null }
const unavailable = new AiwApiError("session read failed", { status: 503, errorCode: "unavailable", errorDetail: "Unavailable" })

function renderPage() {
  return SessionReflectionPage({ params: Promise.resolve({ id: "session-1" }) })
}

describe("candidate self-reflection page", () => {
  beforeEach(() => {
    mockConnection.mockReset()
    mockLoadSelfReflection.mockReset()
    mockRedirect.mockClear()
    mockGetSession.mockReset().mockResolvedValue({ policy: {}, scenario_slug: null })
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it("renders the step for a control-arm Task 1 sitting", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "ready", status: NOT_REQUIRED, error: null })

    render(await renderPage())

    expect(mockConnection).toHaveBeenCalledOnce()
    expect(mockLoadSelfReflection).toHaveBeenCalledWith("session-1")
    expect(screen.getByText("reflection state: ready")).toBeInTheDocument()
  })

  // L217: the Task 1 hand-off states the session's own time limit.
  it("reads the session's time limit for the Task 2 hand-off", async () => {
    mockLoadSelfReflection.mockResolvedValue({
      state: "ready",
      status: { ...NOT_REQUIRED, improvement_bonus: false, score_state: "ready" },
      error: null,
    })
    mockGetSession.mockResolvedValue({ policy: { time_limit_minutes: 45 }, scenario_slug: "acme-hr" })

    render(await renderPage())

    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("reflection state: ready")).toHaveAttribute("data-film-name", "acme-hr")
    expect(
      screen.getByText("Next: a second task. New scenario, same 45 minutes. The clock starts when you begin."),
    ).toBeInTheDocument()
  })

  it("lets a failed session read on the hand-off reach the route error surface", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "ready", status: NOT_REQUIRED, error: null })
    mockGetSession.mockRejectedValue(unavailable)

    await expect(renderPage()).rejects.toBe(unavailable)
  })

  it.each(["acme-hr", null])("passes the scenario slug from one session read while the score is pending: %s", async (scenarioSlug) => {
    mockLoadSelfReflection.mockResolvedValue(PENDING)
    mockGetSession.mockResolvedValue({ policy: {}, scenario_slug: scenarioSlug })

    render(await renderPage())

    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("reflection state: ready")).toHaveAttribute("data-film-name", scenarioSlug ?? "")
  })

  it("passes the film that AIW_WAIT_FILM_ALIASES names for a stored slug", async () => {
    vi.stubEnv("AIW_WAIT_FILM_ALIASES", '{"stored-hr": "acme-hr"}')
    mockLoadSelfReflection.mockResolvedValue(PENDING)
    mockGetSession.mockResolvedValue({ policy: {}, scenario_slug: "stored-hr" })

    render(await renderPage())

    expect(screen.getByText("reflection state: ready")).toHaveAttribute("data-film-name", "acme-hr")
  })

  it.each([
    ["a 503", unavailable],
    ["a transport error", new AiwTransportError(new TypeError("fetch failed"))],
  ])("keeps pending reflection with an unknown slug after %s", async (_name, failure) => {
    mockLoadSelfReflection.mockResolvedValue(PENDING)
    mockGetSession.mockRejectedValue(failure)

    render(await renderPage())

    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("reflection state: ready")).not.toHaveAttribute("data-film-name")
  })

  it("skips the session read for retryable reflection and passes an unknown slug", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "error", status: null, error: null, retryable: true, sessionId: "session-1" })

    render(await renderPage())

    expect(mockGetSession).not.toHaveBeenCalled()
    expect(screen.getByText("reflection state: error")).not.toHaveAttribute("data-film-name")
  })

  it("keeps a non-transient session read failure explicit during the reflection wait", async () => {
    const failure = new AiwApiError("session read failed", { status: 409, errorCode: "conflict", errorDetail: "Conflict" })
    mockLoadSelfReflection.mockResolvedValue(PENDING)
    mockGetSession.mockRejectedValue(failure)

    await expect(renderPage()).rejects.toBe(failure)
  })

  // L541-2: the retired card is final and shows no hand-off.
  it("reads no session for a retired score", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "retired", status: null, error: "Feedback for this session is no longer available." })
    mockGetSession.mockRejectedValue(new Error("session read failed"))

    render(await renderPage())

    expect(mockGetSession).not.toHaveBeenCalled()
    expect(screen.getByText("reflection state: retired")).toBeInTheDocument()
  })

  // The self-assessment card shows no hand-off either, so it reads no session.
  it("reads no session while the self-assessment card shows", async () => {
    mockLoadSelfReflection.mockResolvedValue({
      state: "ready",
      status: {
        improvement_bonus: false,
        score_state: "ready",
        self_assessment: { required: true, recorded: null },
      },
      error: null,
    })
    mockGetSession.mockRejectedValue(new Error("session read failed"))

    render(await renderPage())

    expect(mockGetSession).not.toHaveBeenCalled()
    expect(screen.getByText("reflection state: ready")).toBeInTheDocument()
  })

  it("forwards Task 1 reflection to the launched Task 2 session", async () => {
    mockLoadSelfReflection.mockResolvedValue({
      state: "ready",
      status: { feedback_condition: "ai_feedback", next_attempt_session_id: "other" },
      error: null,
    })

    await expect(renderPage()).rejects.toThrow("NEXT_REDIRECT:/session/other")

    expect(mockRedirect).toHaveBeenCalledWith("/session/other")
  })

  it.each(["ai_feedback", "ai_feedback_chat"])(
    "keeps %s reflection on the feedback page even though its status is readable",
    async (feedbackCondition) => {
      mockLoadSelfReflection.mockResolvedValue({
        state: "ready", status: { feedback_condition: feedbackCondition }, error: null,
      })
      await expect(renderPage()).rejects.toThrow("NEXT_REDIRECT:/session/session-1/feedback")
    },
  )

  it("renders an error when it has no bound session", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "error", status: null, error: "Unavailable" })

    render(await renderPage())

    expect(screen.getByText("reflection state: error")).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
    expect(mockGetSession).not.toHaveBeenCalled()
  })

  it("sends a treatment-arm or Task 2 sitting to its feedback report", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "not_applicable", status: null, error: null })

    await expect(renderPage()).rejects.toThrow("NEXT_REDIRECT:/session/session-1/feedback")
  })

  it("sends a still-active Task 1 back to the workspace", async () => {
    mockLoadSelfReflection.mockResolvedValue({ state: "not_submitted", status: null, error: null })

    await expect(renderPage()).rejects.toThrow("NEXT_REDIRECT:/session/session-1")
  })
})
