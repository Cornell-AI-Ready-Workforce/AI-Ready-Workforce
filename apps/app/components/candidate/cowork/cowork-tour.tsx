"use client"

import { useCallback, useImperativeHandle, useMemo, useRef, useState, useSyncExternalStore, type Ref } from "react"

import { Button } from "@/components/ui/button"
import { Popover, PopoverArrow, PopoverBackdrop, PopoverClose, PopoverContent } from "@/components/ui/popover"
import { useMountEffect } from "@/hooks/use-mount-effect"

import { focusOutputBodyEnd } from "./output-body"
import { parseSpotlight, readSpotlight, type Spotlight } from "./tour-spotlight"

// Attempt-1 onboarding coach marks (owner findings 2026-08-24). Shown once at the
// start of attempt 1 only; the parent renders it only when the attempt is
// eligible. A spotlight backdrop dims the workspace around the anchored element
// and swallows outside presses, and the popup traps focus, so the tour ends only
// via "Skip tour", the last step, or Escape — never by a stray click, and the
// workspace behind the dim is reachable by neither pointer nor keyboard while it
// is open. The dim is partial so the timebox stays readable underneath. A
// localStorage flag (namespaced per attempt session) suppresses re-showing. Copy
// is terse by candidate-surface convention and owner-reviewed before deploy.
//
// Two steps are "do-it" steps (owner decision 2026-09-19): the candidate opens
// a deliverable and types in Work themselves. On those the dim lets the pointer
// through to the spotlighted anchor — four shields swallow everything else — and
// the popup drops its focus trap so the row and the editor are reachable. Both
// work on the same output (L183), which the open step leaves on screen until the
// candidate presses Next.

type DoItStep = "open-file" | "edit-output"

type TourStep = {
  targetId: string
  body: string
  side: "top" | "bottom" | "left" | "right"
  // Set when the candidate performs the step's action instead of watching it.
  // Both need the demonstrated output; the step is dropped when it is unavailable.
  doIt?: DoItStep
  // A control in the anchor that the step rings (L592).
  ring?: string
}

// Owner's wording (L592).
export const COMPOSER_STEP_TEXT = "Work with the AI Assistant here. It reads only the files you attach with +."

const TOUR_STEPS: readonly TourStep[] = [
  { targetId: "cowork-tour-task", body: "Read the task and objective here.", side: "right" },
  { targetId: "cowork-tour-files", body: "All the files you need are here.", side: "left" },
  // Anchored on the output's own row, so {file} is that row's display name.
  { targetId: "", body: "Click {file} to open it.", side: "left", doIt: "open-file" },
  { targetId: "cowork-tour-preview", body: "You can make changes manually too! Try typing something.", side: "left", doIt: "edit-output" },
  { targetId: "cowork-tour-composer", body: COMPOSER_STEP_TEXT, side: "top", ring: "[data-cowork-tour-attach]" },
  { targetId: "cowork-tour-resize", body: "Drag the dividers to resize any panel.", side: "right" },
  // Last step: one anchor over the Deliverables list and the Submit footer.
  { targetId: "cowork-tour-deliverables", body: "Link a finished output to each deliverable, then Submit before the timer runs out.", side: "right" },
]

// The open step's anchor is a Files-panel row, so its id is only known at
// runtime; every other step carries its own.
function stepTargetId(index: number, fileRowId: string | null): string {
  const step = TOUR_STEPS[index]
  if (!step) return ""
  return step.doIt === "open-file" ? fileRowId ?? "" : step.targetId
}

// A step the tour opens the file for before showing it. The open step is not
// one: opening the file is the candidate's own action.
function prepares(step: TourStep): boolean {
  return step.doIt === "edit-output"
}

type PresentStep = { index: number; element: HTMLElement | null }
export type CoworkTourTerminationReason = "completed" | "skipped" | "escaped"
export type CoworkTourDoItStep = DoItStep
/** Lets the workspace run the open step from the spotlighted row's own click. */
export type CoworkTourHandle = { openFile: () => void }

