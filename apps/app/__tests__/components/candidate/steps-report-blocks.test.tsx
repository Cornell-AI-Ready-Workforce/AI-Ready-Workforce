import { afterEach, describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

import { stepsArm1ReflectionStatus, stepsTask1Snapshot } from "../../fixtures/steps-debriefs"

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: vi.fn() }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"

const cardOf = (node: HTMLElement) => node.closest("[data-slot='card']")

function feedbackPage(bonus: boolean) {
  render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { improvement_bonus: bonus })} />)
}

function reflectionPage(bonus: boolean) {
  render(<SessionReflectionView snapshot={{ state: "ready", status: stepsArm1ReflectionStatus({ improvement_bonus: bonus }), error: null }} />)
}

// L787: only a study run that pays a bonus shows the reminder, so it is a block
// of its own and the score box is the same with and without it.
describe("bonus reminder block", () => {
  afterEach(() => {
    window.sessionStorage.clear()
  })

  it.each([
    ["the feedback report", feedbackPage],
    ["the reflection page", reflectionPage],
  ])("stands apart from the score box on %s", (_page, show) => {
    show(true)
    const reminderCard = cardOf(screen.getByText(/^Reminder: You are eligible/))
    const scoreCard = cardOf(screen.getByText("/5 overall"))
    expect(reminderCard).not.toBeNull()
    expect(reminderCard).not.toBe(scoreCard)
    expect(scoreCard?.nextElementSibling).toBe(reminderCard)
  })

  it.each([
    ["the feedback report", feedbackPage],
    ["the reflection page", reflectionPage],
  ])("is absent from %s when the run pays no bonus, and the score box stays", (_page, show) => {
    show(false)
    expect(screen.queryByText(/^Reminder:/)).toBeNull()
    expect(cardOf(screen.getByText("/5 overall"))).toHaveTextContent("3/5 overallDelegation · Description · Discernment · Diligence")
  })
})

describe("dimension level", () => {
  // The chip states the level; the five steps repeat it for the eye only.
  it("draws each chip's level as five steps that screen readers skip", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback")} />)
    const drawn = screen.getAllByTestId("dimension-chip").map((chip) => {
      const steps = chip.previousElementSibling as HTMLElement
      expect(steps).toHaveAttribute("aria-hidden", "true")
      return [chip.textContent, steps.children.length, steps.querySelectorAll(".bg-\\[var\\(--color-accent\\)\\]").length]
    })
    expect(drawn).toEqual([["3/5", 5, 3], ["4/5", 5, 4], ["2/5", 5, 2], ["3/5", 5, 3]])
  })

  it("draws no steps for a dimension without a level", () => {
    const sections = stepsTask1Snapshot("ai_feedback").debrief!.fluency_sections.map((section) =>
      section.key === "delegation" ? { ...section, score: null, score_out_of_5: null } : section,
    )
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { fluency_sections: sections })} />)
    const card = document.getElementById("report-section-delegation") as HTMLElement
    expect(card.querySelector("[data-testid='dimension-chip']")).toBeNull()
    expect(screen.getAllByTestId("dimension-chip")).toHaveLength(3)
  })
})
