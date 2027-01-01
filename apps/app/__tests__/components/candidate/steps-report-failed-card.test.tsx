/**
 * The steps_v1 report when a card's written feedback failed: one failed card
 * shows the error in its body, and a whole-report failure shows it only in the
 * summary box.
 */

import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

import { readingOrder } from "../../reading-order"
import { STEPS_TOP_TIP, stepsTask1Snapshot } from "../../fixtures/steps-debriefs"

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

const SECTIONS = stepsTask1Snapshot("ai_feedback").debrief!.fluency_sections

describe("steps_v1 report failed cards", () => {
  it.each(["ok", "rewritten"] as const)("shows the error in place of both columns on a failed card when the check is %s", (status) => {
    const sections = SECTIONS.map((section) =>
      section.key === "discernment" ? { ...section, did_well: [], improve: [] } : section,
    )
    render(
      <SessionFeedbackView
        sessionId="session-1"
        snapshot={stepsTask1Snapshot("ai_feedback", {
          fluency_sections: sections,
          card_check: { status, failed_dimensions: ["discernment"] },
        })}
      />,
    )
    const card = document.getElementById("report-section-discernment") as HTMLElement
    expect(readingOrder(card)).toEqual([
      "Discernment",
      "Judging the AI’s responses critically",
      "2/5",
      "Your written feedback couldn’t be prepared.",
    ])
    // The other cards and the summary box stay as they are.
    expect(screen.getAllByText("Your written feedback couldn’t be prepared.")).toHaveLength(1)
    expect(screen.getAllByRole("heading", { name: "What you did well", level: 3 })).toHaveLength(3)
    expect(screen.getByTestId("report-overview")).toHaveTextContent(STEPS_TOP_TIP)
  })

  it("keeps the error in the summary box only when every card failed", () => {
    render(
      <SessionFeedbackView
        sessionId="session-1"
        snapshot={stepsTask1Snapshot("ai_feedback", {
          card_check: { status: "failed", failed_dimensions: ["delegation", "description", "discernment", "diligence"] },
        })}
      />,
    )
    expect(screen.getAllByText("Your written feedback couldn’t be prepared.")).toHaveLength(1)
    expect(screen.getByRole("alert")).toHaveTextContent("Your written feedback couldn’t be prepared.")
  })
})
