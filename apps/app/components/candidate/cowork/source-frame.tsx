"use client"

import { use, useCallback, useMemo, useState } from "react"

import { useTheme } from "@/components/theme-control"
import { Button } from "@/components/ui/button"
import { useHydrated } from "@/hooks/use-hydrated"
import { subscribeToThemeChanges, themeSnapshot, type ResolvedTheme } from "@/lib/theme"
import { cn } from "@/lib/utils"
import type { WorkspaceProfile } from "@/lib/aiw/workspace-artifact-types"

import { DocLookContext } from "./doc-theme-tokens"
import {
  type Box,
  clipFrameRect,
  createSourceFrameBridge,
  type FrameArea,
  type FrameSelection,
  type SourceFrameBridge,
  type SourceFrameErrorKind,
} from "./source-frame-bridge"
import { buildSourceSrcdoc } from "./source-frame-document"

// Boxes in viewport pixels, clipped to the frame's visible area.
export type SourceFrameSelection = {
  quote: string
  // The selection's bounding box.
  rect: Box
  // The toolbar centres above the first line, or below the last line (DESIGN.md
  // § Files, editing, and selection); null when that line is out of view.
  firstLine: Box | null
  lastLine: Box | null
  // The frame's visible area; the toolbar stays inside it.
  frame: Box
}

// A selection as the frame sent it. A scroll or resize outside the frame moves
// the frame, not the selection in it, and the bridge does not send it again, so
// `place` reads the frame's current rect each time; null when it is out of view.
export type SourceFrameQuote = { quote: string; place: () => SourceFrameSelection | null }

// One bridge per frame element and source. A ref callback that runs again with
// new callbacks finds the same bridge, so the challenge state survives it. A new
// source on the element gets a new bridge: its own phase, nonce, deadline and
// retry count, so the old source's messages and failed resets never count.
const frameBridges = new WeakMap<HTMLIFrameElement, { srcdoc: string; bridge: SourceFrameBridge }>()

function bridgeFor(frame: HTMLIFrameElement, srcdoc: string): { bridge: SourceFrameBridge; replaced: boolean } {
  const existing = frameBridges.get(frame)
  if (existing?.srcdoc === srcdoc) return { bridge: existing.bridge, replaced: false }
  const bridge = createSourceFrameBridge()
  frameBridges.set(frame, { srcdoc, bridge })
  return { bridge, replaced: existing !== undefined }
}

function currentTheme(): ResolvedTheme {
  return themeSnapshot().endsWith(":dark") ? "dark" : "light"
}

function intersect(a: Box, b: Box): Box {
  return {
    left: Math.max(a.left, b.left),
    top: Math.max(a.top, b.top),
    right: Math.min(a.right, b.right),
    bottom: Math.min(a.bottom, b.bottom),
  }
}

const CLIPPING_OVERFLOW = new Set(["hidden", "clip", "scroll", "auto"])

// The frame's content box in viewport pixels, cut by the window and by every
// ancestor that clips its overflow.
function frameArea(frame: HTMLIFrameElement): FrameArea {
  const box = frame.getBoundingClientRect()
  const left = box.left + frame.clientLeft
  const top = box.top + frame.clientTop
  let visible = intersect(
    { left, top, right: left + frame.clientWidth, bottom: top + frame.clientHeight },
    { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight },
  )
  for (let element = frame.parentElement; element; element = element.parentElement) {
    const style = getComputedStyle(element)
    if (CLIPPING_OVERFLOW.has(style.overflowX) || CLIPPING_OVERFLOW.has(style.overflowY)) {
      visible = intersect(visible, element.getBoundingClientRect())
    }
  }
  return { origin: { left, top }, visible }
}

function placeSelection(frame: HTMLIFrameElement, selection: FrameSelection): SourceFrameSelection | null {
  const area = frameArea(frame)
  const rect = clipFrameRect(selection.rect, area)
  return rect
    ? {
        quote: selection.quote,
        rect,
        firstLine: clipFrameRect(selection.firstLine, area),
        lastLine: clipFrameRect(selection.lastLine, area),
        frame: area.visible,
      }
    : null
}

