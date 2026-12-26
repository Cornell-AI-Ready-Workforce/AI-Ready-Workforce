"use client"

import { useRef } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"
import { startPerformanceMeasurement, type PerformanceMeasurement } from "@/lib/aiw/performance"

type FileViewerMode = "preview" | "source" | "history"

// The open file's view switch timing (lib/aiw/performance): the document and
// its History. `switchView` sets the view the candidate chose and starts its
// timing. Every switch re-renders the pane, so a callback ref on its root sees
// the commit that shows the chosen view, and the switch ends once that commit
// is painted. A newer switch, or Close or another file replacing the pane,
// cancels it first, even with its paint already scheduled.
export function useViewSwitchTiming(activeMode: FileViewerMode, setMode: (mode: FileViewerMode) => void) {
  const switchRef = useRef<{ mode: FileViewerMode; measurement: PerformanceMeasurement } | null>(null)
  useMountEffect(() => () => switchRef.current?.measurement.end("cancelled"))

  const switchView = (mode: FileViewerMode) => {
    switchRef.current?.measurement.end("cancelled")
    const measurement = startPerformanceMeasurement("workspace.tab")
    switchRef.current = measurement ? { mode, measurement } : null
    setMode(mode)
  }

  const endViewSwitch = (node: HTMLElement | null) => {
    const switched = switchRef.current
    if (node && switched?.mode === activeMode) switched.measurement.endAfterPaint("ok")
  }

  return { switchView, endViewSwitch }
}
