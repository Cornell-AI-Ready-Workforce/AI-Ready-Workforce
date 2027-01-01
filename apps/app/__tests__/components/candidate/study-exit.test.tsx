/** Task 2 waits for an overall score only after the study participant has saved a rating. */

import { act } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"

const { mockSubmitSelfAssessment, mockRefresh } = vi.hoisted(() => ({
  mockSubmitSelfAssessment: vi.fn(),
  mockRefresh: vi.fn(),
}))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: mockSubmitSelfAssessment,
}))

import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"
import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"

const RATE: AssessmentDebriefSnapshot = {
  state: "self_assessment",
  debrief: null,
  selfAssessment: { session_id: "session-2", attempt_index: 2, required: true, recorded: null, study_exit: true },
  participantId: null,
  organizationId: null,
  error: null,
}

describe("study exit", () => {
  beforeEach(() => {
    vi.useFakeTimers()
    mockSubmitSelfAssessment.mockReset()
    mockRefresh.mockReset()
    vi.stubGlobal("fetch", vi.fn(async () => new Response('<svg class="wf" />', { headers: { "content-type": "image/svg+xml" } })))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("asks for the self-assessment with no feedback, report or scoring text, and does not poll", async () => {
    await act(async () => {
      render(<SessionFeedbackView sessionId="session-2" snapshot={RATE} />)
    })
    expect(screen.getByTestId("wait-film")).toBeInTheDocument()

    const question = "How well do you think you did on the task?"
    expect(screen.getByRole("heading", { level: 1, name: question })).toBeInTheDocument()
    expect(screen.getByRole("radiogroup", { name: question })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Save self-assessment" })).toBeEnabled()
    expect(screen.getByRole("main")).not.toHaveTextContent(/feedback|report|evaluating|reviewing/i)

    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(fetch).toHaveBeenCalledExactlyOnceWith("/wait-films/recovery-day-study-exit.svg")
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it("saves the rating, then refreshes once and does not poll", async () => {
    mockSubmitSelfAssessment.mockResolvedValue({ ok: true, status: null, error: null })
    render(<SessionFeedbackView sessionId="session-2" snapshot={RATE} />)

    fireEvent.click(screen.getByRole("radio", { name: "4" }))
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Save self-assessment" })))
    await act(() => vi.advanceTimersByTimeAsync(60_000))

    expect(mockSubmitSelfAssessment).toHaveBeenCalledExactlyOnceWith("session-2", { rating: 4, comment: null })
    expect(mockRefresh).toHaveBeenCalledOnce()
    expect(vi.mocked(fetch).mock.calls.every(([url]) => url === "/wait-films/recovery-day-study-exit.svg")).toBe(true)
  })

  function saved(state: "pending" | "ready" | "failed"): AssessmentDebriefSnapshot {
    return {
      ...RATE,
      studyExitUrl: "https://survey.example.test/return",
      selfAssessment: {
        session_id: "session-2", attempt_index: 2, study_exit: true, required: false,
        recorded: { rating: 5, comment: null, recorded_at: "2026-12-31T00:00:00Z" },
        score_state: state, overall_score_out_of_5: state === "ready" ? 3 : undefined,
      },
    }
  }

  it("waits after saving, then shows only the grade until the participant follows the link", async () => {
    const view = render(<SessionFeedbackView sessionId="session-2" snapshot={saved("pending")} />)
    expect(screen.getByText("Preparing your overall score")).toBeInTheDocument()
    expect(screen.queryByRole("link")).toBeNull()
    expect(screen.queryByRole("radiogroup")).toBeNull()
    await act(() => vi.advanceTimersByTimeAsync(3100))
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(<SessionFeedbackView sessionId="session-2" snapshot={saved("ready")} />)
    expect(screen.getByRole("main")).toHaveTextContent(/^Overall score3\/5Continue to survey$/)
    expect(screen.getByRole("link", { name: "Continue to survey" })).toHaveAttribute("href", "https://survey.example.test/return")
    await act(() => vi.advanceTimersByTimeAsync(30_000))
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("allows survey completion without inventing a grade on permanent failure", () => {
    render(<SessionFeedbackView sessionId="session-2" snapshot={saved("failed")} />)
    expect(screen.getByRole("alert")).toHaveTextContent("Scoring failed.")
    expect(screen.getByRole("main")).not.toHaveTextContent("/5")
    expect(screen.getByRole("link", { name: "Continue to survey" })).toHaveAttribute("href", "https://survey.example.test/return")
  })

  it("shows the rating read error with Refresh, then the form once a read succeeds", async () => {
    const failed: AssessmentDebriefSnapshot = { ...RATE, state: "error", selfAssessment: null, studyExitReadFailed: true }
    const { rerender } = render(<SessionFeedbackView sessionId="session-2" snapshot={failed} />)

    expect(screen.getByRole("alert")).toHaveTextContent("Your self-assessment couldn’t be loaded. Refresh and try again.")
    expect(screen.getByRole("main")).not.toHaveTextContent(/feedback|report|evaluating|reviewing|unavailable/i)
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()

    await act(() => vi.advanceTimersByTimeAsync(60_000))
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
    expect(mockRefresh).toHaveBeenCalledOnce()

    rerender(<SessionFeedbackView sessionId="session-2" snapshot={RATE} />)
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Save self-assessment" })).toBeEnabled()
  })
})
