import { act, renderHook } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { useTransientFlag } from "@/hooks/use-transient-flag"

describe("useTransientFlag", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("activates immediately and resets after the requested duration", () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useTransientFlag(1500))

    act(() => result.current[1]())
    expect(result.current[0]).toBe(true)

    act(() => vi.advanceTimersByTime(1500))
    expect(result.current[0]).toBe(false)
  })

  it("restarts the timer when activated again", () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useTransientFlag(1000))

    act(() => result.current[1]())
    act(() => vi.advanceTimersByTime(800))
    act(() => result.current[1]())
    act(() => vi.advanceTimersByTime(800))
    expect(result.current[0]).toBe(true)

    act(() => vi.advanceTimersByTime(200))
    expect(result.current[0]).toBe(false)
  })
})
