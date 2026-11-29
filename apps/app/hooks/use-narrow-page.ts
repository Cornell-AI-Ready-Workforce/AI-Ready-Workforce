"use client"

import { useSyncExternalStore } from "react"

// The same pattern as use-mobile.ts, duplicated because that hook is
// fixed at the shadcn sidebar's 768 px breakpoint.
const NARROW_QUERY = "(width < 1041px)"

function subscribeToNarrow(onChange: () => void): () => void {
  const query = window.matchMedia(NARROW_QUERY)
  query.addEventListener("change", onChange)
  return () => query.removeEventListener("change", onChange)
}

export function useNarrowPage(): boolean {
  return useSyncExternalStore(subscribeToNarrow, () => window.matchMedia(NARROW_QUERY).matches, () => false)
}
