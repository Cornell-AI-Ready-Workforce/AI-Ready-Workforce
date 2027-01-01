import { Component, type ReactNode } from "react"
import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockConnection, mockLoadAssessmentDebrief, mockRedirect, mockGetSession } = vi.hoisted(() => ({
  mockConnection: vi.fn(),
  mockLoadAssessmentDebrief: vi.fn(),
  mockGetSession: vi.fn(),
  mockRedirect: vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`)
  }),
}))

vi.mock("next/server", () => ({ connection: mockConnection }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/actions/assessment-runs", () => ({
  loadAssessmentDebrief: mockLoadAssessmentDebrief,
}))
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "candidate-token" }) }),
}))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ getSession: mockGetSession }) }))
// The stand-in view prints the hand-off sentence the real view renders.
vi.mock("@/components/candidate/session-feedback-view", () => ({
  SessionFeedbackView: ({
    snapshot,
    timeLimitMinutes,
    filmName,
  }: {
    snapshot: { state: string; debrief?: { crash?: boolean } }
    timeLimitMinutes: number | null
    filmName: string | null | undefined
  }) => {
    if (snapshot.debrief?.crash) throw new Error("feedback render crash")
    return (
      <>
        <div data-film-name={filmName === null ? "" : filmName}>feedback state: {snapshot.state}</div>
        <div>{nextTaskSentence(timeLimitMinutes)}</div>
      </>
    )
  },
}))

import SessionFeedbackPage from "@/app/(candidate)/session/[id]/feedback/page"
import { nextTaskSentence } from "@/components/candidate/begin-task-2"
import { AiwTransportError } from "@/lib/aiw/transport-error"
import { AiwApiError } from "@/lib/aiw/types"

const TASK_2_START_URL = "/assessment/start?token=task-2-token"
const unavailable = new AiwApiError("session read failed", { status: 503, errorCode: "unavailable", errorDetail: "Unavailable" })

function renderPage() {
  return SessionFeedbackPage({ params: Promise.resolve({ id: "session-1" }), searchParams: Promise.resolve({}) })
}

// Stands in for the route's error.tsx boundary above the page.
class RouteErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? <div>route error surface</div> : this.props.children
  }
}

describe("candidate feedback page", () => {
  beforeEach(() => {
    mockConnection.mockReset()
    mockLoadAssessmentDebrief.mockReset()
    mockRedirect.mockClear()
    mockGetSession.mockReset().mockResolvedValue({ policy: {}, scenario_slug: null })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
    vi.restoreAllMocks()
  })

  it("reports a feedback render crash as failed and still shows the route error surface", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal("fetch", fetchMock)
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "ready",
      debrief: { crash: true, feedback_instance_id: "instance-1" },
    })

    render(
      <RouteErrorBoundary>
        {await SessionFeedbackPage({
          params: Promise.resolve({ id: "session-1" }),
          searchParams: Promise.resolve({}),
        })}
      </RouteErrorBoundary>,
    )

    expect(await screen.findByText("route error surface")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe("/api/candidate/session-1/feedback-instance/instance-1/displayed")
    expect(JSON.parse(init.body as string)).toEqual({ outcome: "failed", failure_code: "render_failed" })
  })

  it("forwards the score job id to the candidate-gated debrief loader", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "pending" })
    mockGetSession.mockResolvedValue({ policy: {}, scenario_slug: "acme-hr" })

    render(
      await SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({ score_job_id: "score-job-1" }),
      }),
    )

    expect(mockConnection).toHaveBeenCalledOnce()
    expect(mockLoadAssessmentDebrief).toHaveBeenCalledWith(
      "session-1",
      "score-job-1",
    )
    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("feedback state: pending")).toHaveAttribute("data-film-name", "acme-hr")
  })

  it.each(["acme-hr", null])("reuses the slug from a session read made during debrief loading: %s", async (scenarioSlug) => {
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "pending", scenarioSlug })

    render(await SessionFeedbackPage({
      params: Promise.resolve({ id: "session-1" }),
      searchParams: Promise.resolve({}),
    }))

    expect(mockGetSession).not.toHaveBeenCalled()
    expect(screen.getByText("feedback state: pending")).toHaveAttribute("data-film-name", scenarioSlug ?? "")
  })

  it("passes the film that AIW_WAIT_FILM_ALIASES names for a stored slug", async () => {
    vi.stubEnv("AIW_WAIT_FILM_ALIASES", '{"stored-hr": "acme-hr"}')
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "pending", scenarioSlug: "stored-hr" })

    render(await renderPage())

    expect(screen.getByText("feedback state: pending")).toHaveAttribute("data-film-name", "acme-hr")
  })

  it.each([
    ["a 503", unavailable],
    ["a transport error", new AiwTransportError(new TypeError("fetch failed"))],
  ])("keeps pending feedback with an unknown slug after %s", async (_name, failure) => {
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "pending" })
    mockGetSession.mockRejectedValue(failure)

    render(await renderPage())

    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("feedback state: pending")).not.toHaveAttribute("data-film-name")
  })

  it.each([undefined, "acme-hr"])("skips the session read for retryable feedback with slug %s", async (scenarioSlug) => {
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "error", retryable: true, scenarioSlug })

    render(await renderPage())

    expect(mockGetSession).not.toHaveBeenCalled()
    const view = screen.getByText("feedback state: error")
    if (scenarioSlug === undefined) expect(view).not.toHaveAttribute("data-film-name")
    else expect(view).toHaveAttribute("data-film-name", scenarioSlug)
  })

  it("keeps a non-transient session read failure explicit during the feedback wait", async () => {
    const failure = new TypeError("invalid API configuration")
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "pending" })
    mockGetSession.mockRejectedValue(failure)

    await expect(renderPage()).rejects.toBe(failure)
  })

  // L217: the Task 1 hand-off states the session's own time limit.
  it("reads the session's time limit for a Task 1 report with a Task 2 hand-off", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "ready",
      debrief: { next_attempt_start_url: TASK_2_START_URL },
    })
    mockGetSession.mockResolvedValue({ policy: { time_limit_minutes: 45 }, scenario_slug: "acme-hr" })

    render(
      await SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(mockGetSession).toHaveBeenCalledExactlyOnceWith("candidate-token", "session-1")
    expect(screen.getByText("feedback state: ready")).toHaveAttribute("data-film-name", "acme-hr")
    expect(
      screen.getByText("Next: a second task. New scenario, same 45 minutes. The clock starts when you begin."),
    ).toBeInTheDocument()
  })

  it("lets a failed session read on the hand-off reach the route error surface", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "ready",
      debrief: { next_attempt_start_url: TASK_2_START_URL },
    })
    mockGetSession.mockRejectedValue(unavailable)

    await expect(renderPage()).rejects.toBe(unavailable)
  })

  it.each([
    ["the score is retired", { state: "retired", debrief: null }],
    ["the report has no Task 2 hand-off", { state: "ready", debrief: { next_attempt_start_url: null } }],
  ])("reads no session when %s", async (_case, snapshot) => {
    mockLoadAssessmentDebrief.mockResolvedValue(snapshot)
    mockGetSession.mockRejectedValue(new Error("session read failed"))

    render(
      await SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(mockGetSession).not.toHaveBeenCalled()
    expect(screen.getByText(`feedback state: ${snapshot.state}`)).toBeInTheDocument()
  })

  it("keeps a saved study exit on the page for the overall score", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "self_assessment",
      studyExitUrl: "https://survey.example.test/return",
    })
    render(await SessionFeedbackPage({
      params: Promise.resolve({ id: "session-1" }), searchParams: Promise.resolve({}),
    }))
    expect(screen.getByText("feedback state: self_assessment")).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("forwards Task 1 feedback to the launched Task 2 session", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "ready",
      debrief: { next_attempt_session_id: "other" },
    })

    await expect(
      SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/other")

    expect(mockRedirect).toHaveBeenCalledWith("/session/other")
  })

  it("renders an error when it has no bound session", async () => {
    mockLoadAssessmentDebrief.mockResolvedValue({ state: "error", error: "Unavailable" })

    render(
      await SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByText("feedback state: error")).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("sends a control-arm Task 1 sitting to the self-reflection step instead of rendering feedback", async () => {
    // feedback_condition="self_reflection" withholds the Task 1 report entirely,
    // so the route must not fall through to the report surface.
    mockLoadAssessmentDebrief.mockResolvedValue({
      state: "withheld",
      reflectionPath: "/session/session-1/reflection",
    })

    await expect(
      SessionFeedbackPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/session-1/reflection")
    expect(mockRedirect).toHaveBeenCalledWith("/session/session-1/reflection")
  })
})
