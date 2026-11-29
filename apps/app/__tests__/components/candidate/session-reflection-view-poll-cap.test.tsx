/**
 * SessionReflectionView wait card past 20 minutes. One scoring attempt can run
 * 30 minutes on the server, so the page keeps polling until the 35 minute cap.
 * The mocks and status repeat a small part of session-reflection-view.test.tsx
 * on purpose: that file is at its size baseline and its helpers are private.
 */

import { act } from "react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"

const { mockRefresh } = vi.hoisted(() => ({ mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import type { SelfReflectionSnapshot } from "@/actions/assessment-runs"
import type { SelfReflectionStatus } from "@/lib/aiw/types"

function snapshot(overrides: Partial<SelfReflectionStatus>): SelfReflectionSnapshot {
  const status: SelfReflectionStatus = {
    self_assessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    session_id: "session-1",
    attempt_index: 1,
    feedback_condition: "self_reflection",
    improvement_bonus: true,
    overall_score_out_of_5: null,
    score_state: "pending",
    score_stage: "evaluating",
    score_error_detail: null,
    recorded: false,
    recorded_at: null,
    reflection: null,
    feedback_reaction_recorded: false,
    dimensions: [{ key: "delegation", label: "Delegation", subtitle: "Choosing what to ask AI to do", definition: "Deciding what the AI should handle." }],
    next_attempt_start_url: "/assessment/start?token=task-2-token",
    next_attempt_label: "Start Task 2",
    ...overrides,
  }
  return { state: "ready", status, error: null }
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
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it("keeps polling at 21 min and shows a score that is ready at 25 min without a click", async () => {
  vi.useFakeTimers()
  const { rerender } = render(<SessionReflectionView snapshot={snapshot({})} />)

  await advancePolls(21 * 60 * 1000)
  expect(screen.queryByText("Your score is taking longer than expected to prepare.")).not.toBeInTheDocument()
  expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
  const callsAt21Minutes = mockRefresh.mock.calls.length
  await advancePolls(4 * 60 * 1000)
  expect(mockRefresh.mock.calls.length).toBeGreaterThan(callsAt21Minutes)

  rerender(<SessionReflectionView snapshot={snapshot({ score_state: "ready", score_stage: null, overall_score_out_of_5: 4 })} />)
  expect(screen.queryByRole("status")).not.toBeInTheDocument()
  expect(screen.getByText("/5 overall")).toBeInTheDocument()
  expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument()
})
