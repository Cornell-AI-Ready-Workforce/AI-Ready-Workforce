"use client"

import { useEffect, useEffectEvent, useRef, type ClipboardEvent } from "react"

import type { CandidateApiClient } from "@/lib/aiw/candidate-client"

// These browser observations are research metadata, never evidence of outside help.
export function useCandidateTelemetry({ api, sessionId, running, deadline, timeLimitMinutes }: {
  api: Pick<CandidateApiClient, "ingestEvents"> | null
  sessionId: string | undefined
  running: boolean
  deadline: string | null | undefined
  timeLimitMinutes: number | null | undefined
}) {
  const deadlineMs = deadline ? Date.parse(deadline) : NaN
  const startMs = timeLimitMinutes ? deadlineMs - timeLimitMinutes * 60_000 : NaN
  const active = running && Number.isFinite(startMs)
  const lastPaste = useRef<{ signature: string; at: number } | null>(null)
  const hasApi = Boolean(api)
  // CoworkWorkspace builds a new api client on every render. The Effect re-runs
  // (and cancels a pending focus change) only when the session changes; an
  // Effect Event reads the latest client. A timer can fire after a session
  // switch commits and before the old cleanup, so the Event drops an event
  // from another session.
  const ingestEvents = useEffectEvent((eventSessionId: string | undefined, events: Parameters<CandidateApiClient["ingestEvents"]>[0]) =>
    eventSessionId === sessionId ? api?.ingestEvents(events) : undefined)

  useEffect(() => {
    if (!active || !hasApi) return
    let visibility = document.visibilityState
    let focused = document.hasFocus()
    let focusTimer: ReturnType<typeof setTimeout> | undefined
    const post = (event_type: string, state: string, at: number) => {
      if (at < startMs || Date.now() >= deadlineMs) return
      // The server proxy logs failures; telemetry must not affect the candidate UI.
      void ingestEvents(sessionId, [{ event_type, payload: { state, at_ms_from_start: Math.floor(at - startMs) } }])?.catch(() => {})
    }
    const onVisibility = () => {
      const next = document.visibilityState
      if (next === visibility) return
      visibility = next
      post("tab_visibility_changed", next, Date.now())
    }
    const onFocus = (event: Event) => {
      clearTimeout(focusTimer)
      const next = event.type === "focus"
      const at = Date.now()
      focusTimer = setTimeout(() => {
        if (next === focused) return
        focused = next
        post("window_focus_changed", next ? "focused" : "blurred", at)
      }, 500)
    }
    document.addEventListener("visibilitychange", onVisibility)
    window.addEventListener("focus", onFocus)
    window.addEventListener("blur", onFocus)
    return () => {
      clearTimeout(focusTimer)
      document.removeEventListener("visibilitychange", onVisibility)
      window.removeEventListener("focus", onFocus)
      window.removeEventListener("blur", onFocus)
    }
  }, [active, hasApi, sessionId, deadlineMs, startMs])

  return (event: ClipboardEvent<HTMLElement>) => {
    const at = Date.now()
    if (!active || !api || at < startMs || at >= deadlineMs || !(event.target instanceof Element)) return
    if (!event.target.closest('textarea:not([readonly]):not([disabled]), input:not([readonly]):not([disabled]), [contenteditable="true"]')) return
    const target = event.target.closest("[data-telemetry-target]")?.getAttribute("data-telemetry-target")
    if (target !== "composer" && target !== "editor") return
    const text = event.clipboardData.getData("text/plain")
    const chars = text.length
    const lines = text ? text.split(/\r\n|\r|\n/).length : 0
    const signature = `${target}:${chars}:${lines}`
    if (lastPaste.current?.signature === signature && at - lastPaste.current.at < 500) return
    lastPaste.current = { signature, at }
    void api.ingestEvents([{
      event_type: "candidate_paste",
      payload: { target, chars, lines, at_ms_from_start: Math.floor(at - startMs) },
    }]).catch(() => {})
  }
}
