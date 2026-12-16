"use client"

import { useMemo, useRef, useState, useSyncExternalStore, type MouseEvent } from "react"
import { flushSync } from "react-dom"

import { motion } from "@/design/tokens"
import {
  isCandidateSessionPaused,
  isCandidateSessionTimeExpired,
} from "@/lib/aiw/candidate-client"
import type { CoworkArtifact, CoworkTask, CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"

import { ARTIFACT_VIEW_NOT_RECORDED_MESSAGE } from "./active-file-pane"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { preloadFileViewerPane } from "./load-file-viewer-pane"
import { readTaskEmail } from "./task-email"
import type { ArtifactOpenOptions } from "./use-open-artifact-actions"

// pending: the email has not been opened; the notification shows once it may.
// window: the email shows in the middle of the chat. row: a message went out
// first, so the email waits as one row at the top of the thread. done: the
// email opened in the file pane, or the flow does not apply.
type TaskEmailPhase = "pending" | "window" | "row" | "done"

// What the chat shows. reserve keeps the notification's place in the centred
// chat while it may not show yet (the workspace loads, the tour runs, the page
// is paused), so its arrival moves nothing.
export type TaskEmailDisplay = "reserve" | "note" | "window" | "row"

// The pause before the notification arrives (the approved mock-up, 11 Dec 2026).
const ARRIVAL_DELAY_MS = 700

const subscribeToNothing = () => () => {}

function readOpened(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "1"
  } catch {
    return false
  }
}

function rememberOpened(key: string): void {
  try {
    window.localStorage.setItem(key, "1")
  } catch {
    // Best-effort: a blocked localStorage means a fresh reload can show the notification again.
  }
}

function reducedMotion(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches
}

// The notification rises in after a short pause. A ref callback, so it plays
// once each time the notification mounts; under reduced motion it just shows.
export function playTaskEmailArrival(node: HTMLElement | null): void {
  if (!node || reducedMotion()) return
  node.animate(
    [{ opacity: 0, transform: "translateY(16px)" }, { opacity: 1, transform: "none" }],
    { duration: motion.duration.drawer, delay: ARRIVAL_DELAY_MS, easing: motion.easing.enter, fill: "backwards" },
  )
}

// The assistant row and the composer after the email's place in the centred
// chat. They move with the email, so one motion carries the change.
function groupAfter(slot: HTMLElement): HTMLElement[] {
  const group: HTMLElement[] = []
  for (let node = slot.nextElementSibling; node; node = node.nextElementSibling) {
    if (node instanceof HTMLElement) group.push(node)
  }
  return group
}

function shiftGroup(group: HTMLElement[], tops: number[]): void {
  group.forEach((node, index) => {
    const distance = tops[index] - node.getBoundingClientRect().top
    if (Math.abs(distance) < 1 || !node.isConnected) return
    node.animate([{ transform: `translateY(${distance}px)` }, { transform: "none" }], {
      duration: motion.duration.drawer,
      easing: motion.easing.standard,
    })
  })
}

