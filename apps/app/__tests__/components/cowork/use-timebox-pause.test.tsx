import type { ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, renderHook } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import type { CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { FileViewerPaneHandle } from "@/components/candidate/cowork/file-viewer-pane"
import { useTimeboxPause } from "@/components/candidate/cowork/use-timebox-pause"
import { CandidateApiError } from "@/lib/aiw/candidate-client"

// L743: a pause saves the open draft first and asks the server to pause only
// when that save succeeded.

afterEach(cleanup)

const RUNNING = { timebox_state: "running", timebox_deadline_at: "2026-12-13T16:00:00Z", timebox_remaining_seconds: 2472, time_remaining_minutes: 42 } as const
const PAUSED = { ...RUNNING, timebox_state: "paused", timebox_deadline_at: null } as const

function setup(saveDraft: FileViewerPaneHandle["saveDraft"], pauseTimebox = vi.fn().mockResolvedValue(PAUSED)) {
  const api = { pauseTimebox, resumeTimebox: vi.fn() } as unknown as CoworkWorkspaceApi
  const fileViewerRef = { current: { discardTourDraft: vi.fn(), saveHostDraft: vi.fn(), saveDraft } }
  const setBackendActionError = vi.fn()
  const refetchBackendState = vi.fn()
  const queryClient = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useTimeboxPause({
    api,
    queryClient,
    workspaceQueryKey: ["candidate", "session-1", "cowork-workspace"],
    backend: { backendState: undefined, setBackendActionError, routeForwardOnTimeExpiry: vi.fn(), refetchBackendState },
    openFile: { fileViewerRef },
    turns: { effectiveResponding: false, savingDraftBeforeSend: false },
    timeUp: { submitting: false },
    initialTimebox: RUNNING,
  }), { wrapper })
  return { result, pauseTimebox, setBackendActionError, refetchBackendState }
}

describe("useTimeboxPause", () => {
  it("does not pause when the open draft did not save", async () => {
    const saveDraft = vi.fn(() => Promise.resolve(false))
    const { result, pauseTimebox, setBackendActionError } = setup(saveDraft)

    await act(() => result.current.pause())

    expect(saveDraft).toHaveBeenCalledTimes(1)
    expect(pauseTimebox).not.toHaveBeenCalled()
    expect(result.current.paused).toBe(false)
    expect(result.current.pending).toBeNull()
    // The file pane shows its own error.
    expect(setBackendActionError).not.toHaveBeenCalledWith(expect.any(String))
  })

  it("pauses after the open draft saved", async () => {
    const saveDraft = vi.fn(() => Promise.resolve(true))
    const { result, pauseTimebox } = setup(saveDraft)

    await act(() => result.current.pause())

    expect(saveDraft.mock.invocationCallOrder[0]).toBeLessThan(pauseTimebox.mock.invocationCallOrder[0])
    expect(result.current.paused).toBe(true)
    expect(result.current.remainingSeconds).toBe(2472)
  })

  it("pauses at once with nothing to save", async () => {
    const { result, pauseTimebox } = setup(vi.fn(() => null))

    await act(() => result.current.pause())

    expect(pauseTimebox).toHaveBeenCalledTimes(1)
    expect(result.current.paused).toBe(true)
  })

  it("stays unpaused and says so when the server refuses during an assistant turn", async () => {
    const refused = vi.fn().mockRejectedValue(new CandidateApiError("The workspace request could not be completed.", 409, "assistant_turn_in_progress"))
    const { result, setBackendActionError, refetchBackendState } = setup(vi.fn(() => null), refused)

    await act(() => result.current.pause())

    expect(result.current.paused).toBe(false)
    expect(setBackendActionError).toHaveBeenLastCalledWith("The timer did not pause. Try again.")
    expect(refetchBackendState).toHaveBeenCalled()
  })
})