// What the lit area must not reach over: the other step anchors, and every
// control outside this anchor. Lighting a neighbour up reads as a claim that it
// belongs to the step being explained.
const AVOID_SELECTOR = 'button, [role="button"], a[href], input, textarea, select, [role="separator"]'
// The tour's own popup floats over the workspace rather than sitting beside the
// anchor, so its controls are never the neighbour a halo has to make room for.
const POPUP_SELECTOR = '[data-slot="popover-content"]'
// An anchor fully outside its own margin box can never cross a full threshold
// again, so it is re-armed on a throttle at a ratio floor instead (Floating UI's
// values, so the two watchers recover from the same state at the same pace).
const ZERO_RATIO_REARM_MS = 1000
const ZERO_RATIO_REARM_THRESHOLD = 1e-7

// Collected once per placement: which elements crowd an anchor changes only
// when the step does, not on every measurement.
function avoidElements(
  element: HTMLElement | null,
  stepIndex: number,
  fileRowId: string | null,
): readonly HTMLElement[] {
  if (!element) return []
  const root = element.ownerDocument
  // By id, not by node: opening a file can replace the element behind a shared
  // target, so the step's own anchor would otherwise come back from the document
  // as a neighbour of itself.
  const anchoredOn = stepTargetId(stepIndex, fileRowId)
  const avoid = new Set<HTMLElement>()
  TOUR_STEPS.forEach((step, index) => {
    const targetId = stepTargetId(index, fileRowId)
    if (!targetId || targetId === anchoredOn) return
    const anchor = root.getElementById(targetId)
    if (anchor && anchor !== element) avoid.add(anchor)
  })
  for (const control of root.querySelectorAll(AVOID_SELECTOR)) {
    if (!(control instanceof HTMLElement)) continue
    if (element.contains(control) || control.closest(POPUP_SELECTOR)) continue
    avoid.add(control)
  }
  return [...avoid]
}

function sameBox(a: DOMRect, b: DOMRect): boolean {
  return a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height
}

/**
 * Detect the element being translated by a layout shift, which fires no resize
 * and no scroll. Floating UI's `autoUpdate` technique: observe with a rootMargin
 * pinned to the element's current box, so any movement changes the intersection
 * ratio, and rebuild the observer each time it fires because the margin is stale
 * once the element has moved.
 *
 * Three cases decide what a callback means, in this order:
 *  - the box no longer matches the one the margin was built from: the entry is
 *    a snapshot and the element has already moved, so that IS the move;
 *  - a later callback with an off-threshold ratio: an ordinary move;
 *  - the first callback with an off-threshold ratio and an unchanged box: the
 *    element is clipped in place, so re-arm at the ratio it actually has (or,
 *    at ratio 0, on a throttle, since nothing partial would ever cross a full
 *    threshold) without reporting a move that did not happen.
 *
 * Loop-safe: a rebuild's own registration callback finds an unchanged box and a
 * matching ratio, so it cannot re-trigger itself.
 */
function observeAnchorMove(element: HTMLElement, onMove: () => void): () => void {
  let observer: IntersectionObserver | null = null
  let rearmTimer: ReturnType<typeof setTimeout> | undefined
  let stopped = false

  const teardown = () => {
    clearTimeout(rearmTimer)
    rearmTimer = undefined
    observer?.disconnect()
    observer = null
  }

  const arm = (skipMove: boolean, threshold: number) => {
    teardown()
    if (stopped) return
    // Captured before onMove, so the comparison box matches the margin exactly.
    const armedBox = element.getBoundingClientRect()
    if (!skipMove) onMove()
    if (!armedBox.width || !armedBox.height) return
    const root = element.ownerDocument.documentElement
    const rootMargin = [
      -Math.floor(armedBox.top),
      -Math.floor(root.clientWidth - (armedBox.left + armedBox.width)),
      -Math.floor(root.clientHeight - (armedBox.top + armedBox.height)),
      -Math.floor(armedBox.left),
    ]
      .map((inset) => `${inset}px`)
      .join(" ")

    let firstCallback = true
    observer = new IntersectionObserver(
      (entries) => {
        const ratio = entries[0]?.intersectionRatio ?? 0
        if (!sameBox(armedBox, element.getBoundingClientRect())) {
          arm(false, 1)
          return
        }
        if (ratio !== threshold) {
          if (!firstCallback) {
            arm(false, 1)
            return
          }
          if (ratio) {
            arm(true, ratio)
          } else {
            rearmTimer = setTimeout(() => arm(false, ZERO_RATIO_REARM_THRESHOLD), ZERO_RATIO_REARM_MS)
          }
        }
        firstCallback = false
      },
      { rootMargin, threshold: Math.max(0, Math.min(1, threshold)) || 1 },
    )
    observer.observe(element)
  }

  arm(true, 1)
  return () => {
    stopped = true
    teardown()
  }
}

