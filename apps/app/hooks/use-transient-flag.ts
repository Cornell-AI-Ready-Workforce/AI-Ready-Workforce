import { useRef, useState } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"

export function useTransientFlag(durationMs: number): readonly [boolean, () => void] {
  const [active, setActive] = useState(false)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useMountEffect(() => () => {
    if (timerRef.current !== null) clearTimeout(timerRef.current)
  })

  const activate = () => {
    setActive(true)
    if (timerRef.current !== null) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      setActive(false)
    }, durationMs)
  }

  return [active, activate] as const
}
