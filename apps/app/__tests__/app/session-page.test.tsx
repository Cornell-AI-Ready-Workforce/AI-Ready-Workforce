import { render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { CandidateSession } from "@/lib/aiw/types"

const { mockConnection, mockLoadSessionForCandidate, mockRedirect } = vi.hoisted(() => ({
  mockConnection: vi.fn(),
  mockLoadSessionForCandidate: vi.fn(),
  mockRedirect: vi.fn((path: string) => {
    throw new Error(`NEXT_REDIRECT:${path}`)
  }),
}))

vi.mock("next/server", () => ({ connection: mockConnection }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/actions/session", () => ({
  loadSessionForCandidate: mockLoadSessionForCandidate,
}))
vi.mock("@/components/candidate/cowork/cowork-workspace-session", () => ({
  CoworkWorkspaceSession: () => <div>Candidate Workspace</div>,
}))
vi.mock("@/components/candidate/viewport-gate", () => ({
  ViewportGate: ({ children }: { children: React.ReactNode }) => children,
}))

import SessionPage from "@/app/(candidate)/session/[id]/page"

function session(assessmentType: string): CandidateSession {
  return {
    id: "session-1",
    organization_id: "org-1",
    task_family_id: "family-1",
    candidate_id: "candidate-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      assessment_type: assessmentType,
      workspace_runtime: "candidate_workspace",
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-08-10T00:00:00Z",
    updated_at: "2026-08-10T00:00:00Z",
    task_prompt: "Complete the task.",
    workspace_modes: ["cowork"],
  }
}

describe("candidate session page", () => {
  beforeEach(() => {
    mockConnection.mockReset()
    mockLoadSessionForCandidate.mockReset()
    mockRedirect.mockClear()
  })

  it("forwards Task 1 to the launched Task 2 session", async () => {
    mockLoadSessionForCandidate.mockResolvedValue({
      session: { ...session("pro_intake_kickoff_v1"), status: "submitted", next_attempt_session_id: "other" },
    })

    await expect(
      SessionPage({ params: Promise.resolve({ id: "session-1" }) }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/other")

    expect(mockRedirect).toHaveBeenCalledWith("/session/other")
  })

  it("renders Session Unavailable when an error has no bound session", async () => {
    mockLoadSessionForCandidate.mockResolvedValue({ error: "Session binding is invalid." })

    render(
      await SessionPage({
        params: Promise.resolve({ id: "session-1" }),
      }),
    )

    expect(screen.getByRole("heading", { name: "Session Unavailable" })).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it.each(["submitted", "scored"])(
    "sends a %s sitting to its feedback route instead of reopening the frozen workspace",
    async (status) => {
      const frozen = session("pro_intake_kickoff_v1")
      frozen.status = status
      mockLoadSessionForCandidate.mockResolvedValue({
        session: frozen,
        loadedAtMs: Date.now(),
      })

      await expect(
        SessionPage({ params: Promise.resolve({ id: "session-1" }) }),
      ).rejects.toThrow("NEXT_REDIRECT:/session/session-1/feedback")

      expect(mockRedirect).toHaveBeenCalledWith("/session/session-1/feedback")
    },
  )

  it("renders the workspace for a session the candidate can still change", async () => {
    mockLoadSessionForCandidate.mockResolvedValue({
      session: session("pro_intake_kickoff_v1"),
      loadedAtMs: Date.now(),
    })

    render(
      await SessionPage({
        params: Promise.resolve({ id: "session-1" }),
      }),
    )

    expect(screen.getByText("Candidate Workspace")).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it.each([
    "assessment_core_task_assessment_v1",
    "assessment_survey_signal_assessment_v1",
  ])("rejects the retired %s assessment instead of rendering a legacy workspace", async (assessmentType) => {
    mockLoadSessionForCandidate.mockResolvedValue({
      session: session(assessmentType),
      loadedAtMs: Date.now(),
    })

    render(
      await SessionPage({
        params: Promise.resolve({ id: "session-1" }),
      }),
    )

    expect(screen.getByRole("heading", { name: "Assessment run unavailable" })).toBeInTheDocument()
    expect(screen.getByTestId("candidate-session-error")).toHaveAttribute(
      "data-error-code",
      "retired_assessment_type",
    )
  })

  it("rejects a noncanonical runtime instead of falling back to the legacy workspace", async () => {
    const unsupportedSession = session("unrecognized_assessment_v1")
    unsupportedSession.policy = {
      ...unsupportedSession.policy,
      workspace_runtime: "legacy_simulator",
    } as CandidateSession["policy"]
    unsupportedSession.workspace_modes = ["sql", "python"]
    mockLoadSessionForCandidate.mockResolvedValue({
      session: unsupportedSession,
      loadedAtMs: Date.now(),
    })

    render(
      await SessionPage({
        params: Promise.resolve({ id: "session-1" }),
      }),
    )

    expect(screen.getByRole("heading", { name: "Assessment run unavailable" })).toBeInTheDocument()
    expect(screen.getByTestId("candidate-session-error")).toHaveAttribute(
      "data-error-code",
      "unsupported_workspace_runtime",
    )
  })

  it("rejects a session missing the canonical runtime even when secondary signals match", async () => {
    const unsupportedSession = session("pro_intake_kickoff_v1")
    unsupportedSession.policy = {
      ...unsupportedSession.policy,
      workspace_runtime: undefined,
    } as CandidateSession["policy"]
    unsupportedSession.workspace_modes = ["cowork"]
    mockLoadSessionForCandidate.mockResolvedValue({
      session: unsupportedSession,
      loadedAtMs: Date.now(),
    })

    render(
      await SessionPage({
        params: Promise.resolve({ id: "session-1" }),
      }),
    )

    expect(screen.getByRole("heading", { name: "Assessment run unavailable" })).toBeInTheDocument()
    expect(screen.getByTestId("candidate-session-error")).toHaveAttribute(
      "data-error-code",
      "unsupported_workspace_runtime",
    )
  })
})
