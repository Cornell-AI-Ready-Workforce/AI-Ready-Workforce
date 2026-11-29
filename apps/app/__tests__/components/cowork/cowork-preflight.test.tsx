import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { CoworkPreflight } from "@/components/candidate/cowork/cowork-preflight"
import type { CandidateSession } from "@/lib/aiw/types"

function baseSession(): CandidateSession {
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
      assessment_mode: "assessment",
      assessment_type: "pro_intake_kickoff_v1",
      workspace_runtime: "candidate_workspace",
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the proposal summary and the first internal kickoff email.",
    workspace_modes: ["cowork"],
  }
}

afterEach(() => {
  cleanup()
})

describe("CoworkPreflight", () => {
  it("keeps the single-acknowledgement overview and calls onAcknowledge without form values", async () => {
    const user = userEvent.setup()
    const onAcknowledge = vi.fn().mockResolvedValue(undefined)
    render(<CoworkPreflight session={baseSession()} onAcknowledge={onAcknowledge} />)

    // No intake fields.
    expect(screen.queryByLabelText("Role or job title")).toBeNull()
    expect(
      screen.getByText("I've read the overview and I'm ready to begin."),
    ).toBeInTheDocument()

    await user.click(screen.getByRole("checkbox"))
    await user.click(screen.getByRole("button", { name: /start the task/i }))

    expect(onAcknowledge).toHaveBeenCalledWith()
  })
})
