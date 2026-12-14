"use client"

import { useRef, useState } from "react"
import type { QueryClient, QueryKey } from "@tanstack/react-query"

import {
  isCandidateSessionPaused,
  isCandidateSessionTimeExpired,
  type SessionTimebox,
} from "@/lib/aiw/candidate-client"

import type { CoworkWorkspaceApi } from "./cowork-workspace"
import type { WorkspaceBackendState } from "./cowork-workspace-backend"
import type { useTimeUpDialog } from "./time-up-dialog"
import type { ConversationTurnsState } from "./use-conversation-turns"
import type { OpenArtifactReadsState } from "./use-open-artifact-reads"
import type { WorkspaceBackend } from "./use-workspace-backend"

export const PAUSE_FAILED_MESSAGE = "The timer did not pause. Try again."
const RESUME_FAILED_MESSAGE = "The timer did not resume. Try again."

// What the paused page needs from the clock: the session read on a reload, or
// the poll, or a pause or resume answer.
export type TimeboxClock = Pick<SessionTimebox, "timebox_state"> & {
  timebox_remaining_seconds?: SessionTimebox["timebox_remaining_seconds"]
}

// L743: the candidate pauses and resumes the timer. The server owns the clock:
// each pause or resume answer is the clock after the change, and it goes into
// the polled workspace state at once, so the top bar and the paused page read
// one source. A pause saves the open draft first and asks the server only when
// that save succeeded; a failed save keeps the session running and the file
// pane shows its own error.
export function useTimeboxPause({
  api,
  queryClient,
  workspaceQueryKey,
  backend,
  openFile,
  turns,
  timeUp,
  initialTimebox,
}: {
  api: CoworkWorkspaceApi | null
  queryClient: QueryClient
  workspaceQueryKey: QueryKey
  backend: Pick<WorkspaceBackend, "backendState" | "setBackendActionError" | "routeForwardOnTimeExpiry" | "refetchBackendState">
  openFile: Pick<OpenArtifactReadsState, "fileViewerRef">
  turns: Pick<ConversationTurnsState, "effectiveResponding" | "savingDraftBeforeSend">
  timeUp: Pick<ReturnType<typeof useTimeUpDialog>, "submitting">
  // The clock from the session read, so a reload while paused shows the
  // paused page before the first poll answers.
  initialTimebox?: TimeboxClock
}) {
  const { backendState, setBackendActionError, routeForwardOnTimeExpiry, refetchBackendState } = backend
  const { fileViewerRef } = openFile
  const progress = backendState?.progress
  const [pending, setPending] = useState<"pause" | "resume" | null>(null)
  const [answered, setAnswered] = useState<SessionTimebox | null>(null)
  const [resumeError, setResumeError] = useState<string | null>(null)
  const [savesRunning, setSavesRunning] = useState(0)
  // The composer reports a dictation that records or transcribes: a pause
  // would leave its Stop under the paused page with the microphone on.
  const [dictationBusy, setDictationBusy] = useState(false)
  const focusPauseOnMount = useRef(false)
  const clock: TimeboxClock | undefined = progress ?? answered ?? initialTimebox
  const paused = clock?.timebox_state === "paused"

  // A poll that started before the change would answer with the old clock, so
  // it is cancelled before the answer goes in.
  const adopt = async (timebox: SessionTimebox) => {
    await queryClient.cancelQueries({ queryKey: workspaceQueryKey })
    queryClient.setQueryData<WorkspaceBackendState>(workspaceQueryKey, (state) =>
      state ? { ...state, progress: { ...state.progress, ...timebox } } : state,
    )
    setAnswered(timebox)
  }

  // The resets are mirrored on both paths instead of a finally clause, which
  // React Compiler cannot lower.
  const pause = async () => {
    if (pending || !api?.pauseTimebox) return
    setPending("pause")
    try {
      const save = fileViewerRef.current?.saveDraft()
      if (save && !(await save)) {
        setPending(null)
        return
      }
      const timebox = await api.pauseTimebox()
      await adopt(timebox)
      setPending(null)
    } catch (caught) {
      setPending(null)
      if (isCandidateSessionTimeExpired(caught)) {
        routeForwardOnTimeExpiry()
        return
      }
      // Paused already, from another tab: the re-read shows the paused page.
      if (!isCandidateSessionPaused(caught)) setBackendActionError(PAUSE_FAILED_MESSAGE)
      void refetchBackendState()
    }
  }

  const resume = async () => {
    if (pending || !api?.resumeTimebox) return
    setPending("resume")
    setResumeError(null)
    try {
      const timebox = await api.resumeTimebox()
      focusPauseOnMount.current = true
      await adopt(timebox)
      setPending(null)
    } catch (caught) {
      setPending(null)
      if (isCandidateSessionTimeExpired(caught)) {
        routeForwardOnTimeExpiry()
        return
      }
      setResumeError(RESUME_FAILED_MESSAGE)
      void refetchBackendState()
    }
  }

  // Counts the file saves and restores that run, so a pause does not start
  // under one.
  const trackSave = async <T,>(run: () => Promise<T>): Promise<T> => {
    setSavesRunning((count) => count + 1)
    try {
      const result = await run()
      setSavesRunning((count) => count - 1)
      return result
    } catch (caught) {
      setSavesRunning((count) => count - 1)
      throw caught
    }
  }

  // After Resume the pause button mounts again with the new deadline and
  // takes the focus the Resume button had.
  const pauseButtonRef = (node: HTMLButtonElement | null) => {
    if (!node || !focusPauseOnMount.current) return
    focusPauseOnMount.current = false
    node.focus()
  }

  // A pause waits for an assistant turn, a save, a dictation, a submit, or a
  // pause or resume that runs.
  const pauseDisabled =
    pending !== null ||
    turns.effectiveResponding ||
    turns.savingDraftBeforeSend ||
    Boolean(backendState?.conversation.active_turn) ||
    savesRunning > 0 ||
    dictationBusy ||
    timeUp.submitting

  return {
    paused,
    remainingSeconds: clock?.timebox_remaining_seconds ?? null,
    pending,
    resumeError,
    pause,
    resume,
    trackSave,
    setDictationBusy,
    // The pause button's props on the top bar.
    topBar: {
      onPause: api?.pauseTimebox ? () => void pause() : undefined,
      pauseDisabled,
      pausing: pending === "pause",
      pauseButtonRef,
    },
  }
}
