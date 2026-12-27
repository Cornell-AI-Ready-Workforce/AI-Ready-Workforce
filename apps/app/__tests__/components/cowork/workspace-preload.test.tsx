import { cleanup, render } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { WorkspacePreload } from "@/components/candidate/cowork/workspace-preload"

const workspaceLoaded = vi.fn()

let idle: (() => void) | null
let wide: boolean

// By default Vitest also installs its own requestIdleCallback, which hides the timer path.
function stubBrowserWithoutIdleCallback() {
  vi.stubGlobal("requestIdleCallback", undefined)
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] })
}

function setReadyState(state: DocumentReadyState) {
  vi.spyOn(document, "readyState", "get").mockReturnValue(state)
}

describe("workspace preload", () => {
  beforeEach(() => {
    workspaceLoaded.mockReset()
    // A new mock for each case, because a loaded module does not load again.
    vi.doMock("@/components/candidate/cowork/cowork-workspace-session", () => {
      workspaceLoaded()
      return { CoworkWorkspaceSession: () => null }
    })
    idle = null
    wide = true
    setReadyState("complete")
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(width >= 48rem)" && wide }))
    vi.stubGlobal("requestIdleCallback", (callback: () => void) => {
      idle = callback
      return 7
    })
    vi.stubGlobal("cancelIdleCallback", (handle: number) => {
      if (handle === 7) idle = null
    })
  })

  afterEach(() => {
    cleanup()
    vi.doUnmock("@/components/candidate/cowork/cowork-workspace-session")
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it("loads the workspace code once the page has loaded and the browser is idle", async () => {
    setReadyState("interactive")
    render(<WorkspacePreload />)
    expect(idle).toBeNull()

    window.dispatchEvent(new Event("load"))
    expect(workspaceLoaded).not.toHaveBeenCalled()
    idle!()

    await vi.waitFor(() => expect(workspaceLoaded).toHaveBeenCalledTimes(1))
  })

  it("loads the workspace code on a timer in a browser without requestIdleCallback", async () => {
    stubBrowserWithoutIdleCallback()
    render(<WorkspacePreload />)
    expect(workspaceLoaded).not.toHaveBeenCalled()

    vi.runAllTimers()
    vi.useRealTimers()

    await vi.waitFor(() => expect(workspaceLoaded).toHaveBeenCalledTimes(1))
  })

  it("does nothing on a screen too narrow for the workspace", () => {
    wide = false
    render(<WorkspacePreload />)

    expect(idle).toBeNull()
  })

  it.each(["idle callback", "timer"])("does not load if the screen becomes too narrow before the %s runs", async (path) => {
    if (path === "timer") stubBrowserWithoutIdleCallback()
    render(<WorkspacePreload />)
    wide = false

    if (path === "timer") {
      expect(vi.getTimerCount()).toBe(1)
      vi.runAllTimers()
      vi.useRealTimers()
    } else {
      idle!()
    }
    await vi.dynamicImportSettled()

    expect(workspaceLoaded).not.toHaveBeenCalled()
  })

  it.each(["before the page has loaded", "before the browser is idle"])("stops when it unmounts %s", (moment) => {
    if (moment === "before the page has loaded") setReadyState("interactive")
    const { unmount } = render(<WorkspacePreload />)
    unmount()
    window.dispatchEvent(new Event("load"))

    expect(idle).toBeNull()
  })

  it("ignores workspace code that a deploy has removed", async () => {
    // Vitest fails the run on an unhandled rejection.
    workspaceLoaded.mockImplementation(() => {
      throw new Error("ChunkLoadError")
    })
    render(<WorkspacePreload />)
    idle!()

    await vi.waitFor(() => expect(workspaceLoaded).toHaveBeenCalled())
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
})