/**
 * Track the cut-out for one anchor across the whole watch set Base UI's
 * positioner repositions on — ancestor scroll and resize, the visual viewport,
 * the element's own resize, and layout shifts that translate it — so the
 * spotlight cut-out can never disagree with the popover it surrounds. The box
 * is the anchor's visible rect grown by the halo each side has room for, or a
 * floating card's own box and corners.
 * useSyncExternalStore, not an Effect, is React's own subscription primitive for
 * reading a browser API.
 */
function useSpotlightBox(
  element: HTMLElement | null,
  stepIndex: number,
  fileRowId: string | null,
): Spotlight {
  // The step is part of the key, not just the anchor: the workspace around a
  // target changes between the steps that share it.
  const avoid = useMemo(
    () => avoidElements(element, stepIndex, fileRowId),
    [element, stepIndex, fileRowId],
  )
  const subscribe = useCallback(
    (onGeometryChange: () => void) => {
      if (!element) return () => {}
      const observer = new ResizeObserver(onGeometryChange)
      observer.observe(element)
      window.addEventListener("resize", onGeometryChange)
      // Capture phase, so a scroll in any ancestor counts, not just the window.
      window.addEventListener("scroll", onGeometryChange, true)
      const viewport = window.visualViewport
      viewport?.addEventListener("resize", onGeometryChange)
      const stopMoveObserver =
        typeof IntersectionObserver === "function"
          ? observeAnchorMove(element, onGeometryChange)
          : null
      return () => {
        observer.disconnect()
        window.removeEventListener("resize", onGeometryChange)
        window.removeEventListener("scroll", onGeometryChange, true)
        viewport?.removeEventListener("resize", onGeometryChange)
        stopMoveObserver?.()
      }
    },
    [element],
  )
  const serialized = useSyncExternalStore(
    subscribe,
    () => readSpotlight(element, avoid, TOUR_STEPS[stepIndex]?.ring),
    () => "",
  )
  return useMemo(() => parseSpotlight(serialized), [serialized])
}

function hasSeenTour(seenKey: string): boolean {
  try {
    return window.localStorage.getItem(seenKey) === "1"
  } catch {
    return false
  }
}

function rememberTourSeen(seenKey: string): void {
  try {
    window.localStorage.setItem(seenKey, "1")
  } catch {
    // Best-effort: a blocked localStorage just means the tour may show again.
  }
}

// An anchor is usable only if it is actually on screen: not under a hidden
// ancestor (e.g. a collapsed Files pane), and laid out with real geometry.
// Otherwise a discoverable-but-invisible anchor renders an unusable first step
// and gets marked seen. The `[hidden]` check is reliable everywhere; the
// geometry check (offsetParent + rect) is a browser signal, so it is skipped
// when the environment performs no layout at all (jsdom), where a zero rect is
// not evidence of hiding.
function isAnchorDisplayed(element: HTMLElement): boolean {
  if (element.closest("[hidden]")) return false
  if (element.offsetParent !== null) return true
  if (element.ownerDocument.documentElement.clientHeight === 0) return true
  const rect = element.getBoundingClientRect()
  return rect.width > 0 || rect.height > 0
}

// Records the seen-flag only once a visible tour popover has actually mounted, so
// a step whose anchor never displays cannot permanently mark the tour seen before
// it was usable.
function TourSeenOnShow({ seenKey }: { seenKey: string }) {
  useMountEffect(() => rememberTourSeen(seenKey))
  return null
}

