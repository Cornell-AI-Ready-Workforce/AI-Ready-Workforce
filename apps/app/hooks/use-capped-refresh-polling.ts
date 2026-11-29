"use client"

import { useEffect, useEffectEvent } from "react"

// Polls every `intervalMs`. Tick `maxPolls`, or the first tick at or after
// `intervalMs * maxPolls` of wall-clock time, calls `onExhausted` instead of
// `refresh`. The time bound holds in background tabs, which throttle timers
// to about one tick a minute. `onTick` gets the same wall-clock time on every tick.
// Each refresh gets a signal that aborts when polling stops, so a refresh still
// in flight then can drop its result.
export function useCappedRefreshPolling({
  active,
  refresh,
  intervalMs,
  maxPolls,
  onTick,
  onExhausted,
}: {
  active: boolean
  refresh: (signal: AbortSignal) => void
  intervalMs: number
  maxPolls: number
  onTick?: (elapsedMs: number) => void
  onExhausted?: () => void
}) {
  const refreshEvent = useEffectEvent(refresh)
  const tickEvent = useEffectEvent((elapsedMs: number) => onTick?.(elapsedMs))
  const exhaustedEvent = useEffectEvent(() => onExhausted?.())

  useEffect(() => {
    if (!active) return

    const controller = new AbortController()
    const startedAt = Date.now()
    let polls = 0
    let timeoutId: number
    const tick = () => {
      polls += 1
      const elapsedMs = Date.now() - startedAt
      tickEvent(elapsedMs)
      if (polls >= maxPolls || elapsedMs >= intervalMs * maxPolls) {
        exhaustedEvent()
        return
      }
      refreshEvent(controller.signal)
      timeoutId = window.setTimeout(tick, intervalMs)
    }
    timeoutId = window.setTimeout(tick, intervalMs)

    return () => {
      window.clearTimeout(timeoutId)
      controller.abort()
    }
  }, [active, intervalMs, maxPolls])
}
