"use client"

import { useCallback, useRef, useState } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"

import { focusOutputBodyEnd } from "./output-body"

// The attempt-1 tour's steps and the state that moves through them. Split from
// cowork-tour.tsx, which renders the live step and may not grow (file-size
// baseline).

export type DoItStep = "open-file" | "edit-output"

export type TourStep = {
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

export const TOUR_STEPS: readonly TourStep[] = [
  { targetId: "cowork-tour-task", body: "Read the task here.", side: "right" },
  { targetId: "cowork-tour-files", body: "All the files you need are here.", side: "left" },
  // Anchored on the output's own row, so {file} is that row's display name.
  { targetId: "", body: "Click {file} to open it.", side: "left", doIt: "open-file" },
  { targetId: "cowork-tour-preview", body: "You can make changes manually too! Try typing something.", side: "left", doIt: "edit-output" },
  { targetId: "cowork-tour-composer", body: COMPOSER_STEP_TEXT, side: "top", ring: "[data-cowork-tour-attach]" },
  { targetId: "cowork-tour-resize", body: "Drag the dividers to resize any panel.", side: "right" },
  // Last step: one anchor over the Deliverables list and the Submit footer.
  { targetId: "cowork-tour-deliverables", body: "Link a finished output to each deliverable, then Submit before the timer runs out.", side: "right" },
]

// The edit step's second line while it holds Next (owner's wording, L773).
export const EDIT_STEP_WAIT_TEXT = "Type in the file to continue."

// The open step's anchor is a Files-panel row, so its id is only known at
// runtime; every other step carries its own.
export function stepTargetId(index: number, fileRowId: string | null): string {
  const step = TOUR_STEPS[index]
  if (!step) return ""
  return step.doIt === "open-file" ? fileRowId ?? "" : step.targetId
}

// The live step's text. With nothing left to link, the last step only points
// at the deliverables.
export function stepBody(step: TourStep, fileName: string, linkingRequired: boolean): string {
  return step.targetId === "cowork-tour-deliverables" && !linkingRequired ? "Your deliverables are listed here. Submit before the timer runs out." : step.body.replace("{file}", fileName)
}

// The step's own control. The open step carries none: the candidate opens the
// file from the spotlighted row, and the tour moves on to the edit step by
// itself once the file is on screen (L775). Without an edit step, Next appears
// on the open file instead. A failed open is the exception — Retry takes the
// empty slot. The edit step holds Next until the candidate has typed something.
export function primaryControl({
  doIt,
  isLast,
  fileOpened,
  preparing,
  prepareError,
  draftDirty,
}: {
  doIt: DoItStep | null
  isLast: boolean
  fileOpened: boolean
  preparing: boolean
  prepareError: boolean
  draftDirty: boolean
}) {
  const opensFile = doIt === "open-file" && !fileOpened
  if (opensFile && !prepareError) return null
  return {
    opensFile,
    label: prepareError ? "Retry" : isLast ? "Done" : "Next",
    disabled: preparing || waitsForTyping(doIt, draftDirty),
  }
}

// Whether the edit step is holding Next for the candidate's first edit.
export function waitsForTyping(doIt: DoItStep | null, draftDirty: boolean): boolean {
  return doIt === "edit-output" && !draftDirty
}

// While the edit step holds Next, a press anywhere in its popup, the held Next
// included, keeps the caret in the file instead of taking focus to the popup:
// the caret goes to the end of the file body, so the keys typed next still
// reach the file (L773). The press is a mousedown, the event whose default
// action moves focus.
export function keepCaretInFile(event: { preventDefault: () => void }, anchor: HTMLElement | null): void {
  event.preventDefault()
  if (anchor) focusOutputBodyEnd(anchor)
}

// A step the tour opens the file for before showing it. The open step is not
// one: opening the file is the candidate's own action.
function prepares(step: TourStep): boolean {
  return step.doIt === "edit-output"
}

type PresentStep = { index: number; element: HTMLElement | null }
// The tour ends only when its last step is finished (L749). The API also takes
// "skipped" and "escaped", which no client sends any more.
export type TourTerminationReason = "completed"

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
// Otherwise a discoverable-but-invisible anchor renders an unusable first step.
// The `[hidden]` check is reliable everywhere; the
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

// How long a step the tour opened the file for waits for its anchor once the
// open reports the file ready. The viewer code is loaded before the open
// resolves, so only the render of the opened file is left, and on a busy
// machine that render can come after the next frame. One second covers a slow
// first render several times over, and a real failure still shows Retry within
// a second of the open.
export const ANCHOR_WAIT_MS = 1000

function nextFrame(): Promise<number> {
  return new Promise((resolve) => window.requestAnimationFrame(resolve))
}

// The anchor once it is displayed, checked once per frame. Null when
// ANCHOR_WAIT_MS of frames pass without it, or when the tour is dismissed.
async function displayedAnchor(id: string, dismissed: { current: boolean }): Promise<HTMLElement | null> {
  const start = await nextFrame()
  for (let now = start; !dismissed.current; now = await nextFrame()) {
    const element = document.getElementById(id)
    if (element instanceof HTMLElement && isAnchorDisplayed(element)) return element
    if (now - start >= ANCHOR_WAIT_MS) return null
  }
  return null
}

// Which step is live, and the handlers that move the tour on or end it.
export function useTourSteps({
  seenKey,
  onTerminate,
  onNothingToShow,
  onPrepareFile,
  fileRowId,
  onDoItStep,
  fileAvailable,
  outputAvailable,
}: {
  seenKey: string
  onTerminate?: (reason: TourTerminationReason) => void
  // The tour mounted with nothing to show: it was finished already and the
  // deadline has not landed yet, or no step's anchor is on screen. It never
  // ends, so it reports this instead.
  onNothingToShow?: () => void
  onPrepareFile?: () => Promise<boolean>
  fileRowId: string | null
  onDoItStep?: (step: DoItStep | null) => void
  fileAvailable: boolean
  outputAvailable: boolean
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
  // The open step's file is on screen with no edit step to move on to, which is
  // what gives the step its Next.
  const [fileOpened, setFileOpened] = useState(false)
  const dismissed = useRef(false)
  const restoreNextFocus = useRef(false)
  // Set while the open step's keyboard move to its row is still waiting on its
  // frames. A row open in those frames cancels it, so the move cannot pull the
  // keyboard back out of the file after the tour has moved on (L775).
  const rowFocusPending = useRef(false)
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
    else onNothingToShow?.()
    return () => {
      dismissed.current = true
      onDoItStep?.(null)
    }
  })

  const remaining = stepIndex === null ? [] : presentSteps.filter((entry) => entry.index >= stepIndex)
  const active = remaining[0] ?? null
  const nextIndex = remaining[1]?.index ?? null

  // The seen flag is written here only, so a reload during the tour shows it
  // again from its first step (L751).
  const finish = () => {
    dismissed.current = true
    rememberTourSeen(seenKey)
    setStepIndex(null)
    onDoItStep?.(null)
    onTerminate?.("completed")
  }
  // fileOpen: the open step has just opened the file the edit step needs. Its
  // opener belongs to the render before the open, so it is not asked again.
  const advance = async (fileOpen = false) => {
    if (nextIndex === null) {
      finish()
      return
    }
    const next = TOUR_STEPS[nextIndex]
    if (prepares(next) && onPrepareFile) {
      restoreNextFocus.current = true
      setPreparing(true)
      setPrepareError(false)
      const ready = fileOpen || await onPrepareFile().catch(() => false)
      // A file that did not open fails after one frame. An open file can still
      // be a render away from the screen, so its anchor gets ANCHOR_WAIT_MS.
      let element: HTMLElement | null = null
      if (ready) element = await displayedAnchor(stepTargetId(nextIndex, fileRowId), dismissed)
      else await nextFrame()
      if (dismissed.current) return
      if (!element) {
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
    // control the candidate just pressed goes away and the keyboard would fall
    // back to the popup. Take it to the row the step asks them to open, the way
    // the edit step takes it to the editor. Two frames after the commit: Base UI
    // gives the popup focus back one frame after the pressed control goes
    // (restoreFocus "popup"), and the row has to land after that.
    if (next.doIt === "open-file") {
      rowFocusPending.current = true
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()))
      await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()))
      if (dismissed.current || !rowFocusPending.current) return
      rowFocusPending.current = false
      upcoming?.focus({ preventScroll: true })
    }
  }
  // The open step's action: the click the workspace routes here from the
  // spotlighted row, and the Retry the step shows if that open fails. Once the
  // file is on screen the tour moves on to the edit step by itself, the way
  // Next does on other steps, so the edit step arrives with the caret in the
  // file (L775). Advance raises the preparing flag again in the same task, so
  // the popup keeps its "Opening file…" line until the edit step replaces it.
  // Without an edit step (no direct edit), the next step would close the file
  // the candidate just opened, so the step waits on the Next it now shows.
  const openFileStep = async () => {
    if (preparing) return
    rowFocusPending.current = false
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
    if (nextIndex !== null && prepares(TOUR_STEPS[nextIndex])) {
      await advance(true)
      return
    }
    restoreNextFocus.current = true
    setFileOpened(true)
  }
  // After a failed open: on to the next step that does not need the file, or
  // the end of the tour when none is left.
  const passFileSteps = () => {
    const following = remaining.find((entry) => entry.index > (active?.index ?? -1) && !TOUR_STEPS[entry.index].doIt)
    setPrepareError(false)
    if (!following) {
      finish()
      return
    }
    following.element?.scrollIntoView({ block: "nearest", inline: "nearest" })
    setStepIndex(following.index)
    onDoItStep?.(null)
  }

  return {
    active,
    isLast: nextIndex === null,
    position: presentSteps.length - remaining.length + 1,
    total: presentSteps.length,
    preparing,
    prepareError,
    fileOpened,
    focusNext,
    advance,
    openFileStep,
    passFileSteps,
  }
}