// A copy of what leaves, faded out where it was, while the new layout shows at
// once under it. Frames are dropped from the copy: it must not load a source.
function fadeCopy(node: Element): void {
  const rect = node.getBoundingClientRect()
  const ghost = node.cloneNode(true) as HTMLElement
  ghost.querySelectorAll("iframe").forEach((frame) => frame.remove())
  ghost.removeAttribute("id")
  ghost.setAttribute("aria-hidden", "true")
  ghost.setAttribute("inert", "")
  Object.assign(ghost.style, {
    position: "fixed",
    margin: "0",
    zIndex: "5",
    pointerEvents: "none",
    left: `${rect.left}px`,
    top: `${rect.top}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
  })
  ;(node.closest("[data-register]") ?? document.body).append(ghost)
  const fade = ghost.animate([{ opacity: 1 }, { opacity: 0 }], {
    duration: motion.duration.quick,
    easing: motion.easing.exit,
    fill: "forwards",
  })
  const remove = () => ghost.remove()
  void fade.finished.then(remove, remove)
}

/**
 * The task email's arrival (owner pick "B Notification", 11 Dec 2026). At the
 * start of a task whose primary source is an email, the centred chat shows a
 * notification from its sender; a click turns it into the email in the middle,
 * and its redirect button opens the email in the file pane and clears the
 * middle. A message sent before that turns it into one row at the top of the
 * thread. It shows on a fresh session only: never during the tour, or after a
 * reload once a message went out, an output was worked, or the email was opened
 * (a local flag, like the tour's). A workspace that is not mutable shows none
 * of it and opens nothing through it, also when it turns read-only after the
 * notification or the row showed (time up, a submit).
 */
export function useTaskEmail({
  storageKey,
  task,
  artifacts,
  backendState,
  api,
  freshSession,
  tourRunning,
  paused,
  workspaceMutable,
  openArtifact,
  focusOpenFile,
  setBackendActionError,
  routeForwardOnTimeExpiry,
  refetchBackendState,
}: {
  storageKey: string
  task: CoworkTask
  artifacts: CoworkArtifact[]
  backendState: CoworkWorkspaceBackendState | undefined
  api: CoworkWorkspaceApi | null
  freshSession: boolean
  tourRunning: boolean
  paused: boolean
  workspaceMutable: boolean
  openArtifact: (artifactId: string, title: string, options?: ArtifactOpenOptions) => void
  focusOpenFile: () => void
  setBackendActionError: (message: string | null) => void
  routeForwardOnTimeExpiry: () => void
  refetchBackendState: () => unknown
}) {
  const [phase, setPhase] = useState<TaskEmailPhase>("pending")
  const slotRef = useRef<HTMLDivElement | null>(null)
  const rowRef = useRef<HTMLButtonElement | null>(null)
  const closingRef = useRef(false)
  // Set once the email read in the middle records its open, so a later open of
  // the email (redirect, row, brief link) does not record a second one.
  const openRecordedRef = useRef(false)
  const openedKey = `aiw:task-email-opened:${storageKey}`
  const opened = useSyncExternalStore(subscribeToNothing, () => readOpened(openedKey), () => false)
  // Whether the session was fresh when the workspace first loaded. Decided once,
  // so a save or an assistant revision before the email opens does not take the
  // notification away; a reload decides again.
  const [freshAtLoad, setFreshAtLoad] = useState<boolean | null>(null)
  if (freshAtLoad === null && backendState) setFreshAtLoad(freshSession)

  const primary = task.primarySource
  const artifactId = primary ? artifacts.find((artifact) => artifact.materialId === primary.materialId)?.artifactId : undefined
  const artifact = artifactId ? backendState?.artifacts.items.find((item) => item.artifact_id === artifactId) : undefined
  // The poll keeps an unchanged artifact's identity, so the email is parsed once per revision.
  const email = useMemo(() => readTaskEmail(artifact), [artifact])

  const flowOn =
    workspaceMutable &&
    Boolean(email && artifact && primary) &&
    phase !== "done" &&
    (phase !== "pending" || (freshAtLoad === true && !opened))
  // Until the workspace loads, the place is kept for any task with a primary
  // source: the brief does not say whether that source is an email.
  const reserving = workspaceMutable && phase === "pending" && !opened && !backendState && Boolean(primary)
  const display: TaskEmailDisplay | null = !flowOn
    ? (reserving ? "reserve" : null)
    : phase === "pending"
      ? (tourRunning || paused ? "reserve" : "note")
      : phase

  // Opening the email records the open the brief link records: the detail read.
  const recordOpen = () => {
    const read = api?.getWorkspaceArtifact?.bind(api)
    if (!read || !artifactId) return
    void read(artifactId)
      .catch(() => read(artifactId))
      .catch((error: unknown) => {
        if (isCandidateSessionTimeExpired(error)) routeForwardOnTimeExpiry()
        else if (isCandidateSessionPaused(error)) void refetchBackendState()
        else setBackendActionError(ARTIFACT_VIEW_NOT_RECORDED_MESSAGE)
      })
  }

  // Step 2: the notification grows into the email in the same place.
  const openWindow = (event: MouseEvent) => {
    const slot = slotRef.current
    const note = slot?.firstElementChild
    if ((display !== "note" && display !== "row") || !slot || !note) return
    const animate = !reducedMotion()
    const from = note.getBoundingClientRect()
    const group = groupAfter(slot)
    const tops = group.map((node) => node.getBoundingClientRect().top)
    if (animate) fadeCopy(note)
    flushSync(() => setPhase("window"))
    rememberOpened(openedKey)
    openRecordedRef.current = true
    recordOpen()
    preloadFileViewerPane()
    // A keyboard press keeps focus on the email: the control it pressed is gone.
    if (event.detail === 0) slot.querySelector<HTMLElement>("[data-task-email-redirect]")?.focus({ preventScroll: true })
    const card = slot.firstElementChild
    if (!animate || !card) return
    const to = card.getBoundingClientRect()
    const inset = [from.top - to.top, to.right - from.right, to.bottom - from.bottom, from.left - to.left]
      .map((value) => `${Math.max(0, Math.round(value))}px`)
      .join(" ")
    card.animate([{ clipPath: `inset(${inset} round 12px)` }, { clipPath: "inset(0px round 12px)" }], {
      duration: motion.duration.drawer,
      easing: motion.easing.standard,
    })
    for (const part of Array.from(card.children)) {
      part.animate([{ opacity: 0 }, { opacity: 1 }], {
        duration: motion.duration.quick,
        delay: 120,
        easing: motion.easing.enter,
        fill: "backwards",
      })
    }
    shiftGroup(group, tops)
  }

  // Step 3: what shows in the middle fades out, then the email opens in the
  // file pane. Nothing stays in the middle.
  const openInViewer = (keyboard: boolean) => {
    if (closingRef.current || !flowOn || !artifactId || !primary) return
    const shown = display === "row" ? rowRef.current : display === "note" || display === "window" ? slotRef.current?.firstElementChild : null
    const openRecorded = openRecordedRef.current
    let fade: Animation | null = null
    const finish = () => {
      const slot = slotRef.current
      const group = slot ? groupAfter(slot) : []
      const tops = group.map((node) => node.getBoundingClientRect().top)
      rememberOpened(openedKey)
      flushSync(() => setPhase("done"))
      if (!reducedMotion()) shiftGroup(group, tops)
      if (keyboard) window.setTimeout(focusOpenFile, 0)
    }
    const commit = () => {
      closingRef.current = false
      let openedNow = false
      openArtifact(artifactId, primary.label, {
        openRecorded,
        onOpened: () => {
          openedNow = true
          finish()
        },
      })
      // The discard prompt holds the open: what showed comes back, and the flow
      // ends only if the prompt's confirm opens the email.
      if (!openedNow) fade?.cancel()
    }
    if (!shown || reducedMotion()) {
      commit()
      return
    }
    closingRef.current = true
    fade = shown.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: motion.duration.quick,
      easing: motion.easing.exit,
      fill: "forwards",
    })
    void fade.finished.then(commit, commit)
  }

  // A send before the email opened: the notification, or the email in the
  // middle, becomes one row at the top of the thread. The send's own motion
  // puts the chat in its bottom layout and fades the thread in.
  const toRow = () => {
    if (!flowOn || (phase !== "pending" && phase !== "window")) return
    const shown = slotRef.current?.firstElementChild
    if (shown && !reducedMotion()) fadeCopy(shown)
    setPhase("row")
  }

  // Every open of the task email from elsewhere (the brief link, a Files row, a
  // link in the thread) ends the flow the way its redirect does.
  const openTaskArtifact = (id: string, title: string) => {
    // A tour do-it step owns every Files row; openArtifact decides what a click does.
    if (id !== artifactId || tourRunning) {
      openArtifact(id, title)
      return
    }
    if (display === "note" || display === "window" || display === "row") {
      openInViewer(false)
      return
    }
    openArtifact(id, title, {
      onOpened: () => {
        rememberOpened(openedKey)
        setPhase("done")
      },
    })
  }

  return {
    display,
    email,
    artifact,
    label: primary?.label ?? "",
    slotRef,
    rowRef,
    openWindow,
    openInViewer,
    toRow,
    openTaskArtifact,
  }
}

export type TaskEmailState = ReturnType<typeof useTaskEmail>
