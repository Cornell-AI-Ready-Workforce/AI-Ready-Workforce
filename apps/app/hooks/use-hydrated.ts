import { useSyncExternalStore } from "react"

const subscribeToNothing = () => () => {}

// False on the server and during the hydration render, true on the client
// render right after it and on every client-only render. useSyncExternalStore,
// not an Effect, is React's own primitive for that switch.
export function useHydrated(): boolean {
  return useSyncExternalStore(subscribeToNothing, () => true, () => false)
}