// H20: the source failed its challenge after two resets.
function SourceUnavailable({ className, onReload }: { className?: string; onReload: () => void }) {
  return (
    <div
      role="status"
      className={cn(
        "flex min-h-[28rem] w-full flex-col items-center justify-center gap-3 rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] p-6 text-[15px] text-[var(--color-body)]",
        className,
      )}
    >
      <p>This source didn’t open, please reload.</p>
      <Button type="button" variant="ghost" onClick={onReload}>
        Reload
      </Button>
    </div>
  )
}

type SourceFrameProps = {
  title: string
  // The stored source body.
  body: string
  // The server's profile for the source.
  profile: WorkspaceProfile
  // A validated selection, or null when the toolbar goes.
  onSelectionChange?: (selection: SourceFrameQuote | null) => void
  // An accepted error kind and this load's count; never error text.
  onFrameError?: (kind: SourceFrameErrorKind, count: number) => void
  className?: string
}

const FRAME_CLASS = "block min-h-[28rem] w-full rounded-[var(--radius-box)] border border-[var(--color-border-default)]"

/**
 * A `source_html_v1` source in a sandboxed frame (architecture/source-html-v1.md
 * § Rendering, § Bridge). The frame mounts on the client only: a server-rendered
 * frame could load before hydration attaches its load handler, and the srcdoc
 * would carry the server's theme.
 */
export function SourceFrame(props: SourceFrameProps) {
  const hydrated = useHydrated()
  if (!hydrated) return <div aria-hidden="true" className={cn(FRAME_CLASS, props.className)} />
  return <MountedSourceFrame {...props} />
}

function MountedSourceFrame({ title, body, profile, onSelectionChange, onFrameError, className }: SourceFrameProps) {
  const { resolved } = useTheme()
  // The srcdoc carries the theme of the first render or the last Reload. Later
  // themes reach the frame as aiw:theme, so a theme change never reloads it.
  const [frameTheme, setFrameTheme] = useState(resolved)
  const look = use(DocLookContext)
  const srcdoc = useMemo(() => buildSourceSrcdoc(body, profile, frameTheme, look), [body, profile, frameTheme, look])
  // The srcdoc whose challenge failed after two resets.
  const [failed, setFailed] = useState<string | null>(null)
  // A new frame element: a new bridge, so a new nonce and no failed resets.
  const reload = () => {
    setFailed(null)
    setFrameTheme(currentTheme())
  }

  // The frame's message listener and theme subscription live as long as the
  // element; the bridge decides what each load, message and theme change does.
  const attach = useCallback(
    (frame: HTMLIFrameElement | null) => {
      if (!frame || srcdoc === null) return
      const { bridge, replaced } = bridgeFor(frame, srcdoc)
      // A new source makes the old selection stale before the frame reloads.
      if (replaced) onSelectionChange?.(null)
      const detach = bridge.attach({
        frameWindow: () => frame.contentWindow,
        theme: currentTheme,
        reset: () => {
          frame.srcdoc = srcdoc
        },
        unavailable: () => setFailed(srcdoc),
        selection: (selection) =>
          onSelectionChange?.(selection ? { quote: selection.quote, place: () => placeSelection(frame, selection) } : null),
        error: (kind, count) => onFrameError?.(kind, count),
      })
      const receive = (event: MessageEvent) => bridge.receive(event)
      window.addEventListener("message", receive)
      const unsubscribe = subscribeToThemeChanges(() => bridge.themeChanged())
      return () => {
        unsubscribe()
        window.removeEventListener("message", receive)
        detach()
        // New callbacks attach again in the same commit. A frame still
        // detached afterwards was removed or hidden, and its selection goes.
        queueMicrotask(() => {
          if (!bridge.attached()) onSelectionChange?.(null)
        })
      }
    },
    [srcdoc, onSelectionChange, onFrameError],
  )

  if (srcdoc === null || failed === srcdoc) return <SourceUnavailable className={className} onReload={reload} />
  return (
    <iframe
      ref={attach}
      title={title}
      sandbox="allow-scripts"
      srcDoc={srcdoc}
      onLoad={(event) => bridgeFor(event.currentTarget, srcdoc).bridge.load()}
      className={cn(FRAME_CLASS, className)}
    />
  )
}
