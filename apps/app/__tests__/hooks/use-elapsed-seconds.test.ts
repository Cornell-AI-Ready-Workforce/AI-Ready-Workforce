import { act, renderHook } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { useElapsedSeconds } from "@/hooks/use-elapsed-seconds"

describe("useElapsedSeconds", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("starts at zero and ticks up once per second", () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useElapsedSeconds())

    expect(result.current).toBe(0)

    act(() => vi.advanceTimersByTime(1000))
    expect(result.current).toBe(1)

    act(() => vi.advanceTimersByTime(3000))
    expect(result.current).toBe(4)
  })

  it("follows wall-clock time, not the number of ticks", () => {
    vi.useFakeTimers()
    let now = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now)
    const { result } = renderHook(() => useElapsedSeconds())

    // A throttled/backgrounded tab: 10s of wall time pass but only ONE interval
    // callback is delivered. The reading must reflect the clock, not the tick.
    now += 10_000
    act(() => vi.advanceTimersToNextTimer())

    expect(result.current).toBe(10)
    nowSpy.mockRestore()
  })

  it("never decreases when the system clock moves backwards", () => {
    vi.useFakeTimers()
    let now = 1_700_000_000_000
    const nowSpy = vi.spyOn(Date, "now").mockImplementation(() => now)
    const { result } = renderHook(() => useElapsedSeconds())

    now += 5_000
    act(() => vi.advanceTimersToNextTimer())
    expect(result.current).toBe(5)

    // Backward clock adjustment: the reading holds instead of going negative.
    now -= 60_000
    act(() => vi.advanceTimersToNextTimer())
    expect(result.current).toBe(5)

    nowSpy.mockRestore()
  })

  it("clears its interval on unmount", () => {
    vi.useFakeTimers()
    const clearSpy = vi.spyOn(globalThis, "clearInterval")
    const { unmount } = renderHook(() => useElapsedSeconds())

    unmount()
    expect(clearSpy).toHaveBeenCalled()
    clearSpy.mockRestore()
  })
})
