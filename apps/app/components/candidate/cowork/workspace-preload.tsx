"use client"

import { useMountEffect } from "@/hooks/use-mount-effect"

// The `md` breakpoint of ViewportGate: a narrower screen never shows the workspace.
const WORKSPACE_QUERY = "(width >= 48rem)"

// Safari has no requestIdleCallback.
const IDLE_FALLBACK_MS = 200

function isWideEnough(): boolean {
  return window.matchMedia(WORKSPACE_QUERY).matches
}

function loadWorkspace(): void {
  // The window can narrow between the schedule and this call.
  if (!isWideEnough()) return
  // A deploy can remove the file while the page is open. The workspace route
  // then loads its own code, so a failure here needs no message.
  import("./cowork-workspace-session").catch(() => {})
}

function preloadWhenIdle(): () => void {
  if (typeof window.requestIdleCallback === "function") {
    const handle = window.requestIdleCallback(loadWorkspace)
    return () => window.cancelIdleCallback(handle)
  }
  const timer = window.setTimeout(loadWorkspace, IDLE_FALLBACK_MS)
  return () => window.clearTimeout(timer)
}

/** Puts the workspace code in the browser cache while the participant reads the launch page. */
export function WorkspacePreload() {
  useMountEffect(() => {
    if (!isWideEnough()) return
    if (document.readyState === "complete") return preloadWhenIdle()

    let cancelPreload: (() => void) | undefined
    const start = () => {
      cancelPreload = preloadWhenIdle()
    }
    window.addEventListener("load", start, { once: true })
    return () => {
      window.removeEventListener("load", start)
      cancelPreload?.()
    }
  })

  return null
}
