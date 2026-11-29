/**
 * The surfaces that end the page timings (lib/aiw/page-timings) where the
 * headed E2E does not reach them: the unavailable and retired states, the
 * reflection's score, and the org dashboard. The timing rules themselves are in
 * __tests__/lib/page-timings.test.ts.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"

const timings = vi.hoisted(() => ({
  endPageReady: vi.fn(),
  endResultsTimings: vi.fn(),
  handOffAssessmentResults: vi.fn(),
  noteScoreWait: vi.fn(),
}))
vi.mock("@/lib/aiw/page-timings", () => timings)
vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: vi.fn() }
  return { useRouter: () => router }
})
// The dashboard body is out of scope here; only its loading wrapper commits.
vi.mock("@/components/portal/employer-dashboard", () => ({ EmployerDashboard: () => null }))
vi.mock("@/components/portal/dashboard-from-dto", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  dashboardFromDto: () => ({}),
}))
vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { stepsArm1ReflectionStatus } from "@/__tests__/fixtures/steps-debriefs"
import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import { DashboardUnavailable, OrgDashboard } from "@/components/portal/org-dashboard"
import type { AssessmentDebriefSnapshot, SelfReflectionSnapshot } from "@/actions/assessment-runs"
import type { OrgDashboardResponse } from "@/lib/aiw/types"

const scoringFailed: AssessmentDebriefSnapshot = {
  state: "error",
  debrief: null,
  selfAssessment: null,
  participantId: null,
  organizationId: null,
  error: "Scoring failed.",
}

const reflection = (status = stepsArm1ReflectionStatus()): SelfReflectionSnapshot =>
  ({ state: "ready", status, error: null }) as SelfReflectionSnapshot

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  for (const timing of Object.values(timings)) timing.mockClear()
})

describe("feedback page", () => {
  it("ends the results timings as an error at the unavailable state", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={scoringFailed} />)

    expect(screen.getByText("Scoring failed.")).toBeInTheDocument()
    expect(timings.endResultsTimings).toHaveBeenCalledWith("feedback", "error")
  })

  it("ends the results timings as an error at the retired state (L541-2)", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={{ ...scoringFailed, state: "retired", error: null }} />)

    expect(screen.getByText("Feedback for this session is no longer available.")).toBeInTheDocument()
    expect(timings.endResultsTimings).toHaveBeenCalledWith("feedback", "error")
  })
})

describe("reflection page", () => {
  it.each([
    ["shows the score", stepsArm1ReflectionStatus(), "ok"],
    ["shows a failed score", stepsArm1ReflectionStatus({ score_state: "failed", score_error_detail: "Scoring failed." }), "error"],
  ] as const)("ends the results wait when the reflection %s", (_case, status, outcome) => {
    render(<SessionReflectionView snapshot={reflection(status)} />)

    expect(timings.endResultsTimings).toHaveBeenCalledWith("results", outcome)
  })

  it("ends the results wait as an error when the step is unavailable", () => {
    render(<SessionReflectionView snapshot={{ state: "error", status: null, error: "Unavailable." } as SelfReflectionSnapshot} />)

    expect(timings.endResultsTimings).toHaveBeenCalledWith("results", "error")
  })

  it("ends the results wait as an error when the score is retired (L541-2)", () => {
    render(<SessionReflectionView snapshot={{ state: "retired", status: null, error: null }} />)

    expect(screen.getByText("Feedback for this session is no longer available.")).toBeInTheDocument()
    expect(timings.endResultsTimings).toHaveBeenCalledWith("results", "error")
  })
})

describe("org dashboard", () => {
  it("is ready at the commit with no range or group loading, and an error when unavailable", () => {
    const dto = {} as OrgDashboardResponse
    const { rerender } = render(<DashboardUnavailable message="The dashboard is unavailable." />)
    expect(timings.endPageReady).toHaveBeenCalledWith("organization", "error")

    timings.endPageReady.mockClear()
    rerender(<OrgDashboard dto={dto} loading onGroupChange={() => {}} onRangeChange={() => {}} />)
    expect(timings.endPageReady).not.toHaveBeenCalled()
    rerender(<OrgDashboard dto={dto} loading={false} onGroupChange={() => {}} onRangeChange={() => {}} />)
    expect(timings.endPageReady).toHaveBeenCalledWith("organization", "ok")
  })
})
