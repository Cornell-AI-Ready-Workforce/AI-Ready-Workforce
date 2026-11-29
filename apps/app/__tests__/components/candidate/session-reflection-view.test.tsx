/**
 * SessionReflectionView — the control-arm between-task step (pilot RCT). Covers
 * the dimension card that invites the four fluency dimensions, the two-box
 * reflection, the required usefulness question, and the single Begin Task 2
 * press that records the reflection, then the reaction, then launches. Nothing
 * here may render a dimension score or band — the AI feedback is withheld.
 */

import { act } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { renderToString } from "react-dom/server"
import userEvent from "@testing-library/user-event"

const { mockLaunchNextAttempt, mockSubmitReflection, mockSubmitReaction, mockSubmitSelfAssessment, mockPush, mockRefresh } =
  vi.hoisted(() => ({
    mockLaunchNextAttempt: vi.fn(),
    mockSubmitReflection: vi.fn(),
    mockSubmitReaction: vi.fn(),
    mockSubmitSelfAssessment: vi.fn(),
    mockPush: vi.fn(),
    mockRefresh: vi.fn(),
  }))

vi.mock("next/navigation", () => {
  const router = { push: mockPush, refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: mockLaunchNextAttempt,
  submitSelfReflectionAction: mockSubmitReflection,
  submitFeedbackReactionAction: mockSubmitReaction,
  submitSelfAssessmentAction: mockSubmitSelfAssessment,
}))

import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import type { SelfReflectionSnapshot } from "@/actions/assessment-runs"
import type { SelfReflectionDimension, SelfReflectionStatus } from "@/lib/aiw/types"

const DIMENSIONS: SelfReflectionDimension[] = [
  {
    key: "delegation",
    label: "Delegation",
    subtitle: "Choosing what to ask AI to do",
    definition: "Deciding what the AI should handle and what stays yours.",
  },
  {
    key: "description",
    label: "Description",
    subtitle: "Giving clear instructions and context",
    definition: "Briefing the AI clearly.",
  },
  {
    key: "discernment",
    label: "Discernment",
    subtitle: "Judging the AI’s responses critically",
    definition: "Evaluating AI output against the evidence.",
  },
  {
    key: "diligence",
    label: "Diligence",
    subtitle: "Verifying and improving the work",
    definition: "Taking responsibility for what ships.",
  },
]

function status(overrides: Partial<SelfReflectionStatus> = {}): SelfReflectionStatus {
  return {
    self_assessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    session_id: "session-1",
    attempt_index: 1,
    feedback_condition: "self_reflection",
    improvement_bonus: false,
    overall_score_out_of_5: 3,
    score_state: "ready",
    score_stage: null,
    score_error_detail: null,
    recorded: false,
    recorded_at: null,
    reflection: null,
    feedback_reaction_recorded: false,
    dimensions: DIMENSIONS,
    next_attempt_start_url: "/assessment/start?token=task-2-token",
    next_attempt_label: "Start Task 2",
    ...overrides,
  }
}

// The score job still runs: the page shows the wait card.
const PENDING: Partial<SelfReflectionStatus> = { score_state: "pending", score_stage: "evaluating", overall_score_out_of_5: null }

function readySnapshot(overrides: Partial<SelfReflectionStatus> = {}): SelfReflectionSnapshot {
  return { state: "ready", status: status(overrides), error: null }
}

// The server's canonical record, deliberately different text from what fill()
// types, so a surface that froze the draft instead of the response fails.
const SERVER_REFLECTION = { did_well: "Recorded strength.", improve_next: "Recorded next step." }

function recordResult(overrides: Partial<SelfReflectionStatus> = {}) {
  return {
    ok: true,
    status: status({
      recorded: true,
      recorded_at: "2026-09-02T10:00:00Z",
      reflection: SERVER_REFLECTION,
      ...overrides,
    }),
    error: null,
  }
}

// Answers must clear the 100-character minimum after trimming.
const DID_WELL = "I planned the work before asking.".padEnd(100, ".")
const IMPROVE_NEXT = "I will verify each claim next time.".padEnd(100, ".")

function box(field: "did_well" | "improve_next"): HTMLTextAreaElement {
  return document.getElementById(`reflection-${field}`) as HTMLTextAreaElement
}

function fillBoxes(): void {
  fireEvent.change(box("did_well"), { target: { value: DID_WELL } })
  fireEvent.change(box("improve_next"), { target: { value: IMPROVE_NEXT } })
}

