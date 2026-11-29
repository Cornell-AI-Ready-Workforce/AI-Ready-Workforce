import { useEffect, type EffectCallback } from "react"

/** Synchronize with an external system for exactly one mount/unmount lifecycle. */
export function useMountEffect(effect: EffectCallback): void {
  // eslint-disable-next-line react-hooks/exhaustive-deps -- this hook deliberately models one mount lifecycle
  useEffect(effect, [])
}
