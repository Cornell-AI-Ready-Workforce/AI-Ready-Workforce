import { useEffectEvent, useRef, type RefObject } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"

type PopupActions = { close: () => void; unmount: () => void }

/**
 * Closes an open popup when its route leaves the screen. Next keeps a left
 * route mounted under a hidden Activity, so Back and Forward would restore the
 * popup with its scrim and scroll lock. The close runs the owner's
 * onOpenChange(false), the same path as Esc.
 */
export function useRouteDismissal(open: boolean | undefined, supplied?: RefObject<PopupActions | null>) {
  const local = useRef<PopupActions>(null)
  const actions = supplied ?? local
  const dismiss = useEffectEvent((popup: PopupActions | null) => {
    if (open !== false) popup?.close()
  })
  useMountEffect(() => {
    const path = location.pathname
    // Activity detaches imperative refs before passive cleanup.
    const popup = actions.current
    return () => {
      // Oxlint cannot see that useMountEffect runs this as Effect cleanup.
      // oxlint-disable-next-line react-hooks/rules-of-hooks
      if (location.pathname !== path) dismiss(popup)
    }
  })
  return actions
}