function answerQuestion(label = "Very"): void {
  fireEvent.click(screen.getByRole("button", { name: label }))
}

function fill(): void {
  fillBoxes()
  answerQuestion()
}

// L282: the items of the "To begin Task 2:" alert, or none while it is absent.
function gapItems(): string[] {
  const gaps = screen.queryAllByRole("alert").find((node) => node.textContent?.startsWith("To begin Task 2:"))
  return gaps ? within(gaps).getAllByRole("listitem").map((item) => item.textContent ?? "") : []
}

// Issue #433: a poll tick refreshes after its conditional read resolves.
async function advancePolls(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms))
}

beforeEach(() => {
  mockLaunchNextAttempt.mockReset()
  mockSubmitReflection.mockReset()
  mockSubmitReaction.mockReset()
  mockSubmitSelfAssessment.mockReset()
  mockPush.mockReset()
  mockRefresh.mockReset()
  window.sessionStorage.clear()
  // Each poll's conditional read reports a change unless a test says otherwise.
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })))
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe("bonus score", () => {
  afterEach(() => {
    vi.useRealTimers()
    window.sessionStorage.clear()
  })

  it("shows the wait card and no form while polling the pending score, then the form once ready", async () => {
    vi.useFakeTimers()
    mockRefresh.mockClear()
    const { rerender } = render(<SessionReflectionView snapshot={readySnapshot(PENDING)} />)
    expect(screen.getByRole("status")).toHaveTextContent("Preparing your overall score")
    expect(screen.getByText("Your reflection opens automatically when this finishes. Do not refresh the page.")).toBeInTheDocument()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
    expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(0)
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument()
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledOnce()
    rerender(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, score_stage: "reviewing" })} />)
    expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(2)
    rerender(<SessionReflectionView snapshot={readySnapshot({ improvement_bonus: true, score_state: "ready", score_stage: null, overall_score_out_of_5: 4 })} />)
    expect(screen.queryByRole("status")).not.toBeInTheDocument()
    expect(screen.getByText("/5 overall")).toBeInTheDocument()
    expect(screen.getAllByRole("textbox")).toHaveLength(2)
    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  // Issue #433: the pending score's poll reads the scoring job of the reflection's session.
  it("reads the scoring job of the reflection's session on each poll", async () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, session_id: "session-3" })} />)

    await advancePolls(3000)
    expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/candidate/session-3/scoring-job", expect.objectContaining({ cache: "no-store" }))
  })

  // L213: the headline and the line under the stepper change at 90 s and 120 s.
  it("changes the headline and adds a line under the stepper at 90 s and 120 s, with the stepper and footer unchanged", () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot(PENDING)} />)
    const status = screen.getByRole("status")
    const heading = () => within(status).getByRole("heading", { level: 1 })
    const footer = "Your reflection opens automatically when this finishes. Do not refresh the page."
    const line90 = "Still working. Most scores take two to three minutes."
    const line120 = "Almost there. Your reflection opens on its own."

    act(() => vi.advanceTimersByTime(90_000 - 1))
    expect(heading()).toHaveTextContent(/^Preparing your overall score$/)
    expect(status).not.toHaveTextContent(line90)
    expect(status).not.toHaveTextContent(line120)

    act(() => vi.advanceTimersByTime(1))
    expect(heading()).toHaveTextContent(/^Your reviewers are reading your session$/)
    expect(within(status).getByText(line90)).toBeInTheDocument()
    expect(within(status).getByText(footer)).toBeInTheDocument()

    act(() => vi.advanceTimersByTime(30_000))
    expect(heading()).toHaveTextContent(/^Still scoring your work$/)
    expect(within(status).getByText(line120)).toBeInTheDocument()
    expect(status).not.toHaveTextContent(line90)
    expect(within(status).getByTestId("scoring-step-live")).toBeInTheDocument()
    expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(0)
    expect(within(status).getByText(footer)).toBeInTheDocument()
  })

  it("keeps the wait card until 35 min, then shows the timed-out copy and stops polling", async () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot(PENDING)} />)
    await advancePolls(35 * 60 * 1000 - 1)
    expect(screen.queryByText("Your score is taking longer than expected to prepare.")).not.toBeInTheDocument()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
    await advancePolls(1)
    expect(screen.getByText("Your score is taking longer than expected to prepare.")).toBeInTheDocument()
    expect(screen.queryByTestId("scoring-step-live")).not.toBeInTheDocument()
    // The timed-out card keeps the first headline and no time line.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your overall score$/)
    expect(screen.queryByText(/two to three minutes|opens on its own/)).not.toBeInTheDocument()
    const callsAtCap = mockRefresh.mock.calls.length
    await advancePolls(60_000)
    expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap)
  })

  // L216: the timed-out wait card is not a dead end.
  it("offers Refresh on the timed-out wait card, and Refresh re-reads the page and restarts the polling", async () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot(PENDING)} />)
    await advancePolls(35 * 60 * 1000)
    const status = screen.getByRole("status")
    expect(status).toHaveTextContent("Your score is taking longer than expected to prepare.")
    const callsAtCap = mockRefresh.mock.calls.length

    fireEvent.click(within(status).getByRole("button", { name: "Refresh" }))
    expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 1)
    expect(screen.queryByText("Your score is taking longer than expected to prepare.")).not.toBeInTheDocument()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
    // The wait keeps the phase it reached before the cap.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Still scoring your work$/)

    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 2)
  })

  it("shows the exact reminder and overall score without dimension scores", () => {
    render(<SessionReflectionView snapshot={readySnapshot({ improvement_bonus: true, score_state: "ready", overall_score_out_of_5: 3 })} />)
    expect(screen.getByText("3")).toBeInTheDocument()
    expect(screen.getByText(/^Reminder: You are eligible/)).toHaveTextContent("Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.")
    expect(screen.getByText("$2 bonus").tagName).toBe("STRONG")
    expect(screen.queryByTestId("dimension-chip")).not.toBeInTheDocument()
  })

  it("lists a failed score first, focuses the score box error, and launches nothing", async () => {
    const user = userEvent.setup()
    render(<SessionReflectionView snapshot={readySnapshot({ improvement_bonus: true, score_state: "failed", score_error_detail: "Scoring failed. Contact support with request ID: bonus-test." })} />)
    const scoreError = screen.getByRole("alert")
    expect(scoreError).toHaveTextContent("Scoring failed. Contact support with request ID: bonus-test.")
    fireEvent.change(box("did_well"), { target: { value: DID_WELL } })
    answerQuestion()
    const action = screen.getByRole("button", { name: "Begin Task 2" })
    expect(action).toBeEnabled()

    await user.click(action)

    expect(gapItems()).toEqual([
      "Contact support about your Task 1 score.",
      "Write at least 100 characters in “What to improve next”.",
    ])
    expect(scoreError).toHaveFocus()
    expect(box("improve_next")).toHaveAccessibleDescription("Required.")
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
  })
})

