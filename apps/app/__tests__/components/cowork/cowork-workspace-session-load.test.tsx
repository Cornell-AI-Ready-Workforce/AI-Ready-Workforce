/**
 * The workspace route measures the workspace load only for a visit that opens
 * straight into it (lib/aiw/performance): behind the in-page preflight the
 * load waits on the candidate's reading, so it is not a load time.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

vi.mock("@/actions/session", () => ({ submitCoworkSession: vi.fn() }))
vi.mock("@/components/candidate/cowork/cowork-workspace", () => ({
  CoworkWorkspace: ({ measureLoad }: { measureLoad?: boolean }) => (
    <p data-testid="workspace">{measureLoad ? "measured" : "not measured"}</p>
  ),
}))

import { CoworkWorkspaceSession } from "@/components/candidate/cowork/cowork-workspace-session"
import type { CandidateSession } from "@/lib/aiw/types"

function session(preflightAcknowledged: boolean): CandidateSession {
  return {
    id: "session-1",
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      preflight_acknowledged: preflightAcknowledged,
      cowork_brief: {
        project: "Bowers Research Office",
        title: "PRO Intake & Kickoff Email",
        objective: "Prepare a first internal kickoff note.",
        deliverables: [{ key: "kickoff_email", label: "Kickoff email" }],
      },
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the first internal kickoff email.",
    workspace_modes: ["cowork"],
  }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("CoworkWorkspaceSession — workspace load measurement", () => {
  it("does not measure the load behind the in-page preflight", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ accepted: 2 })))
    render(<CoworkWorkspaceSession session={session(false)} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    expect(await screen.findByTestId("workspace")).toHaveTextContent(/^not measured$/)
  })
})
