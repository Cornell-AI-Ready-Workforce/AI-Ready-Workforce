/**
 * SessionFeedbackView wait card past 20 minutes. One scoring attempt can run
 * 30 minutes on the server, so the page keeps polling until the 35 minute cap.
 * The mocks and snapshots repeat a small part of session-feedback-view.test.tsx
 * on purpose: that file is at its size baseline and its helpers are private.
 */

import { act } from "react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

const { mockRefresh } = vi.hoisted(() => ({ mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"

const PENDING: AssessmentDebriefSnapshot = {
  state: "pending",
  selfAssessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
  debrief: null,
  participantId: null,
  organizationId: null,
  error: "Live feedback is still being prepared.",
  scoringStage: "evaluating",
}

function section(key: string, label: string) {
  return {
    key,
    label,
    definition: `What ${label} measures.`,
    subtitle: `${label} gloss`,
    score: 0.8,
    score_out_of_5: 4,
    did_well: [],
    improve: [],
  }
}

const READY: AssessmentDebriefSnapshot = {
  selfAssessment: null,
  state: "ready",
  participantId: "candidate-1",
  organizationId: "org-1",
  error: null,
  debrief: {
    session_id: "session-1",
    feedback_condition: "ai_feedback",
    improvement_bonus: false,
    self_reflection_recorded: true,
    self_reflection_dimensions: [],
    self_reflection: null,
    overall_score: 0.8,
    overall_score_out_of_5: 4,
    run_id: "run-1",
    attempt_group_id: null,
    attempt_index: null,
    attempt_role: "single",
    source_session_id: null,
    source_pack_variant: null,
    participant_id: "participant-1",
    participant_email: "candidate@example.test",
    fluency_sections: [
      section("delegation", "Delegation"),
      section("description", "Description"),
      section("discernment", "Discernment"),
      section("diligence", "Diligence"),
    ],
    internal_report_path: null,
    next_attempt_start_url: null,
    next_attempt_label: null,
  },
}

// Issue #433: a poll tick refreshes after its conditional read resolves.
async function advancePolls(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms))
}

beforeEach(() => {
  mockRefresh.mockReset()
  window.sessionStorage.clear()
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })))
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it("keeps polling at 21 min and shows a report that is ready at 25 min without a click", async () => {
  vi.useFakeTimers()
  const { rerender } = render(<SessionFeedbackView sessionId="session-1" snapshot={PENDING} />)

  await advancePolls(21 * 60 * 1000)
  expect(screen.queryByText(/longer than expected/)).not.toBeInTheDocument()
  expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
  const callsAt21Minutes = mockRefresh.mock.calls.length
  await advancePolls(4 * 60 * 1000)
  expect(mockRefresh.mock.calls.length).toBeGreaterThan(callsAt21Minutes)

  rerender(<SessionFeedbackView sessionId="session-1" snapshot={READY} />)
  expect(screen.getByTestId("report-overview")).toBeInTheDocument()
  expect(screen.queryByTestId("scoring-step-live")).not.toBeInTheDocument()
  expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument()
})