describe("self-assessment in the reflection wait card", () => {
  const QUESTION = "How well do you think you did on the task?"
  const RATE_FOOTER = "Your report opens after you rate your work. Do not refresh the page."
  const READY_FOOTER = "Your report opens after you rate your work."
  const LIVE_FOOTER = "Your reflection opens automatically when this finishes. Do not refresh the page."
  const REQUIRED = { session_id: "session-1", attempt_index: 1, required: true, recorded: null }
  const RECORDED = {
    session_id: "session-1",
    attempt_index: 1,
    required: false,
    recorded: { rating: 3, comment: null, recorded_at: "2026-10-16T10:00:00Z" },
  }

  afterEach(() => {
    vi.useRealTimers()
  })

  function group(): HTMLElement {
    return screen.getByRole("radiogroup", { name: QUESTION })
  }

  it("asks for the self-assessment under the status region while the score is pending, and keeps polling", async () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, self_assessment: REQUIRED })} />)

    const status = screen.getByRole("status")
    expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your overall score$/)
    expect(within(status).getByTestId("scoring-step-live")).toBeInTheDocument()
    expect(within(status).getByText(RATE_FOOTER)).toBeInTheDocument()
    expect(status).not.toHaveTextContent(LIVE_FOOTER)
    expect(status).not.toContainElement(group())
    expect(status.compareDocumentPosition(group()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByRole("button", { name: "Save self-assessment" })).toBeEnabled()
    expect(box("did_well")).toBeNull()

    await advancePolls(90_000)
    expect(mockRefresh.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(within(status).getByText("Still working. Most scores take two to three minutes.")).toBeInTheDocument()

    // The reflection opens only after the save, so the 120 s line is not shown.
    await advancePolls(30_000)
    expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Still scoring your work$/)
    expect(status).not.toHaveTextContent("Almost there. Your reflection opens on its own.")
    expect(within(status).getByText(RATE_FOOTER)).toBeInTheDocument()
  })

  it.each([
    ["a ready score", { improvement_bonus: true, score_state: "ready" as const, score_stage: null, overall_score_out_of_5: 4 }],
    ["a failed score", { improvement_bonus: true, score_state: "failed" as const, score_stage: null, score_error_detail: "Scoring failed." }],
  ])("shows the ready card with See my feedback for %s, and does not poll", (_case, overrides) => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={readySnapshot({ ...overrides, self_assessment: REQUIRED })} />)

    const status = screen.getByRole("status")
    expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Your feedback is ready$/)
    expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(3)
    expect(screen.queryByTestId("scoring-step-live")).not.toBeInTheDocument()
    expect(within(status).getByText(READY_FOOTER)).toBeInTheDocument()
    expect(status).not.toHaveTextContent("Do not refresh the page.")
    expect(status).not.toContainElement(group())
    expect(screen.getByRole("button", { name: "See my feedback" })).toBeEnabled()
    expect(screen.queryByText("/5 overall")).not.toBeInTheDocument()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(box("did_well")).toBeNull()

    act(() => vi.advanceTimersByTime(130_000))
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it("saves the self-assessment for the reflection's session and refreshes the page", async () => {
    mockSubmitSelfAssessment.mockResolvedValue({ ok: true, status: RECORDED, error: null })
    render(<SessionReflectionView snapshot={readySnapshot({ session_id: "session-3", self_assessment: REQUIRED })} />)

    fireEvent.click(screen.getByRole("radio", { name: "3" }))
    fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), { target: { value: "Fair." } })
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "See my feedback" })))

    expect(mockSubmitSelfAssessment).toHaveBeenCalledWith("session-3", { rating: 3, comment: "Fair." })
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("shows the saved line above the live footer while the score is pending, with no form", () => {
    render(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, self_assessment: RECORDED })} />)

    const status = screen.getByRole("status")
    const saved = within(status).getByText("Self-assessment saved")
    expect(saved.compareDocumentPosition(within(status).getByText(LIVE_FOOTER)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
    expect(screen.queryByRole("button")).not.toBeInTheDocument()
  })

  it("opens today's reflection once the self-assessment is saved and the score is ready", () => {
    render(
      <SessionReflectionView
        snapshot={readySnapshot({ improvement_bonus: true, score_state: "ready", score_stage: null, overall_score_out_of_5: 4, self_assessment: RECORDED })}
      />,
    )

    expect(screen.queryByRole("status")).not.toBeInTheDocument()
    expect(screen.queryByText("Self-assessment saved")).not.toBeInTheDocument()
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
    expect(screen.getByText("/5 overall")).toBeInTheDocument()
    expect(box("did_well")).toBeInTheDocument()
  })

  it("keeps a choice and a comment across the polls and the move to the ready card", async () => {
    vi.useFakeTimers()
    const { rerender } = render(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, self_assessment: REQUIRED })} />)
    fireEvent.click(screen.getByRole("radio", { name: "5" }))
    fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), { target: { value: "Went well." } })

    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledOnce()
    rerender(<SessionReflectionView snapshot={readySnapshot({ ...PENDING, score_stage: "reviewing", self_assessment: REQUIRED })} />)
    expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(2)
    expect(screen.getByRole("radio", { name: "5" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveValue("Went well.")

    rerender(
      <SessionReflectionView
        snapshot={readySnapshot({ improvement_bonus: true, score_state: "ready", score_stage: null, overall_score_out_of_5: 4, self_assessment: REQUIRED })}
      />,
    )
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Your feedback is ready$/)
    expect(screen.getByRole("radio", { name: "5" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveValue("Went well.")
    expect(screen.getByRole("button", { name: "See my feedback" })).toBeEnabled()
  })
})

describe("SessionReflectionView", () => {
  // L282: Begin Task 2 stays clickable; a press with a gap explains it instead.
  it("keeps Begin Task 2 enabled, and a press with a short box flags and focuses it and records nothing", async () => {
    const user = userEvent.setup()
    render(<SessionReflectionView snapshot={readySnapshot()} />)
    const action = screen.getByRole("button", { name: "Begin Task 2" })
    fireEvent.change(box("did_well"), { target: { value: DID_WELL } })
    // 99 characters — one under the floor.
    fireEvent.change(box("improve_next"), { target: { value: "x".repeat(99) } })
    answerQuestion()
    expect(action).toBeEnabled()
    // The error must be in place when focus lands, so a screen reader reads it with the box.
    const atFocus: { invalid: string | null; description: string | null | undefined }[] = []
    box("improve_next").addEventListener("focus", () => {
      const field = box("improve_next")
      atFocus.push({
        invalid: field.getAttribute("aria-invalid"),
        description: document.getElementById(field.getAttribute("aria-describedby") ?? "")?.textContent,
      })
    })

    await user.click(action)

    expect(atFocus).toEqual([{ invalid: "true", description: "At least 100 characters." }])
    const gaps = screen.getByRole("alert")
    expect(gaps).toHaveTextContent(/^To begin Task 2:/)
    expect(gapItems()).toEqual(["Write at least 100 characters in “What to improve next”."])
    // Inside the next-task card, under the button row.
    expect(gaps.parentElement).toContainElement(action)
    expect(action.compareDocumentPosition(gaps) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(box("improve_next")).toHaveAttribute("aria-invalid", "true")
    expect(box("improve_next")).toHaveAccessibleDescription("At least 100 characters.")
    expect(box("improve_next")).toHaveFocus()
    expect(box("did_well")).not.toHaveAttribute("aria-invalid")
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
  })

  it("lists every gap in page order only after a press, and drops each one as it closes", async () => {
    const user = userEvent.setup()
    render(<SessionReflectionView snapshot={readySnapshot()} />)
    const options = screen.getByRole("group", { name: "How useful was the feedback and reflection activity on this page?" })
    expect(gapItems()).toEqual([])
    expect(options).not.toHaveAccessibleDescription()

    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(gapItems()).toEqual([
      "Write at least 100 characters in “What you did well”.",
      "Write at least 100 characters in “What to improve next”.",
      "Answer the question about the feedback.",
    ])
    expect(box("did_well")).toHaveAccessibleDescription("Required.")
    expect(box("did_well")).toHaveFocus()
    expect(options).toHaveAccessibleDescription("Answer the question about the feedback.")

    fireEvent.change(box("did_well"), { target: { value: DID_WELL } })
    expect(gapItems()).toEqual([
      "Write at least 100 characters in “What to improve next”.",
      "Answer the question about the feedback.",
    ])
    expect(box("did_well")).not.toHaveAttribute("aria-invalid")
    answerQuestion()
    expect(gapItems()).toEqual(["Write at least 100 characters in “What to improve next”."])
    expect(options).not.toHaveAccessibleDescription()
    fireEvent.change(box("improve_next"), { target: { value: IMPROVE_NEXT } })
    expect(screen.queryByRole("alert")).toBeNull()
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
  })

  // L217: the hand-off states the Task 1 session's time limit, never an assumed one.
  it.each([
    [45, "Next: a second task. New scenario, same 45 minutes. The clock starts when you begin."],
  ])("states a %s-minute limit in the Task 2 hand-off as the session sets it", (timeLimitMinutes, sentence) => {
    render(<SessionReflectionView snapshot={readySnapshot()} timeLimitMinutes={timeLimitMinutes} />)

    expect(screen.getByText(/^Next: a second task\./).textContent).toBe(sentence)
  })

  it("records the reflection, then the reaction, then launches Task 2 and clears the draft", async () => {
    const user = userEvent.setup()
    mockSubmitReflection.mockResolvedValue(recordResult())
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    expect(window.sessionStorage.getItem("aiw-self-reflection-session-1")).toContain("I planned the work")

    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).toHaveBeenCalledWith("session-1", {
      did_well: DID_WELL,
      improve_next: IMPROVE_NEXT,
    })
    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "very")
    expect(mockSubmitReflection.mock.invocationCallOrder[0]).toBeLessThan(
      mockSubmitReaction.mock.invocationCallOrder[0],
    )
    expect(mockSubmitReaction.mock.invocationCallOrder[0]).toBeLessThan(
      mockLaunchNextAttempt.mock.invocationCallOrder[0],
    )
    expect(mockLaunchNextAttempt).toHaveBeenCalledWith("/assessment/start?token=task-2-token")
    expect(mockPush).toHaveBeenCalledWith("/session/task-2-session/start")
    expect(window.sessionStorage.getItem("aiw-self-reflection-session-1")).toBeNull()
    expect(await screen.findByRole("link", { name: "Resume Task 2" })).toBeInTheDocument()
  })

  it("skips a reflection the server already has and records only the reaction", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    render(
      <SessionReflectionView
        snapshot={readySnapshot({
          recorded: true,
          recorded_at: "2026-09-02T10:00:00Z",
          reflection: SERVER_REFLECTION,
          feedback_reaction_recorded: false,
        })}
      />,
    )

    // readOnly, not disabled: the recorded answers stay in the tab order.
    expect(box("did_well")).toHaveAttribute("readonly")
    expect(box("did_well")).toBeEnabled()
    expect(box("did_well")).toHaveValue("Recorded strength.")
    expect(box("improve_next")).toHaveValue("Recorded next step.")

    answerQuestion("Extremely")
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "extremely")
  })

  it("hides the question and launches directly when both records already exist", async () => {
    const user = userEvent.setup()
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    render(
      <SessionReflectionView
        snapshot={readySnapshot({
          recorded: true,
          reflection: SERVER_REFLECTION,
          feedback_reaction_recorded: true,
        })}
      />,
    )

    expect(
      screen.queryByText("How useful was the feedback and reflection activity on this page?"),
    ).toBeNull()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
  })

  it("shows the error and does not launch when the reaction fails, then retries only what is missing", async () => {
    const user = userEvent.setup()
    mockSubmitReflection.mockResolvedValue(recordResult())
    mockSubmitReaction.mockResolvedValueOnce({ ok: false, error: "Your response couldn’t be saved. Try again." })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("Your response couldn’t be saved. Try again.")
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
    // The reflection landed, so the boxes freeze on the SERVER's record.
    expect(box("did_well")).toHaveAttribute("readonly")
    expect(box("did_well")).toHaveValue("Recorded strength.")
    const retry = screen.getByRole("button", { name: "Begin Task 2" })
    expect(retry).toBeEnabled()

    mockSubmitReaction.mockResolvedValueOnce({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    await user.click(retry)

    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).toHaveBeenCalledOnce()
    expect(mockSubmitReaction).toHaveBeenCalledTimes(2)
  })

  it("restores the boxes a failed record leaves behind and shows the sanitized error", async () => {
    const user = userEvent.setup()
    mockSubmitReflection.mockResolvedValue({
      ok: false,
      status: null,
      error: "Session mismatch. Reopen the assessment link.",
    })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("Session mismatch. Reopen the assessment link.")
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
    const restored = screen.getByRole("button", { name: "Begin Task 2" })
    expect(restored).toBeEnabled()
    expect(restored).toHaveAttribute("aria-busy", "false")
    // The draft survives a failed record so nothing typed is lost.
    expect(window.sessionStorage.getItem("aiw-self-reflection-session-1")).toContain("I planned the work")
  })

  it("keeps a recorded reflection read-only when the launch fails, and retries only the launch", async () => {
    const user = userEvent.setup()
    mockSubmitReflection.mockResolvedValue(
      recordResult({ next_attempt_start_url: "/assessment/start?token=minted-token" }),
    )
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({ ok: false, error: null, sessionStartUrl: null, resumeUrl: null })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Task 2 could not be launched. Refresh and try again.",
    )
    // The link the POST minted is the one used, not the one the page loaded with.
    expect(mockLaunchNextAttempt).toHaveBeenCalledWith("/assessment/start?token=minted-token")

    mockSubmitReflection.mockClear()
    mockSubmitReaction.mockClear()
    mockLaunchNextAttempt.mockClear()
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockLaunchNextAttempt).toHaveBeenCalledWith("/assessment/start?token=minted-token")
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
  })

  it("does not launch a stale link when the canonical record carries none", async () => {
    const user = userEvent.setup()
    // The page loaded with a link; the POST's canonical status says there is
    // none. The stale prop must not be launched.
    mockSubmitReflection.mockResolvedValue(recordResult({ next_attempt_start_url: null }))
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Task 2 could not be launched. Refresh and try again.",
    )
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
  })

  it("records once for two synchronous clicks", async () => {
    const record = { release: () => {} }
    mockSubmitReflection.mockImplementation(
      () =>
        new Promise((resolve) => {
          record.release = () => resolve(recordResult())
        }),
    )
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    fill()
    // `working` is a render behind a second synchronous click, so the ref mutex
    // is what has to hold here.
    const action = screen.getByRole("button", { name: "Begin Task 2" })
    act(() => {
      fireEvent.click(action)
      expect(action).toBeEnabled()
      fireEvent.click(action)
    })

    expect(mockSubmitReflection).toHaveBeenCalledOnce()
    record.release()
    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
  })

  it("shows the character counters at their thresholds", () => {
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    // The minimum shows from the empty box; trimmed length drives it, so
    // "  x  " counts as 1.
    expect(screen.getAllByText("0 / 100 characters minimum")).toHaveLength(2)
    fireEvent.change(box("did_well"), { target: { value: "  x  " } })
    expect(screen.getByText("1 / 100 characters minimum")).toBeInTheDocument()
    fireEvent.change(box("did_well"), { target: { value: "x".repeat(100) } })
    expect(screen.getAllByText(/\/ 100 characters minimum$/)).toHaveLength(1)

    fireEvent.change(box("did_well"), { target: { value: "x".repeat(1999) } })
    expect(screen.queryByText("1999 / 2500")).toBeNull()
    fireEvent.change(box("did_well"), { target: { value: "x".repeat(2000) } })
    expect(screen.getByText("2000 / 2500")).toBeInTheDocument()
    expect(box("did_well")).toHaveAttribute("maxlength", "2500")
  })

  it("hydrates a restored draft without a server/client mismatch", () => {
    // The server never sees sessionStorage: it renders empty boxes and the
    // empty-state counters. The client must hydrate that same markup first
    // and only then show the restored draft.
    const html = renderToString(<SessionReflectionView snapshot={readySnapshot()} />)
    window.sessionStorage.setItem(
      "aiw-self-reflection-session-1",
      JSON.stringify({ did_well: DID_WELL, improve_next: IMPROVE_NEXT }),
    )
    const container = document.createElement("div")
    container.innerHTML = html
    document.body.appendChild(container)
    expect(container.textContent).toContain("0 / 100 characters minimum")
    const errors = vi.spyOn(console, "error").mockImplementation(() => {})
    const onRecoverableError = vi.fn()
    render(<SessionReflectionView snapshot={readySnapshot()} />, { container, hydrate: true, onRecoverableError })

    expect(onRecoverableError).not.toHaveBeenCalled()
    expect(errors.mock.calls.map((call) => String(call[0]))).not.toContainEqual(expect.stringMatching(/hydrat/i))
    expect(box("did_well")).toHaveValue(DID_WELL)
    expect(screen.queryByText(/characters minimum/)).toBeNull()
  })

  it("restores a stored draft, and works through a storage that throws on read, write, or clear", async () => {
    const user = userEvent.setup()
    window.sessionStorage.setItem(
      "aiw-self-reflection-session-1",
      JSON.stringify({ did_well: "Restored answer." }),
    )
    render(<SessionReflectionView snapshot={readySnapshot()} />)
    expect(box("did_well")).toHaveValue("Restored answer.")
    cleanup()

    const blocked = () => {
      throw new Error("storage blocked")
    }
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked)
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked)
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked)
    mockSubmitReflection.mockResolvedValue(recordResult())
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/task-2-session/start",
      resumeUrl: "/session/task-2-session/start",
    })
    render(<SessionReflectionView snapshot={readySnapshot()} />)

    // A blocked read costs only draft recovery.
    expect(box("did_well")).toHaveValue("")
    // A blocked write costs nothing: editing still works.
    fill()
    expect(box("did_well")).toHaveValue(DID_WELL)
    // A blocked clear costs nothing: the records and the launch still run.
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).toHaveBeenCalledOnce()
  })

  it("renders the sanitized error instead of a blank page when the step could not load", () => {
    render(
      <SessionReflectionView
        snapshot={{ state: "error", status: null, error: "Session mismatch. Reopen the assessment link." }}
      />,
    )
    expect(screen.getByText("Session mismatch. Reopen the assessment link.")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /begin task 2/i })).toBeNull()
  })
})

// L541-2: a retired score is final. The card offers no Refresh and nothing polls.
describe("retired score", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("shows the retired-score card with no Refresh and no polling", async () => {
    vi.useFakeTimers()
    render(<SessionReflectionView snapshot={{ state: "retired", status: null, error: "Feedback for this session is no longer available." }} />)

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Feedback for this session is no longer available\.$/)
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.queryByRole("status")).toBeNull()
    await advancePolls(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })
})
