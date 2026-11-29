/**
 * FeedbackUsefulnessQuestion — the required five-point usefulness question both
 * arms show under the reflection boxes (owner decisions 2026-09-08). Covers the
 * exact question text, the five options in their stored order, single selection,
 * and the required behaviour that a second press on the chosen option keeps it.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import {
  FEEDBACK_USEFULNESS_QUESTION,
  TERMINAL_FEEDBACK_USEFULNESS_QUESTION,
  FeedbackUsefulnessQuestion,
} from "@/components/candidate/feedback-usefulness-question"

afterEach(() => {
  cleanup()
})

describe("FeedbackUsefulnessQuestion", () => {
  it("renders the terminal wording when asked to", () => {
    render(
      <FeedbackUsefulnessQuestion
        value={null}
        onValueChange={vi.fn()}
        question={TERMINAL_FEEDBACK_USEFULNESS_QUESTION}
      />,
    )
    expect(screen.getByText("How useful was the feedback on this page?")).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "How useful was the feedback on this page?" })).toBeInTheDocument()
  })

  it("renders the question and the five options in order", () => {
    render(<FeedbackUsefulnessQuestion value={null} onValueChange={vi.fn()} />)

    expect(screen.getByText(FEEDBACK_USEFULNESS_QUESTION)).toBeInTheDocument()
    expect(FEEDBACK_USEFULNESS_QUESTION).toBe(
      "How useful was the feedback and reflection activity on this page?",
    )
    expect(TERMINAL_FEEDBACK_USEFULNESS_QUESTION).toBe("How useful was the feedback on this page?")
    expect(screen.getAllByRole("button").map((option) => option.textContent)).toEqual([
      "Not at all",
      "Slightly",
      "Moderately",
      "Very",
      "Extremely",
    ])
    for (const option of screen.getAllByRole("button")) {
      expect(option).toHaveAttribute("aria-pressed", "false")
    }
  })

  it("reports the stored value for each option", async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    const { rerender } = render(
      <FeedbackUsefulnessQuestion value={null} onValueChange={onValueChange} />,
    )

    for (const [label, stored] of [
      ["Not at all", "not_at_all"],
      ["Slightly", "slightly"],
      ["Moderately", "moderately"],
      ["Very", "very"],
      ["Extremely", "extremely"],
    ] as const) {
      onValueChange.mockClear()
      rerender(<FeedbackUsefulnessQuestion value={null} onValueChange={onValueChange} />)
      await user.click(screen.getByRole("button", { name: label }))
      expect(onValueChange).toHaveBeenCalledWith(stored)
    }
  })

  it("marks only the chosen option, and a second press on it never clears the answer", async () => {
    const user = userEvent.setup()
    const onValueChange = vi.fn()
    render(<FeedbackUsefulnessQuestion value="very" onValueChange={onValueChange} />)

    expect(screen.getByRole("button", { name: "Very" })).toHaveAttribute("aria-pressed", "true")
    for (const label of ["Not at all", "Slightly", "Moderately", "Extremely"]) {
      expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "false")
    }

    // The answer is required: unpressing the chosen option must not report an
    // empty selection back to the parent.
    await user.click(screen.getByRole("button", { name: "Very" }))
    expect(onValueChange).not.toHaveBeenCalled()
  })
})
