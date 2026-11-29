"use client"

import { useState } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"

/**
 * Whole seconds of wall-clock time elapsed since an anchor, refreshed once per
 * second. The interval is only a trigger — each update derives the value from
 * Date.now(), so a throttled or backgrounded tab (which delivers fewer
 * callbacks) still reports the true elapsed duration rather than the number of
 * ticks.
 *
 * Pass `startedAt` (epoch ms) to anchor the clock to a moment that outlives the
 * consumer's mount, so a remount continues the count rather than resetting it
 * to 0. With no `startedAt`, the clock anchors to mount and remounting resets
 * the count.
 */
export function useElapsedSeconds(startedAt?: number | null): number {
  const [seconds, setSeconds] = useState(() =>
    typeof startedAt === "number" ? Math.max(0, Math.floor((Date.now() - startedAt) / 1000)) : 0,
  )

  useMountEffect(() => {
    const anchor = typeof startedAt === "number" ? startedAt : Date.now()
    const timer = setInterval(() => {
      // Nondecreasing: a backward system-clock adjustment must not show a
      // negative or shrinking count.
      setSeconds((current) =>
        Math.max(current, 0, Math.floor((Date.now() - anchor) / 1000)),
      )
    }, 1000)
    return () => clearInterval(timer)
  })

  return seconds
}
