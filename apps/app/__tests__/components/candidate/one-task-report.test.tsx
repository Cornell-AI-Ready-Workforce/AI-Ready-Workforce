/**
 * The report on a one-task session (attempt_role "single"): the header names no
 * task (L568), and in the ai_feedback_chat arm the chat opens beside the report
 * until the usefulness Submit, which shows the end screen (L574, L576).
 * session-feedback-view.test.tsx and feedback-chat.test.tsx are at their size
 * baselines, so these cases live here.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery } from "../../render-with-query"
import { stepsTask1Snapshot } from "../../fixtures/steps-debriefs"
import type { AssessmentDebrief } from "@/lib/aiw/types"

const { mockSubmitReaction, mockRefresh } = vi.hoisted(() => ({ mockSubmitReaction: vi.fn(), mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: mockSubmitReaction,
  submitSelfReflectionAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"

const SINGLE: Partial<AssessmentDebrief> = {
  attempt_role: "single",
  attempt_index: null,
  next_attempt_start_url: null,
  next_attempt_label: null,
}
const ONE_TASK_PROMPT = "What can I do better next time I work with AI?"

function chatWindow(): HTMLElement | null {
  return screen.queryByRole("complementary", { name: "Chat about your feedback" })
}

beforeEach(() => {
  mockSubmitReaction.mockReset()
  mockRefresh.mockReset()
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      new Response(
        JSON.stringify({ available: true, opened: false, messages: [], suggestion_chips: [], candidate_message_count: 0, candidate_message_limit: 40 }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    ),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("one-task report", () => {
  it("names no task in the header and shows no chat in the ai_feedback arm", () => {
    renderWithQuery(<SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback", SINGLE)} />)

    expect(screen.getByText("AI FLUENCY ASSESSMENT")).toBeInTheDocument()
    expect(screen.queryByText(/AI FLUENCY ASSESSMENT · TASK/)).toBeNull()
    expect(chatWindow()).toBeNull()
    expect(screen.getByText("How useful was the feedback on this page?")).toBeInTheDocument()
  })

  it("opens the chat beside the report until Submit, then shows the end screen", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockResolvedValue({ ok: true })
    const { rerender } = renderWithQuery(
      <SessionFeedbackView sessionId="session-1" snapshot={stepsTask1Snapshot("ai_feedback_chat", SINGLE)} />,
    )

    expect(screen.getByText("AI FLUENCY ASSESSMENT")).toBeInTheDocument()
    const chat = chatWindow()
    if (!chat) throw new Error("no feedback chat")
    await waitFor(() => expect(within(chat).queryByText("Loading the chat")).toBeNull())
    expect(within(chat).getAllByRole("button").map((button) => button.textContent).filter(Boolean)).toEqual([
      ONE_TASK_PROMPT,
      "Why did I lose points on Discernment?",
      "Help me understand this feedback",
    ])
    expect(screen.queryByRole("button", { name: /hide|close/i })).toBeNull()
    expect(screen.getAllByRole("button", { name: /^Let’s talk about this: / })).toHaveLength(4)
    expect(screen.queryByRole("button", { name: /begin task 2/i })).toBeNull()

    await user.click(screen.getByRole("button", { name: "Very" }))
    await user.click(screen.getByRole("button", { name: "Submit" }))
    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "very")
    expect(mockRefresh).toHaveBeenCalled()
    expect(chatWindow()).toBeNull()
    expect(screen.queryByRole("button", { name: /^Let’s talk about this/ })).toBeNull()

    // The refreshed debrief: the backend closed the chat and minted the code.
    rerender(
      <SessionFeedbackView
        sessionId="session-1"
        snapshot={stepsTask1Snapshot("ai_feedback_chat", {
          ...SINGLE,
          feedback_reaction_recorded: true,
          feedback_chat: { available: false, opened: true },
          completion_code: "K7QM4P",
        })}
      />,
    )
    expect(chatWindow()).toBeNull()
    expect(screen.getByRole("heading", { name: "You’re all set" })).toBeInTheDocument()
    expect(screen.getByLabelText("Completion code")).toHaveTextContent("K7QM4P")
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull()
  })
})
