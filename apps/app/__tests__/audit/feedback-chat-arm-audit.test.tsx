/**
 * The ai_feedback_chat arm: the submitted footer. The narrow-screen drawer
 * scroll is in __tests__/components/candidate/feedback-chat.test.tsx.
 */
import { describe, expect, it } from "vitest"
import { render, screen } from "@testing-library/react"

import { SubmittedSessionFooter } from "@/components/candidate/cowork/submit-deliverables"

describe("chat arm submitted footer", () => {
  it("routes the submitted footer of the chat arm to the feedback report", () => {
    render(<SubmittedSessionFooter sessionId="s-1" feedbackCondition="ai_feedback_chat" />)
    expect(screen.getByRole("link", { name: "View your feedback" })).toHaveAttribute("href", "/session/s-1/feedback")
  })
})
