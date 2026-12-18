"use client"

import { useCallback, useImperativeHandle, useMemo, useSyncExternalStore, type Ref } from "react"

import { Button } from "@/components/ui/button"
import { Popover, PopoverArrow, PopoverClose, PopoverContent } from "@/components/ui/popover"

import { TourBackdrop } from "./tour-backdrop"
import { parseSpotlight, readSpotlight, type Spotlight } from "./tour-spotlight"
import {
  EDIT_STEP_WAIT_TEXT,
  keepCaretInFile,
  primaryControl,
  stepBody,
  stepTargetId,
  TOUR_STEPS,
  useTourSteps,
  type DoItStep,
  type TourTerminationReason,
  waitsForTyping,
} from "./tour-steps"

// Attempt-1 onboarding coach marks (owner findings 2026-08-24). Shown once at the
// start of attempt 1 only; the parent renders it only when the attempt is
// eligible. A spotlight backdrop dims the workspace around the anchored element
// and swallows outside presses, and the popup traps focus, so the tour ends only
// when the candidate finishes its last step (L749: no Skip control, and Escape
// does not end it) — never by a stray click, and the workspace behind the dim is
// reachable by neither pointer nor keyboard while it is open. The dim is partial so the timebox stays readable underneath. A
// localStorage flag (namespaced per attempt session) suppresses re-showing. Copy
// is terse by candidate-surface convention and owner-reviewed before deploy.
//
// Two steps are "do-it" steps (owner decision 2026-09-19): the candidate opens
// a deliverable and types in Work themselves. On those the dim lets the pointer
// through to the spotlighted anchor — four shields swallow everything else — and
// the popup drops its focus trap so the row and the editor are reachable. Both
// work on the same output (L183): the open step leaves it on screen and moves on
// to the edit step by itself once it is open (L775).

export { COMPOSER_STEP_TEXT } from "./tour-steps"
export type CoworkTourTerminationReason = TourTerminationReason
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

export function CoworkTour({
  ref,
  seenKey,
  onTerminate,
  onNothingToShow,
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
  onNothingToShow?: () => void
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
  const { active, isLast, position, total, preparing, prepareError, fileOpened, focusNext, advance, openFileStep, passFileSteps } =
    useTourSteps({ seenKey, onTerminate, onNothingToShow, onPrepareFile, fileRowId, onDoItStep, fileAvailable, outputAvailable })
  const spotlight = useSpotlightBox(active?.element ?? null, active?.index ?? -1, fileRowId)
  useImperativeHandle(ref, () => ({ openFile: () => void openFileStep() }))

  if (active === null) return null
  const step = TOUR_STEPS[active.index]
  const doIt = step.doIt ?? null
  const primary = primaryControl({ doIt, isLast, fileOpened, preparing, prepareError, draftDirty })
  const waiting = waitsForTyping(doIt, draftDirty)

  return (
    <Popover
      open
      // Traps focus inside the popup (Base UI arms the trap for a non-false
      // modal once a Close part is present) without the scroll lock `true`
      // would add. It also aria-hides the workspace behind the dim, which is
      // what we want for the seconds a pointer step is up: the spotlight is the
      // only thing to act on, by pointer, keyboard, or screen reader alike. A
      // do-it step drops both, because the candidate has to reach the
      // spotlighted row or the editor. No onOpenChange: no close reason —
      // Escape, an outside press — ends the tour or moves it on.
      modal={doIt ? false : "trap-focus"}
    >
      <TourBackdrop doIt={doIt !== null} spotlight={spotlight} />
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
        onMouseDown={waiting ? (event) => keepCaretInFile(event, active.element) : undefined}
      >
        <PopoverArrow />
        <p className="text-[15px] leading-[1.45] text-[var(--color-heading)]">{stepBody(step, fileName, linkingRequired)}</p>
        {waiting ? <p className="text-[14px] text-[var(--color-body)]">{EDIT_STEP_WAIT_TEXT}</p> : null}
        {prepareError ? <p role="alert" className="text-[14px] text-[var(--color-ruby)]">The file could not be opened. Retry or go to the next step.</p> : null}
        {preparing ? <span role="status" className="text-[14px] text-[var(--color-body)]">Opening file…</span> : null}
        <div className="flex items-center justify-end gap-2">
          <span className="text-[12px] tabular-nums text-[var(--color-muted)]">
            {position} of {total}
          </span>
          {/* A failed open passes over the steps that need the file, so the
              candidate is never left without a way on. */}
          {prepareError ? (
            <Button type="button" variant="quiet" size="sm" onClick={passFileSteps}>
              Next
            </Button>
          ) : null}
          {primary ? (
            // A Close part, not a plain button: its presence is what arms Base
            // UI's focus trap. Its own close is prevented, so it only moves the
            // tour on. Every step without a do-it action shows this control.
            <PopoverClose
              ref={focusNext}
              render={<Button type="button" variant="dark" size="sm" />}
              disabled={primary.disabled}
              onClick={(event) => {
                event.preventBaseUIHandler()
                if (primary.opensFile) void openFileStep()
                else void advance()
              }}
            >
              {primary.label}
            </PopoverClose>
          ) : null}
        </div>
      </PopoverContent>
    </Popover>
  )
}
