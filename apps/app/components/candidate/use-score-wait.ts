"use client"

import { useReducer } from "react"
import { useRouter } from "next/navigation"

import { nextWaitPhase, type WaitPhase } from "@/components/candidate/wait-phase"
import { useCappedRefreshPolling } from "@/hooks/use-capped-refresh-polling"
import { useConditionalRefresh } from "@/hooks/use-conditional-refresh"

// C-B2: the one owner of the score wait on /feedback and /reflection. It owns
// the polling cap, the wait phase and the last good read; each view owns only
// its cards. The polls refresh the page's Server Component read; they are not
// a TanStack Query read.

// Feedback normally lands in 1–3 minutes, but one scoring attempt can run up to 30.
// Poll every 3 s for the whole wait (L699). Polling stops at 35 minutes
// (700 × 3 s); only then tell the candidate to contact their facilitator.
const POLL_INTERVAL_MS = 3000
const MAX_POLLS = 700

/** A page read: the loader's snapshot and the hand-off's time limit read with it. */
export interface ScoreWaitRead<T> {
  snapshot: T
  timeLimitMinutes: number | null
}

interface ScoreWaitState<T> {
  lastGood: ScoreWaitRead<T> | null
  /** A final read (an error or a retired score); it stays until `restart`. */
  final: ScoreWaitRead<T> | null
  /** The last snapshot recorded, so a `restart` does not hold the same final read again. */
  seen: T
  /** The last known film name (null: no film); a read that does not know it keeps it. */
  filmName: string | null
  phase: WaitPhase
  timedOut: boolean
}

type ScoreWaitEvent<T> =
  | { type: "read"; read: ScoreWaitRead<T>; final: boolean }
  | { type: "film"; filmName: string | null }
  | { type: "tick"; elapsedMs: number }
  | { type: "exhausted" }
  | { type: "restart" }

function reduceScoreWait<T>(state: ScoreWaitState<T>, event: ScoreWaitEvent<T>): ScoreWaitState<T> {
  switch (event.type) {
    case "read":
      // A final read holds against every later read: refreshes can land out of order.
      if (state.final) return { ...state, seen: event.read.snapshot }
      return {
        ...state,
        seen: event.read.snapshot,
        ...(event.final ? { lastGood: null, final: event.read } : { lastGood: event.read, final: null }),
      }
    case "film":
      return { ...state, filmName: event.filmName }
    case "tick": {
      const phase = nextWaitPhase(state.phase, event.elapsedMs)
      return phase === state.phase ? state : { ...state, phase }
    }
    case "exhausted":
      return { ...state, timedOut: true }
    case "restart":
      return { ...state, timedOut: false, final: null }
  }
}

export interface ScoreWait<T> {
  /**
   * The read on screen. While a transient error is retried before the cap, it
   * is the last good read; with none, it is the retryable read itself, which
   * the view shows as the wait card. Otherwise it is the loaded read.
   */
  shown: ScoreWaitRead<T>
  /** The reached wait phase. It never goes back, so Refresh keeps it. */
  phase: WaitPhase
  /** The polling cap was reached; nothing polls until `restart`. */
  timedOut: boolean
  /** The last known film name, for the wait card (L711-L713). */
  filmName: string | null
  /** Re-reads the page and restarts the polling (the Refresh buttons). */
  restart: () => void
}

// Issue #395: a transient read (lib/aiw/score-wait-read.ts) is retried until
// the polling cap with the last good read on screen; at the cap the error
// shows. An error read is never kept as the last good one. A final read (an
// error or a retired score) stays until `restart`: no read that lands after it
// (a refresh already in flight) replaces it or restarts polling. Each poll
// first reads `jobPath` and refreshes only when the scoring job changed (issue
// #433); a retry always refreshes. The clock starts when the polling starts.
// `filmName` undefined means this read does not know the film (a retry, or
// a session read that failed): the last known film stays, so the wait card's
// film is not mounted again. Null or a film name replaces it.
export function useScoreWait<T>({
  snapshot,
  timeLimitMinutes,
  filmName,
  error,
  retryable,
  waiting,
  jobPath,
}: {
  snapshot: T
  timeLimitMinutes: number | null
  filmName?: string | null
  /** The snapshot is an error, final or transient, or a retired score. */
  error: boolean
  /** The snapshot is a transient error. */
  retryable: boolean
  /** The snapshot on screen still waits for the score. */
  waiting: (snapshot: T) => boolean
  jobPath: string | null
}): ScoreWait<T> {
  const router = useRouter()
  const loaded: ScoreWaitRead<T> = { snapshot, timeLimitMinutes }
  const [state, dispatch] = useReducer(reduceScoreWait<T>, null, () => ({
    lastGood: error ? null : loaded,
    final: error && !retryable ? loaded : null,
    seen: snapshot,
    filmName: filmName ?? null,
    phase: 0 as WaitPhase,
    timedOut: false,
  }))
  // State adjusted during render, not in an Effect.
  if (!retryable && snapshot !== state.seen) {
    dispatch({ type: "read", read: loaded, final: error })
  }
  if (filmName !== undefined && filmName !== state.filmName) {
    dispatch({ type: "film", filmName })
  }
  const shown = state.final ?? (retryable && !state.timedOut && state.lastGood ? state.lastGood : loaded)

  const refreshIfChanged = useConditionalRefresh(retryable ? null : jobPath)
  useCappedRefreshPolling({
    // A timed-out poll or a final error stays off until `restart`.
    active: (retryable || waiting(shown.snapshot)) && !state.timedOut && !state.final,
    refresh: refreshIfChanged,
    intervalMs: POLL_INTERVAL_MS,
    maxPolls: MAX_POLLS,
    onTick: (elapsedMs) => dispatch({ type: "tick", elapsedMs }),
    onExhausted: () => dispatch({ type: "exhausted" }),
  })

  return {
    shown,
    phase: state.phase,
    timedOut: state.timedOut,
    filmName: state.filmName,
    restart: () => {
      dispatch({ type: "restart" })
      router.refresh()
    },
  }
}
