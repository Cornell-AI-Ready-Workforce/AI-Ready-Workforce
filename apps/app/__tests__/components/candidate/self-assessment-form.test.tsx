/**
 * SelfAssessmentForm — the 1-5 self-assessment in the score wait card (owner
 * mock-up 2026-10-16, layout A, wording W1). Covers the labelled radio group,
 * the no-choice error, the pending button, and the save that refreshes the page.
 */

import { act } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen } from "@testing-library/react"

const { mockSubmitSelfAssessment, mockRefresh } = vi.hoisted(() => ({
  mockSubmitSelfAssessment: vi.fn(),
  mockRefresh: vi.fn(),
}))

vi.mock("next/navigation", () => {
  const router = { refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  submitSelfAssessmentAction: mockSubmitSelfAssessment,
}))

import { SelfAssessmentForm } from "@/components/candidate/self-assessment-form"

const QUESTION = "How well do you think you did on the task?"
const SAVED_STATUS = {
  session_id: "session-1",
  attempt_index: 1,
  required: false,
  recorded: { rating: 4, comment: null, recorded_at: "2026-10-16T10:00:00Z" },
}

function choice(value: number): HTMLElement {
  return screen.getByRole("radio", { name: String(value) })
}

function saveButton(): HTMLElement {
  return screen.getByRole("button", { name: "Save self-assessment" })
}

describe("SelfAssessmentForm", () => {
  beforeEach(() => {
    mockSubmitSelfAssessment.mockReset()
    mockRefresh.mockReset()
  })

  it("asks the question as a labelled group of five choices, with the end labels on 1 and 5", () => {
    render(<SelfAssessmentForm sessionId="session-1" ready={false} />)

    const group = screen.getByRole("radiogroup", { name: QUESTION })
    expect(group).not.toHaveAttribute("aria-invalid")
    expect(screen.getAllByRole("radio").map((radio) => radio.getAttribute("aria-checked"))).toEqual([
      "false",
      "false",
      "false",
      "false",
      "false",
    ])
    expect(choice(1)).toHaveAccessibleDescription("Not well")
    expect(choice(5)).toHaveAccessibleDescription("Very well")
    for (const value of [2, 3, 4]) expect(choice(value)).toHaveAccessibleDescription("")
    expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveAttribute("maxLength", "2500")
    expect(saveButton()).toBeEnabled()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("names the button See my feedback once grading has ended", () => {
    render(<SelfAssessmentForm sessionId="session-1" ready />)

    expect(screen.getByRole("button", { name: "See my feedback" })).toBeEnabled()
    expect(screen.queryByRole("button", { name: "Save self-assessment" })).not.toBeInTheDocument()
  })

  it("flags the group, focuses the first choice and saves nothing when no choice is made", () => {
    render(<SelfAssessmentForm sessionId="session-1" ready={false} />)

    fireEvent.click(saveButton())

    const group = screen.getByRole("radiogroup", { name: QUESTION })
    expect(screen.getByText("Choose a rating.")).toBeInTheDocument()
    expect(group).toHaveAttribute("aria-invalid", "true")
    expect(group).toHaveAccessibleDescription("Choose a rating.")
    expect(choice(1)).toHaveFocus()
    expect(choice(1)).toHaveAccessibleDescription("Not well Choose a rating.")
    expect(choice(1)).toHaveAttribute("aria-checked", "false")
    expect(mockSubmitSelfAssessment).not.toHaveBeenCalled()

    fireEvent.click(choice(2))
    expect(screen.queryByText("Choose a rating.")).not.toBeInTheDocument()
    expect(group).not.toHaveAttribute("aria-invalid")
    expect(choice(1)).toHaveAccessibleDescription("Not well")
  })

  it("disables the button while saving, saves once, and refreshes the page on success", async () => {
    let resolveSave: (value: unknown) => void = () => {}
    mockSubmitSelfAssessment.mockReturnValue(new Promise((resolve) => (resolveSave = resolve)))
    render(<SelfAssessmentForm sessionId="session-7" ready={false} />)

    fireEvent.click(choice(4))
    fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), {
      target: { value: "  I ran out of time.  " },
    })
    fireEvent.click(saveButton())
    fireEvent.click(saveButton())

    expect(saveButton()).toBeDisabled()
    expect(saveButton()).toHaveAttribute("aria-busy", "true")
    expect(mockSubmitSelfAssessment).toHaveBeenCalledOnce()
    expect(mockSubmitSelfAssessment).toHaveBeenCalledWith("session-7", { rating: 4, comment: "I ran out of time." })
    expect(mockRefresh).not.toHaveBeenCalled()

    await act(async () => resolveSave({ ok: true, status: SAVED_STATUS, error: null }))

    expect(mockRefresh).toHaveBeenCalledOnce()
    // The refreshed page replaces the form; until then nothing can save twice.
    expect(saveButton()).toBeDisabled()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("sends a blank comment as null", async () => {
    mockSubmitSelfAssessment.mockResolvedValue({ ok: true, status: SAVED_STATUS, error: null })
    render(<SelfAssessmentForm sessionId="session-1" ready />)

    fireEvent.click(choice(1))
    fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), { target: { value: "   " } })
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "See my feedback" })))

    expect(mockSubmitSelfAssessment).toHaveBeenCalledWith("session-1", { rating: 1, comment: null })
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("shows the action's error after a failed save and lets the participant try again", async () => {
    mockSubmitSelfAssessment.mockResolvedValueOnce({
      ok: false,
      status: null,
      error: "Self-assessment could not be saved. Request ID: req-1.",
    })
    render(<SelfAssessmentForm sessionId="session-1" ready={false} />)

    fireEvent.click(choice(3))
    await act(async () => fireEvent.click(saveButton()))

    expect(screen.getByRole("alert")).toHaveTextContent("Self-assessment could not be saved. Request ID: req-1.")
    expect(saveButton()).toBeEnabled()
    expect(saveButton()).not.toHaveAttribute("aria-busy")
    expect(choice(3)).toHaveAttribute("aria-checked", "true")
    expect(mockRefresh).not.toHaveBeenCalled()

    mockSubmitSelfAssessment.mockResolvedValueOnce({ ok: true, status: SAVED_STATUS, error: null })
    await act(async () => fireEvent.click(saveButton()))

    expect(mockSubmitSelfAssessment).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("shows the retry line when the action itself rejects", async () => {
    mockSubmitSelfAssessment.mockRejectedValue(new Error("network down"))
    render(<SelfAssessmentForm sessionId="session-1" ready={false} />)

    fireEvent.click(choice(5))
    await act(async () => fireEvent.click(saveButton()))

    expect(screen.getByRole("alert")).toHaveTextContent("Your response couldn’t be saved. Try again.")
    expect(saveButton()).toBeEnabled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })
})
