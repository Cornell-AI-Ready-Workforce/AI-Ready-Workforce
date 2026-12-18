/**
 * steps_v1 (AI Fluency Scorer) reports: the card frame with an "N/5" chip (L502), the LIVE score box and Task 1 reminder
 * (L501, L507), no bonus line on Task 2 (L506), the Adaptive Flexibility card
 * with the change line, each dimension's level change and the backend's
 * sentence on the steps that went from no to yes (L505, L533), and the chat
 * drawer in arm 3 (L532).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"

import { readingOrder } from "../../reading-order"
import { renderWithQuery } from "../../render-with-query"
import {
  STEPS_AF_NAMES,
  STEPS_LINE,
  stepsArm1ReflectionStatus,
  stepsOneSkillSnapshot,
  stepsTask1Snapshot,
  stepsTask2Snapshot,
} from "../../fixtures/steps-debriefs"

const { mockPush, mockRefresh } = vi.hoisted(() => ({ mockPush: vi.fn(), mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: mockPush, refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"

const LEVEL_CHANGES = "Delegation 3 → 4 · Description 4 → 4 · Discernment 2 → 3 · Diligence 3 → 4"

describe("steps_v1 report", () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ available: true, opened: false, messages: [] }), {
        headers: { "Content-Type": "application/json" },
      })),
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("renders arm 2 Task 1 in the LIVE card frame: N/5 chips, the top tip alone, no Deliverable Quality", () => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback")} timeLimitMinutes={30} />)
    expect(readingOrder(container)).toMatchInlineSnapshot(`
      [
        "AI FLUENCY ASSESSMENT · TASK 1",
        "How you worked with AI",
        "3 /5 overall",
        "Delegation · Description · Discernment · Diligence",
        "Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.",
        "Top tip to try",
        "Open the order sheet after the AI’s last change.",
        "Overview",
        "Delegation",
        "Description",
        "Discernment",
        "Diligence",
        "Reflect",
        "How you worked",
        "Delegation",
        "Choosing what to ask AI to do",
        "3/5",
        "What you did well",
        "You picked the supplier yourself and told the AI why.",
        "“Go with Quillhaven Freight Co. They ship on Mondays.”",
        "The order email names your pick and your reason.",
        "Ways to improve",
        "Ask the AI to check the order sheet before you send it.",
        "The sheet went out with no check.",
        "“Check the order sheet against the price list and list what differs.”",
        "Description",
        "Giving clear instructions and context",
        "4/5",
        "What you did well",
        "You told the AI who reads the email.",
        "“Priya reads this on her phone between site visits.”",
        "The draft opened with the delivery date.",
        "Discernment",
        "Judging the AI’s responses critically",
        "2/5",
        "What you did well",
        "Not observed in this task",
        "Ways to improve",
        "Follow up on the pallet count: get it fixed, or keep it and say why.",
        "“ok”",
        "The final sheet still lists 14 pallets.",
        "“Fix the pallet count in the order sheet, or tell me why 14 is right.”",
        "Diligence",
        "Verifying and improving the work",
        "3/5",
        "What you did well",
        "You checked the unit price against the price list.",
        "“Is $3.40 the price on the list?”",
        "The AI corrected it to $3.10.",
        "Ways to improve",
        "Top tip to try Open the order sheet after the AI’s last change.",
        "The last change moved the delivery to Tuesday.",
        "“Show me the final order sheet in full.”",
        "Reflect on Task 1",
        "Task 1 is done. Before Task 2, take a moment on how you worked with the AI assistant: what went well, and what you’d do differently.",
        "What you did well",
        "0 / 100 characters minimum",
        "What to improve next",
        "0 / 100 characters minimum",
        "How useful was the feedback and reflection activity on this page?",
        "Not at all",
        "Slightly",
        "Moderately",
        "Very",
        "Extremely",
        "Next: a second task. New scenario, same 30 minutes. The clock starts when you begin.",
        "Begin Task 2",
      ]
    `)
    expect(screen.getAllByTestId("dimension-chip").map((chip) => chip.textContent)).toEqual(["3/5", "4/5", "2/5", "3/5"])
  })

  it("renders the Task 2 report with the change line, level changes and steps line, no level word and no bonus line", () => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot("ai_feedback")} />)
    expect(readingOrder(container)).toMatchInlineSnapshot(`
      [
        "AI FLUENCY ASSESSMENT · TASK 2",
        "How you worked with AI",
        "4 /5 overall",
        "Delegation · Description · Discernment · Diligence",
        "Change after feedback",
        "Task 1",
        "Task 2",
        "Both",
        "Overview",
        "Delegation",
        "Description",
        "Discernment",
        "Diligence",
        "Adaptive Flexibility",
        "How you worked",
        "Delegation",
        "Choosing what to ask AI to do",
        "4/5",
        "What you did well",
        "You picked the supplier yourself and told the AI why.",
        "“Go with Quillhaven Freight Co. They ship on Mondays.”",
        "The order email names your pick and your reason.",
        "Ways to improve",
        "Ask the AI to check the order sheet before you send it.",
        "The sheet went out with no check.",
        "“Check the order sheet against the price list and list what differs.”",
        "Description",
        "Giving clear instructions and context",
        "4/5",
        "What you did well",
        "You told the AI who reads the email.",
        "“Priya reads this on her phone between site visits.”",
        "The draft opened with the delivery date.",
        "Discernment",
        "Judging the AI’s responses critically",
        "3/5",
        "What you did well",
        "Not observed in this task",
        "Ways to improve",
        "Follow up on the pallet count: get it fixed, or keep it and say why.",
        "“ok”",
        "The final sheet still lists 14 pallets.",
        "“Fix the pallet count in the order sheet, or tell me why 14 is right.”",
        "Diligence",
        "Verifying and improving the work",
        "4/5",
        "What you did well",
        "You checked the unit price against the price list.",
        "“Is $3.40 the price on the list?”",
        "The AI corrected it to $3.10.",
        "Ways to improve",
        "Open the order sheet after the AI’s last change.",
        "The last change moved the delivery to Tuesday.",
        "“Show me the final order sheet in full.”",
        "Adaptive Flexibility",
        "Adjusting your approach",
        "Your level rose in 3 of 4 dimensions since Task 1.",
        "Delegation 3 → 4 · Description 4 → 4 · Discernment 2 → 3 · Diligence 3 → 4",
        "In this task you asked whether something the AI said was true or where it came from and checked a key detail against a source. In Task 1 you did neither.",
        "How useful was the feedback on this page?",
        "Not at all",
        "Slightly",
        "Moderately",
        "Very",
        "Extremely",
        "Submit",
      ]
    `)
    const card = document.getElementById("report-section-adaptive_flexibility") as HTMLElement
    expect(Array.from(card.querySelectorAll("p"), (line) => line.textContent)).toEqual([
      "Adjusting your approach",
      "Your level rose in 3 of 4 dimensions since Task 1.",
      LEVEL_CHANGES,
      STEPS_LINE,
    ])
    // The steps' names feed the chat; the card shows only the backend's sentence.
    for (const name of STEPS_AF_NAMES) expect(card).not.toHaveTextContent(name)
    expect(within(card).queryByTestId("adaptive-level-chip")).toBeNull()
    expect(container).not.toHaveTextContent(/bonus|confidence/i)
  })

  it("shows the level changes and steps line under the no-rise line", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot("self_reflection", "Your levels did not rise since Task 1.")} />)
    const card = document.getElementById("report-section-adaptive_flexibility") as HTMLElement
    expect(Array.from(card.querySelectorAll("p"), (line) => line.textContent).slice(1)).toEqual([
      "Your levels did not rise since Task 1.",
      LEVEL_CHANGES,
      STEPS_LINE,
    ])
  })

  it("shows no steps line when no step went from no to yes", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot("ai_feedback", undefined, null)} />)
    const card = document.getElementById("report-section-adaptive_flexibility") as HTMLElement
    expect(Array.from(card.querySelectorAll("p"), (line) => line.textContent).slice(1)).toEqual([
      "Your level rose in 3 of 4 dimensions since Task 1.",
      LEVEL_CHANGES,
    ])
  })

  it("opens the feedback chat in arm 3 on Task 1, with a talk row on each card", async () => {
    renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} timeLimitMinutes={30} />)
    await waitFor(() => expect(screen.queryByText("Loading the chat")).toBeNull())
    expect(screen.getByRole("heading", { name: "Chat about your feedback" })).toBeInTheDocument()
    expect(screen.getAllByText("Let’s talk about this")).toHaveLength(4)
  })

  it("renders a one-skill report as one card with no overall block and no Overview link (L760)", () => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={stepsOneSkillSnapshot()} timeLimitMinutes={30} />)
    const order = readingOrder(container)
    expect(order.slice(0, 4)).toEqual(["AI FLUENCY ASSESSMENT", "How you worked with AI", "Description", "How you worked"])
    expect(screen.getAllByTestId("dimension-chip").map((chip) => chip.textContent)).toEqual(["4/5"])
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual(["Description"])
    expect(screen.queryByText(/overall|Not yet observed|Top tip to try/)).toBeNull()
    expect(screen.queryByRole("link", { name: "Overview" })).toBeNull()
    expect(container).not.toHaveTextContent(/confidence/i)
  })

  it("shows arm 1 the wait card until the overall exists, then the score box and the LIVE reminder", () => {
    const { container, rerender } = render(
      <SessionReflectionView
        snapshot={{ state: "ready", status: stepsArm1ReflectionStatus({ improvement_bonus: false, score_state: "pending", overall_score_out_of_5: null }), error: null }}
      />,
    )
    expect(screen.getByRole("heading", { name: "Preparing your overall score" })).toBeInTheDocument()

    rerender(<SessionReflectionView snapshot={{ state: "ready", status: stepsArm1ReflectionStatus(), error: null }} />)
    expect(screen.getByText("/5 overall").parentElement).toHaveTextContent("3/5 overall")
    expect(readingOrder(container)).toContain(
      "Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.",
    )
  })
})
