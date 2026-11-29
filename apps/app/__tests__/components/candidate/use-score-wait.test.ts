// C-B2: the one score-wait owner of /feedback and /reflection. The two views'
// own tests cover the cards; this file covers the shared transitions.
import { act, renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockRefresh } = vi.hoisted(() => ({ mockRefresh: vi.fn() }))
vi.mock("next/navigation", () => {
  const router = { refresh: mockRefresh }
  return { useRouter: () => router }
})

import { useScoreWait } from "@/components/candidate/use-score-wait"

interface Read {
  state: "pending" | "ready" | "error"
  retryable?: true
}

const JOB_PATH = "/api/candidate/session-1/scoring-job"
const PENDING: Read = { state: "pending" }
const READY: Read = { state: "ready" }
const FINAL_ERROR: Read = { state: "error" }
const RETRYABLE: Read = { state: "error", retryable: true }

function renderWait(snapshot: Read, timeLimitMinutes: number | null = null) {
  return renderHook(
    ({ snapshot, timeLimitMinutes }) =>
      useScoreWait({
        snapshot,
        timeLimitMinutes,
        error: snapshot.state === "error",
        retryable: snapshot.retryable === true,
        waiting: (shown) => shown.state === "pending",
        jobPath: JOB_PATH,
      }),
    { initialProps: { snapshot, timeLimitMinutes } },
  )
}

async function advance(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms))
}

beforeEach(() => {
  vi.useFakeTimers()
  mockRefresh.mockReset()
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })))
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe("useScoreWait", () => {
  it("polls a waiting read through the scoring-job read, moves the phase, and stops at the cap", async () => {
    const { result } = renderWait(PENDING)
    await advance(3000)
    expect(fetch).toHaveBeenCalledWith(JOB_PATH, expect.objectContaining({ cache: "no-store" }))
    expect(mockRefresh).toHaveBeenCalledOnce()

    await advance(87_000)
    expect(result.current.phase).toBe(90)
    await advance(30_000)
    expect(result.current.phase).toBe(120)
    expect(result.current.timedOut).toBe(false)

    await advance(35 * 60_000)
    expect(result.current.timedOut).toBe(true)
    const polls = mockRefresh.mock.calls.length
    await advance(60_000)
    expect(mockRefresh).toHaveBeenCalledTimes(polls)
  })

  // L699: one 3 s interval for the whole wait; the 700th tick, at 35 min, stops it.
  it("polls every 3 s through the whole wait, stops at 2,100 s and polls again after restart", async () => {
    const { result } = renderWait(PENDING)
    await advance(300_000)
    expect(mockRefresh).toHaveBeenCalledTimes(100)
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(101)
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(102)
    await advance(1_002_000 - 306_000 - 1)
    expect(mockRefresh).toHaveBeenCalledTimes(333)
    await advance(1)
    expect(mockRefresh).toHaveBeenCalledTimes(334)

    await advance(2_100_000 - 1_002_000 - 1)
    expect(mockRefresh).toHaveBeenCalledTimes(699)
    expect(fetch).toHaveBeenCalledTimes(699)
    expect(result.current.timedOut).toBe(false)
    await advance(1)
    expect(result.current.timedOut).toBe(true)
    await advance(60_000)
    expect(mockRefresh).toHaveBeenCalledTimes(699)
    expect(fetch).toHaveBeenCalledTimes(699)

    act(() => result.current.restart())
    expect(result.current.timedOut).toBe(false)
    await advance(3000)
    expect(fetch).toHaveBeenCalledTimes(700)
    expect(mockRefresh).toHaveBeenCalledTimes(701)
  })

  // L699: a background tab fires the timers late; the 35 min stop holds on elapsed time.
  it("stops at the first tick after 2,100 s of elapsed time, with fewer than 700 ticks, and restart resets the clock", async () => {
    const { result } = renderWait(PENDING)
    await advance(3000)
    expect(fetch).toHaveBeenCalledOnce()

    // The clock moves past the cap while no timer fires.
    vi.setSystemTime(Date.now() + 2_100_000)
    expect(result.current.timedOut).toBe(false)
    await advance(3000)
    expect(result.current.timedOut).toBe(true)
    expect(fetch).toHaveBeenCalledOnce()
    expect(mockRefresh).toHaveBeenCalledOnce()

    act(() => result.current.restart())
    await advance(6000)
    expect(result.current.timedOut).toBe(false)
    expect(fetch).toHaveBeenCalledTimes(3)
  })

  it("keeps the last good read and its time limit on screen while a transient error is retried", async () => {
    const { result, rerender } = renderWait(READY, 25)
    rerender({ snapshot: RETRYABLE, timeLimitMinutes: null })
    expect(result.current.shown).toEqual({ snapshot: READY, timeLimitMinutes: 25 })

    // A retry refreshes without the conditional read.
    await advance(3000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).toHaveBeenCalledOnce()

    rerender({ snapshot: RETRYABLE, timeLimitMinutes: null })
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(2)
    expect(result.current.shown.snapshot).toBe(READY)
  })

  it("shows the retryable read itself when no good read came before it, and polls", async () => {
    const { result } = renderWait(RETRYABLE)
    expect(result.current.shown.snapshot).toBe(RETRYABLE)
    expect(result.current.timedOut).toBe(false)
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("holds a final error over a later transient read until restart, not the earlier good read", () => {
    const { result, rerender } = renderWait(PENDING)
    rerender({ snapshot: FINAL_ERROR, timeLimitMinutes: null })
    expect(result.current.shown.snapshot).toBe(FINAL_ERROR)
    rerender({ snapshot: RETRYABLE, timeLimitMinutes: null })
    expect(result.current.shown.snapshot).toBe(FINAL_ERROR)
    act(() => result.current.restart())
    expect(result.current.shown.snapshot).toBe(RETRYABLE)
  })

  it("does not poll a final read", async () => {
    renderWait(FINAL_ERROR)
    await advance(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it("shows the transient error at the cap; restart re-reads, polls again and keeps the reached phase", async () => {
    const { result, rerender } = renderWait(PENDING)
    rerender({ snapshot: RETRYABLE, timeLimitMinutes: null })
    await advance(35 * 60_000)
    expect(result.current.timedOut).toBe(true)
    expect(result.current.phase).toBe(120)
    expect(result.current.shown.snapshot).toBe(RETRYABLE)

    mockRefresh.mockReset()
    act(() => result.current.restart())
    expect(mockRefresh).toHaveBeenCalledOnce()
    expect(result.current.timedOut).toBe(false)
    expect(result.current.shown.snapshot).toBe(PENDING)
    expect(result.current.phase).toBe(120)
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(2)
  })
})
