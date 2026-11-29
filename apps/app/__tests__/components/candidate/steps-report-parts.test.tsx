/**
 * The steps_v1 report parts in steps-report.tsx (spec §6, owner mock
 * feedback-chat-design.html). Reading-order snapshots check arm 1 and arm 3
 * Task 1 against the mock's copy and order; steps-report.test.tsx holds the
 * arm 2 Task 1 and Task 2 snapshots. The other tests cover the bonus variants,
 * the arm 1 score box without the bonus, the card-check error state, the
 * top-tip mark, line order, the empty did-well line, the Task 2 Adaptive
 * Flexibility gloss, and the Task 2 comparison chart.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery } from "../../render-with-query"
import { readingOrder } from "../../reading-order"
import {
  STEPS_AF_ARM1_DEFINITION,
  STEPS_AF_DEFINITION,
  STEPS_TOP_TIP,
  stepsArm1ReflectionStatus,
  stepsTask1Snapshot,
  stepsTask2Snapshot,
} from "../../fixtures/steps-debriefs"

const { mockLaunchNextAttempt, mockSubmitReaction, mockSubmitReflection, mockPush, mockRefresh } = vi.hoisted(() => ({
  mockLaunchNextAttempt: vi.fn(),
  mockSubmitReaction: vi.fn(),
  mockSubmitReflection: vi.fn(),
  mockPush: vi.fn(),
  mockRefresh: vi.fn(),
}))

vi.mock("next/navigation", () => {
  const router = { push: mockPush, refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: mockLaunchNextAttempt,
  submitFeedbackReactionAction: mockSubmitReaction,
  submitSelfReflectionAction: mockSubmitReflection,
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"

const KEEP_REMINDER =
  "Reminder: You are eligible to earn a $2 bonus if you keep your overall score of 5 on the second task. Take this opportunity to think about how to achieve this."

const SECTIONS = stepsTask1Snapshot("ai_feedback").debrief!.fluency_sections

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

describe("steps_v1 report parts", () => {
  beforeEach(() => {
    mockLaunchNextAttempt.mockReset()
    mockSubmitReaction.mockReset()
    mockSubmitReflection.mockReset()
    mockPush.mockReset()
    mockRefresh.mockReset()
    window.sessionStorage.clear()
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ available: true, opened: false, messages: [] })),
    )
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("renders arm 1 Task 1 as the mock: score box, definitions card, reflection", () => {
    const { container } = render(
      <SessionReflectionView snapshot={{ state: "ready", status: stepsArm1ReflectionStatus(), error: null }} timeLimitMinutes={30} />,
    )
    expect(readingOrder(container)).toMatchInlineSnapshot(`
      [
        "AI FLUENCY ASSESSMENT · TASK 1",
        "Reflect on Task 1",
        "Task 1 is done. Before Task 2, take a moment on how you worked with the AI assistant: what went well, and what you’d do differently.",
        "3 /5 overall",
        "Delegation · Description · Discernment · Diligence",
        "Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.",
        "If you like, you can use these AI fluency dimensions in your reflection below.",
        "Delegation",
        "Choosing what to ask AI to do",
        "Description",
        "Giving clear instructions and context",
        "Discernment",
        "Judging the AI’s responses critically",
        "Diligence",
        "Verifying and improving the work",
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
    // Plain definition rows: no definition controls on the steps page.
    expect(screen.queryByRole("button", { name: /measures$/ })).toBeNull()
  })

  it("shows arm 1 the score box without the reminder when the run pays no bonus, after the score is ready", () => {
    const { rerender } = render(
      <SessionReflectionView
        snapshot={{
          state: "ready",
          status: stepsArm1ReflectionStatus({ improvement_bonus: false, score_state: "pending", overall_score_out_of_5: null }),
          error: null,
        }}
      />,
    )
    expect(screen.getByRole("heading", { name: "Preparing your overall score" })).toBeInTheDocument()

    rerender(
      <SessionReflectionView
        snapshot={{ state: "ready", status: stepsArm1ReflectionStatus({ improvement_bonus: false }), error: null }}
      />,
    )
    expect(screen.getByText("/5 overall").parentElement).toHaveTextContent("3/5 overall")
    expect(screen.queryByText(/Reminder:/)).toBeNull()
  })

  it("renders arm 3 Task 1 as the mock: a talk row on each card, and the drawer open on load", async () => {
    const { container } = renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat")} timeLimitMinutes={30} />)
    await waitFor(() => expect(screen.queryByText("Loading the chat")).toBeNull())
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
        "Let’s talk about this",
        "Description",
        "Giving clear instructions and context",
        "4/5",
        "What you did well",
        "You told the AI who reads the email.",
        "“Priya reads this on her phone between site visits.”",
        "The draft opened with the delivery date.",
        "Let’s talk about this",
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
        "Let’s talk about this",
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
        "Let’s talk about this",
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
        "Chat about your feedback",
        "What can I try to score better next time?",
        "Why did I lose points on Discernment?",
        "Help me understand this feedback",
      ]
    `)
  })

  it.each(["ai_feedback_chat"] as const)(
    "gives arm %s the Adaptive Flexibility card and no chat on the Task 2 report",
    (feedbackCondition) => {
      render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot(feedbackCondition)} />)
      expect(screen.getByText("Your level rose in 3 of 4 dimensions since Task 1.")).toBeInTheDocument()
      expect(screen.getAllByTestId("dimension-chip")).toHaveLength(4)
      expect(screen.queryByText("Top tip to try")).toBeNull()
      expect(screen.getByText(STEPS_TOP_TIP)).toBeInTheDocument()
      expect(screen.queryByRole("button", { name: /^Let’s talk about this/ })).toBeNull()
      expect(screen.queryByRole("complementary", { name: "Chat about your feedback" })).toBeNull()
    },
  )

  it("shows the keep reminder when the backend says keep, on the feedback and control pages", () => {
    const { unmount } = render(
      <SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { bonus_reminder_variant: "keep" })} />,
    )
    expect(screen.getByTestId("report-overview")).toHaveTextContent(KEEP_REMINDER)
    unmount()

    render(
      <SessionReflectionView
        snapshot={{
          state: "ready",
          status: stepsArm1ReflectionStatus({ overall_score_out_of_5: 5, bonus_reminder_variant: "keep" }),
          error: null,
        }}
      />,
    )
    expect(screen.getByText(/keep your overall score of 5/)).toBeInTheDocument()
    expect(screen.queryByText(/improve your overall score/)).toBeNull()
  })

  it("shows an explicit error and no card text when the card check failed", () => {
    const { container } = render(
      <SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { card_check: { status: "failed" } })} />,
    )
    expect(screen.getByRole("alert")).toHaveTextContent("Your written feedback couldn’t be prepared.")
    expect(screen.queryByRole("heading", { name: "What you did well" })).toBeNull()
    expect(screen.queryByRole("heading", { name: "Ways to improve" })).toBeNull()
    expect(container).not.toHaveTextContent("Top tip to try")
    // The levels stand.
    expect(screen.getAllByTestId("dimension-chip").map((chip) => chip.textContent)).toEqual(["3/5", "4/5", "2/5", "3/5"])
  })

  it("marks the top tip once even when two lines carry the flag", () => {
    const sections = SECTIONS.map((section) =>
      section.key === "delegation"
        ? { ...section, improve: section.improve.map((item) => ({ ...item, is_top_tip: true })) }
        : section,
    )
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { fluency_sections: sections })} />)
    const marked = screen
      .getAllByText("Top tip to try")
      .filter((node) => node.closest("[id^='report-section-']") !== null)
    expect(marked).toHaveLength(1)
    expect(marked[0].closest("[id^='report-section-']")).toHaveAttribute("id", "report-section-delegation")
  })

  it.each([
    ["ai_feedback", STEPS_AF_DEFINITION],
    ["self_reflection", STEPS_AF_ARM1_DEFINITION],
  ] as const)("reveals arm %s's Adaptive Flexibility definition from the payload in the gloss", async (feedbackCondition, definition) => {
    const user = userEvent.setup()
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot(feedbackCondition)} />)
    expect(screen.queryByText(definition)).toBeNull()
    await user.hover(screen.getByRole("button", { name: "What Adaptive Flexibility measures" }))
    expect(await screen.findByText(definition, {}, { timeout: 2000 })).toBeInTheDocument()
  })

  // The backend sends Task 1 levels on Task 2 sections only.
  it.each([
    ["ai_feedback", "Change after feedback"],
    ["self_reflection", "Change between tasks"],
  ] as const)("shows arm %s the Task 1 and Task 2 comparison chart on the Task 2 report", (feedbackCondition, heading) => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask2Snapshot(feedbackCondition)} />)
    const chart = screen.getByRole("region", { name: heading })
    expect(within(chart).getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
      "Delegation3 out of 54 out of 5",
      "Description4 out of 54 out of 5",
      "Discernment2 out of 53 out of 5",
      "Diligence3 out of 54 out of 5",
    ])
  })

  it("shows no comparison chart on the Task 1 report", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback")} />)
    expect(screen.queryByRole("region", { name: /^Change / })).toBeNull()
    expect(screen.queryByRole("group", { name: "Highlight attempt" })).toBeNull()
  })

  it("renders arm 2 Task 1 with no improve lines: did-well lists only and no top tip", () => {
    const sections = SECTIONS.map((section) => ({ ...section, improve: [] }))
    const { container } = render(
      <SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { fluency_sections: sections, top_tip: null })} />,
    )
    expect(readingOrder(screen.getByTestId("report-overview"))).toMatchInlineSnapshot(`
      [
        "3 /5 overall",
        "Delegation · Description · Discernment · Diligence",
        "Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.",
      ]
    `)
    expect(screen.queryByRole("heading", { name: "Ways to improve" })).toBeNull()
    expect(container).not.toHaveTextContent("Top tip to try")
    expect(screen.getAllByRole("heading", { name: "What you did well", level: 3 })).toHaveLength(4)
  })

  it("keeps the did-well column with one plain line when a dimension has improve lines and no did-well lines", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback")} />)
    const card = document.getElementById("report-section-discernment") as HTMLElement
    const didWell = within(card).getByRole("heading", { name: "What you did well", level: 3 }).parentElement as HTMLElement
    expect(readingOrder(didWell)).toEqual(["What you did well", "Not observed in this task"])
    expect(within(didWell).queryByRole("list")).toBeNull()
    expect(within(card).getByRole("heading", { name: "Ways to improve", level: 3 })).toBeInTheDocument()
    expect(didWell.parentElement).toHaveClass("sm:grid-cols-2")
  })

  it("shows the line, its quote, why and message in order, and an action tip without a message", () => {
    const sections = SECTIONS.map((section) =>
      section.key === "delegation"
        ? {
            ...section,
            improve: [
              {
                ...section.improve[0],
                line: "Make each later prompt say what you want.",
                quote: "fix it",
                why: "The AI guessed what to change.",
                try_message: "Shorten the email to 120 words and keep the total.",
              },
            ],
          }
        : section.key === "diligence"
          ? { ...section, improve: [{ ...section.improve[0], try_message: null }] }
          : section,
    )
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { fluency_sections: sections })} />)

    const delegation = document.getElementById("report-section-delegation") as HTMLElement
    const improve = within(delegation).getByRole("heading", { name: "Ways to improve" }).parentElement as HTMLElement
    expect(readingOrder(improve)).toEqual([
      "Ways to improve",
      "Make each later prompt say what you want.",
      "“fix it”",
      "The AI guessed what to change.",
      "“Shorten the email to 120 words and keep the total.”",
    ])

    const diligence = document.getElementById("report-section-diligence") as HTMLElement
    const actionTip = within(diligence).getByRole("heading", { name: "Ways to improve" }).parentElement as HTMLElement
    expect(readingOrder(actionTip)).toEqual([
      "Ways to improve",
      "Top tip to try Open the order sheet after the AI’s last change.",
      "The last change moved the delivery to Tuesday.",
    ])
  })

  // A quote is the participant's own chat text, so it wraps as the chat does
  // (DESIGN.md § Conversation and composer): a long link breaks inside itself
  // and stays inside the card. jsdom has no layout, so the test pins the class.
  it("wraps a long link in a line's quote and message inside the card", () => {
    const link = "https://docs.example.com/spreadsheets/d/1aB2cD3eF4gH5iJ6kL7mN8oP9qR0sT1uV2wX3yZ4aB5cD6eF7gH8iJ9kL0mN1oP2qR3sT4uV5wX6/edit#gid=0123456789"
    const sections = SECTIONS.map((section) =>
      section.key === "delegation"
        ? { ...section, improve: [{ ...section.improve[0], quote: `read ${link}`, try_message: `Use ${link} as the source.` }] }
        : section,
    )
    render(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", { fluency_sections: sections })} />)

    expect(screen.getByText(`“read ${link}”`).closest(".wrap-anywhere")).not.toBeNull()
    expect(screen.getByText(`“Use ${link} as the source.”`).closest(".wrap-anywhere")).not.toBeNull()
  })

  it("shows the backend's shown overall, not a rounding of the exact value", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={stepsTask1Snapshot("ai_feedback", { overall_score: 0.62, overall_score_out_of_5: 4 })}
      />,
    )
    expect(screen.getByTestId("report-overview")).toHaveTextContent("4/5 overall")
  })
})
