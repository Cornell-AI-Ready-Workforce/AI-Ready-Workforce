import { describe, expect, it, vi } from "vitest"

import type { CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { loadBackendState } from "@/components/candidate/cowork/cowork-workspace-backend"
import { CoworkWorkspaceStateError } from "@/lib/aiw/cowork-workspace"

// L615 / B8: the time-up dialog reads timebox_state, so the load checks it.

function apiWithProgress(progress: Record<string, unknown>): CoworkWorkspaceApi {
  return {
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation: vi.fn().mockResolvedValue({ active_turn: null, items: [] }),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: 10,
      timebox_deadline_at: null,
      deliverables: [],
      ...progress,
    }),
    postWorkspaceMessage: vi.fn(),
  }
}

describe("loadBackendState timebox_state", () => {
  it.each(["running", "expired"])("keeps timebox_state %s", async (timeboxState) => {
    const state = await loadBackendState(apiWithProgress({ timebox_state: timeboxState }))

    expect(state.progress.timebox_state).toBe(timeboxState)
  })

  it("keeps a paused clock and its seconds left (L743)", async () => {
    const state = await loadBackendState(apiWithProgress({ timebox_state: "paused", timebox_remaining_seconds: 2472 }))

    expect(state.progress).toMatchObject({ timebox_state: "paused", timebox_remaining_seconds: 2472 })
  })

  it.each([
    ["a missing timebox_state", { timebox_state: undefined }],
    ["an unknown timebox_state", { timebox_state: "stopped" }],
    ["a paused clock with no seconds left", { timebox_state: "paused", timebox_remaining_seconds: null }],
    ["a paused clock with a fraction of a second", { timebox_state: "paused", timebox_remaining_seconds: 1.5 }],
    ["the removed grace timebox_state (L616)", { timebox_state: "grace" }],
    ["a bad timebox_deadline_at", { timebox_state: "running", timebox_deadline_at: "soon" }],
  ])("fails on %s with the workspace state error", async (_case, progress) => {
    await expect(loadBackendState(apiWithProgress(progress))).rejects.toBeInstanceOf(CoworkWorkspaceStateError)
  })
})
