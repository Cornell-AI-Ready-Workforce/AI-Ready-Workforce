import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, renderHook } from "@testing-library/react"
import { QueryClient } from "@tanstack/react-query"

import { buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import type { CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { useDeliverableSelection } from "@/components/candidate/cowork/use-deliverable-selection"
import { useWorkspaceContext } from "@/components/candidate/cowork/use-workspace-context"
import { CandidateApiError } from "@/lib/aiw/candidate-client"

// L743: a write refused because the timer is paused, for example from a tab
// that missed the pause, is not an error. The workspace re-reads its state, and
// the read shows the paused page.

afterEach(cleanup)

function pausedRefusal() {
  return new CandidateApiError("The workspace request could not be completed.", 409, "candidate_session_paused")
}

function renderContext(api: Partial<CoworkWorkspaceApi>) {
  const setBackendActionError = vi.fn()
  const refetchBackendState = vi.fn()
  const { result } = renderHook(() => useWorkspaceContext({
    api: api as CoworkWorkspaceApi,
    queryClient: new QueryClient(),
    contextQueryKey: ["candidate", "session-1", "cowork-workspace-context"],
    contextApiReady: true,
    workspaceContext: { items: [] },
    workspaceMutable: true,
    setBackendActionError,
    routeForwardOnTimeExpiry: vi.fn(),
    refetchBackendState,
  }))
  return { result, setBackendActionError, refetchBackendState }
}

describe("a chat-context change refused while the timer is paused", () => {
  it("re-reads and shows no strip when an add is refused", async () => {
    const { result, setBackendActionError, refetchBackendState } = renderContext({
      addWorkspaceContext: vi.fn().mockRejectedValue(pausedRefusal()),
    })

    await act(async () => {
      await expect(result.current.addWorkspaceContext!({ text: "Q3 West", source_artifact_id: "artifact-1" } as never)).rejects.toThrow()
    })

    expect(refetchBackendState).toHaveBeenCalledTimes(1)
    expect(setBackendActionError).not.toHaveBeenCalledWith(expect.any(String))
  })

  it("re-reads and shows no strip when a remove is refused", async () => {
    const { result, setBackendActionError, refetchBackendState } = renderContext({
      removeWorkspaceContext: vi.fn().mockRejectedValue(pausedRefusal()),
    })

    await act(() => result.current.removeWorkspaceContext("context-1"))

    expect(refetchBackendState).toHaveBeenCalledTimes(1)
    expect(setBackendActionError).not.toHaveBeenCalledWith(expect.any(String))
    expect(result.current.removingContextId).toBeNull()
  })
})

describe("a deliverable link refused while the timer is paused", () => {
  it("re-reads and shows no error under the slot", async () => {
    const refetchBackendState = vi.fn()
    const { result } = renderHook(() => useDeliverableSelection({
      api: { selectWorkspaceDeliverable: vi.fn().mockRejectedValue(pausedRefusal()) } as unknown as CoworkWorkspaceApi,
      snapshot: buildCoworkSnapshot("active"),
      refetchBackendState,
      routeForwardOnTimeExpiry: vi.fn(),
    }))

    act(() => result.current.selectDeliverable("memo", "artifact-1"))

    await vi.waitFor(() => expect(result.current.deliverableSelection.pendingKey).toBeNull())
    expect(refetchBackendState).toHaveBeenCalledTimes(1)
    expect(result.current.deliverableSelection.error).toBeNull()
  })
})

describe("a submit or a Submit link refused while the timer is paused", () => {
  function renderSelection(api: Partial<CoworkWorkspaceApi>, onSubmit = vi.fn()) {
    const refetchBackendState = vi.fn().mockResolvedValue({ isError: false, data: undefined })
    const { result } = renderHook(() => useDeliverableSelection({
      api: api as CoworkWorkspaceApi,
      snapshot: buildCoworkSnapshot("active"),
      onSubmit,
      refetchBackendState,
      routeForwardOnTimeExpiry: vi.fn(),
    }))
    return { result, refetchBackendState }
  }

  it("answers paused, with no error, and re-reads", async () => {
    const { result, refetchBackendState } = renderSelection({}, vi.fn().mockResolvedValue({ ok: false, error: "candidate_session_submit_paused" }))

    const answer = await act(() => result.current.handleSubmitWithExpiry!())

    expect(answer).toEqual({ ok: false, paused: true })
    expect(refetchBackendState).toHaveBeenCalledTimes(1)
  })

  it("re-reads when the link is refused", async () => {
    const { result, refetchBackendState } = renderSelection({ selectWorkspaceDeliverable: vi.fn().mockRejectedValue(pausedRefusal()) })

    await act(async () => {
      await expect(result.current.linkDeliverable("memo", "artifact-1")).rejects.toMatchObject({ errorCode: "candidate_session_paused" })
    })

    expect(refetchBackendState).toHaveBeenCalledTimes(1)
  })
})