export function CoworkTour({
  ref,
  seenKey,
  onTerminate,
  onPrepareFile,
  fileRowId = null,
  fileName = "",
  draftDirty = false,
  onDoItStep,
  fileAvailable = true,
  outputAvailable = true,
  linkingRequired = true,
}: {
  ref?: Ref<CoworkTourHandle>
  seenKey: string
  onTerminate?: (reason: CoworkTourTerminationReason) => void
  // Opens the demonstrated output, or keeps it open, without a candidate open.
  onPrepareFile?: () => Promise<boolean>
  // The demonstrated output's Files-panel row: the open step's anchor and its copy.
  fileRowId?: string | null
  fileName?: string
  // Whether the demonstrated output has unsaved edits, which is what releases
  // the edit step's Next.
  draftDirty?: boolean
  // Reports which do-it step is live so the workspace can route the row click,
  // hold the editor's Save, and discard the demo draft on the way out.
  onDoItStep?: (step: DoItStep | null) => void
  // Whether the open step and the edit step can run.
  fileAvailable?: boolean
  outputAvailable?: boolean
  linkingRequired?: boolean
}) {
  // Lazy initializer reads localStorage on the client mount (no Effect). The
  // popup is portaled and client-only, so an SSR/client difference produces no
  // inline DOM to mismatch during hydration.
  const [stepIndex, setStepIndex] = useState<number | null>(() => (hasSeenTour(seenKey) ? null : 0))
  // Which step anchors are actually displayed, resolved to their elements. Read
  // once after mount — the workspace anchors render in the same commit, so they
  // are only observable after it. Steps whose anchor is absent OR hidden are
  // skipped, so Base UI never renders an unpositioned/invisible popup that could
  // still steal focus.
  const [presentSteps, setPresentSteps] = useState<readonly PresentStep[]>([])
  const [preparing, setPreparing] = useState(false)
  const [prepareError, setPrepareError] = useState(false)
  // The open step's file is on screen, which is what gives the step its Next.
  const [fileOpened, setFileOpened] = useState(false)
  const dismissed = useRef(false)
  const restoreNextFocus = useRef(false)
  const focusNext = useCallback((button: HTMLButtonElement | null) => {
    if (button && !preparing && restoreNextFocus.current) {
      restoreNextFocus.current = false
      button.focus({ preventScroll: true })
    }
  }, [preparing])
  useMountEffect(() => {
    const steps = TOUR_STEPS.flatMap<PresentStep>((step, index) => {
      if (step.doIt === "open-file" && !fileAvailable || step.doIt === "edit-output" && !outputAvailable) return []
      const element = document.getElementById(stepTargetId(index, fileRowId))
      if (prepares(step) && onPrepareFile) return [{ index, element: null }]
      return element instanceof HTMLElement && isAnchorDisplayed(element) ? [{ index, element }] : []
    })
    setPresentSteps(steps)
    dismissed.current = false
    const first = steps[0]
    if (stepIndex !== null && first) onDoItStep?.(TOUR_STEPS[first.index].doIt ?? null)
    return () => {
      dismissed.current = true
      onDoItStep?.(null)
    }
  })

  const remaining = stepIndex === null ? [] : presentSteps.filter((entry) => entry.index >= stepIndex)
  const active = remaining[0] ?? null
  const nextIndex = remaining[1]?.index ?? null
  const { spot: spotlightBox, ring: ringBox, corners } = useSpotlightBox(active?.element ?? null, active?.index ?? -1, fileRowId)
  // The dim and its lit edge share one box and corners, so the edge never crosses it.
  const spotlightStyle = {
    left: spotlightBox.left,
    top: spotlightBox.top,
    width: spotlightBox.width,
    height: spotlightBox.height,
    ...corners,
  }

  const dismiss = (reason: CoworkTourTerminationReason) => {
    dismissed.current = true
    rememberTourSeen(seenKey)
    setStepIndex(null)
    onDoItStep?.(null)
    onTerminate?.(reason)
  }
  const advance = async () => {
    if (nextIndex === null) {
      dismiss("completed")
      return
    }
    const next = TOUR_STEPS[nextIndex]
    if (prepares(next) && onPrepareFile) {
      restoreNextFocus.current = true
      setPreparing(true)
      setPrepareError(false)
      const ready = await onPrepareFile().catch(() => false)
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()))
      if (dismissed.current) return
      const element = ready ? document.getElementById(stepTargetId(nextIndex, fileRowId)) : null
      if (!(element instanceof HTMLElement) || !isAnchorDisplayed(element)) {
        setPrepareError(true)
        setPreparing(false)
        return
      }
      element.scrollIntoView({ block: "nearest", inline: "nearest" })
      // The edit step is the candidate's to type in, so the caret starts there
      // rather than on the step's own control.
      if (next.doIt === "edit-output") {
        restoreNextFocus.current = false
        focusOutputBodyEnd(element)
      }
      setPresentSteps((steps) => steps.map((entry) => entry.index === nextIndex ? { index: nextIndex, element } : entry))
      setPreparing(false)
    }
    const upcoming = presentSteps.find((entry) => entry.index === nextIndex)?.element
    upcoming?.scrollIntoView({ block: "nearest", inline: "nearest" })
    setStepIndex(nextIndex)
    onDoItStep?.(next.doIt ?? null)
    // The open step has no control of its own until the file is open, so the
    // control the candidate just pressed goes away and the popup's own fallback
    // puts the keyboard on Skip — one press from ending the tour. Take it back to
    // the row the step asks them to open, the way the edit step takes it to the
    // editor. After the commit, so it lands second.
    if (next.doIt === "open-file") {
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()))
      if (dismissed.current) return
      upcoming?.focus({ preventScroll: true })
    }
  }
  // The open step's action: the click the workspace routes here from the
  // spotlighted row, and the Retry the step shows if that open fails. The step
  // does not move on by itself: the file stays on screen until the candidate
  // presses the Next it now shows, which takes the keyboard.
  const openFileStep = async () => {
    if (preparing) return
    if (onPrepareFile) {
      setPreparing(true)
      setPrepareError(false)
      const opened = await onPrepareFile().catch(() => false)
      if (dismissed.current) return
      if (!opened) {
        setPrepareError(true)
        setPreparing(false)
        return
      }
      setPreparing(false)
    }
    restoreNextFocus.current = true
    setFileOpened(true)
  }
  useImperativeHandle(ref, () => ({ openFile: () => void openFileStep() }))

  if (active === null) return null
  const step = TOUR_STEPS[active.index]
  const doIt = step.doIt ?? null
  const isLast = nextIndex === null
  const position = presentSteps.length - remaining.length + 1
  // The open step carries no control of its own until its file is open: the
  // candidate opens it from the spotlighted row, and Next appears once it is on
  // screen. A failed open is the exception — Retry takes the empty slot.
  const opensFile = doIt === "open-file" && !fileOpened
  const showsPrimary = !opensFile || prepareError
  const primaryLabel = prepareError ? "Retry" : isLast ? "Done" : "Next"
  // The edit step holds Next until the candidate has typed something.
  const primaryDisabled = preparing || (doIt === "edit-output" && !draftDirty)

  return (
    <Popover
      open
      // Traps focus inside the popup (Base UI arms the trap for a non-false
      // modal once a Close part is present) without the scroll lock `true`
      // would add. It also aria-hides the workspace behind the dim, which is
      // what we want for the seconds a pointer step is up: the spotlight is the
      // only thing to act on, by pointer, keyboard, or screen reader alike. A
      // do-it step drops both, because the candidate has to reach the
      // spotlighted row or the editor; Escape still closes.
      modal={doIt ? false : "trap-focus"}
      onOpenChange={(open, details) => {
        // Escape (DESIGN.md §5) and the Skip control end the tour. Every other
        // close reason — notably an outside press, which the backdrop absorbs —
        // is ignored so a stray click can neither advance nor silently end it.
        if (!open && details.reason === "escape-key") dismiss("escaped")
        if (!open && details.reason === "close-press") dismiss("skipped")
      }}
    >
      <PopoverBackdrop className={doIt ? "overflow-hidden pointer-events-none" : "overflow-hidden"}>
        {/* The cut-out paints nothing itself; its spread shadow is the dim, so
            the anchored element stays crisp while the rest of the workspace —
            the timebox included — reads through at partial opacity. */}
        <div
          data-cowork-tour-spotlight
          className="absolute rounded-[var(--radius-card)] opacity-45 shadow-[0_0_0_9999px_var(--color-heading)] transition-all duration-[180ms] ease-in-out motion-reduce:transition-none"
          style={spotlightStyle}
        />
        {/* The dim carries 45% opacity, so the edge is a full-opacity sibling
            on the same box, inset so it stays inside the cut-out. */}
        <div
          aria-hidden="true"
          data-cowork-tour-ring
          className="pointer-events-none absolute rounded-[var(--radius-card)] shadow-[inset_0_0_0_2px_var(--color-accent)] transition-all duration-[180ms] ease-in-out motion-reduce:transition-none"
          style={spotlightStyle}
        />
        {ringBox ? (
          <div aria-hidden="true" data-cowork-tour-control-ring className="pointer-events-none absolute rounded-full shadow-[0_0_0_2px_var(--color-accent)]" style={ringBox} />
        ) : null}
        {/* A do-it step's dim lets presses through, so these four take back
            everything around the spotlight. They hang off the same box, so they
            follow the anchor exactly as the cut-out does. */}
        {doIt ? (
          <>
            <div aria-hidden="true" data-cowork-tour-shield="top" className="pointer-events-auto absolute inset-x-0 top-0" style={{ height: Math.max(0, spotlightBox.top) }} />
            <div aria-hidden="true" data-cowork-tour-shield="bottom" className="pointer-events-auto absolute inset-x-0 bottom-0" style={{ top: spotlightBox.top + spotlightBox.height }} />
            <div aria-hidden="true" data-cowork-tour-shield="left" className="pointer-events-auto absolute left-0" style={{ top: spotlightBox.top, height: spotlightBox.height, width: Math.max(0, spotlightBox.left) }} />
            <div aria-hidden="true" data-cowork-tour-shield="right" className="pointer-events-auto absolute right-0" style={{ top: spotlightBox.top, height: spotlightBox.height, left: spotlightBox.left + spotlightBox.width }} />
          </>
        ) : null}
      </PopoverBackdrop>
      <PopoverContent
        // The resolved element, never a getter: Base UI wraps a function anchor
        // in a stable callback, so its positioner would stay pinned to whichever
        // element the first step resolved.
        anchor={active.element}
        side={step.side}
        align="center"
        role="dialog"
        aria-label="Workspace tour"
        className="gap-3.5 p-4 shadow-[var(--shadow-deep)]"
      >
        <PopoverArrow />
        <TourSeenOnShow seenKey={seenKey} />
        <p className="text-[15px] leading-[1.45] text-[var(--color-heading)]">{step.targetId === "cowork-tour-deliverables" && !linkingRequired ? "Your deliverables are listed here. Submit before the timer runs out." : step.body.replace("{file}", fileName)}</p>
        {prepareError ? <p role="alert" className="text-[14px] text-[var(--color-ruby)]">The file could not be opened. Retry or skip the tour.</p> : null}
        {preparing ? <span role="status" className="text-[14px] text-[var(--color-body)]">Opening file…</span> : null}
        <div className="flex items-center justify-between gap-2">
          {/* A Close part, not a plain button: its presence is what arms Base
              UI's focus trap, and closing by press is a reason we honour. */}
          <PopoverClose render={<Button type="button" variant="quiet" size="sm" />}>Skip tour</PopoverClose>
          <div className="flex items-center gap-2">
            <span className="text-[12px] tabular-nums text-[var(--color-muted)]">
              {position} of {presentSteps.length}
            </span>
            {showsPrimary ? (
              <Button
                ref={focusNext}
                type="button"
                variant="dark"
                size="sm"
                disabled={primaryDisabled}
                onClick={() => {
                  if (opensFile) void openFileStep()
                  else void advance()
                }}
              >
                {primaryLabel}
              </Button>
            ) : null}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  )
}
