import { describe, expect, it } from "vitest"

import { workspaceRefetchInterval } from "@/components/candidate/cowork/cowork-poll"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"

// Split from cowork-workspace.test.tsx at its size limit.
describe("workspaceRefetchInterval — active-turn poll cadence", () => {
  const stateWith = (
    activeTurn: CoworkWorkspaceBackendState["conversation"]["active_turn"],
  ) =>
    ({
      conversation: { items: [], active_turn: activeTurn },
    } as unknown as CoworkWorkspaceBackendState)

  it("polls at the idle 4s cadence before data loads and while no turn is active", () => {
    expect(workspaceRefetchInterval(undefined)).toBe(4000)
    expect(workspaceRefetchInterval(stateWith(null))).toBe(4000)
  })

  it("tightens to a 2s cadence while an assistant turn is in progress", () => {
    expect(
      workspaceRefetchInterval(
        stateWith({
          assistant_turn_id: "turn-1",
          request_message_id: "msg-1",
          started_at: "2026-08-31T00:00:00Z",
          progress: { steps: [] },
        }),
      ),
    ).toBe(2000)
  })
})
