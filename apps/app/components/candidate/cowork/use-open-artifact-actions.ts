"use client"

import { useRef, useState } from "react"

import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import { startPerformanceMeasurement } from "@/lib/aiw/performance"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import type { CoworkWorkspaceApi } from "./cowork-workspace"
import type { ArtifactViewState, OpenArtifactReadsState } from "./use-open-artifact-reads"
import { openFilePanelSizes, type WorkspacePanels } from "./use-workspace-panels"
import { isDeckArtifact } from "./workspace-artifact-renderer"
import type { WorkspaceTourState } from "./workspace-tour"

// openRecorded: the open is already recorded (the task email read in the
// chat), so the pane shows the file from the polled list and reads no detail.
// onOpened runs once the open goes ahead; over a draft with changes that waits
// for the discard prompt's confirm, and a Keep never runs it.
export type ArtifactOpenOptions = {
  openRecorded?: boolean
  onOpened?: () => void
}

type ArtifactOpenRequest = {
  artifactId: string
  title: string
  options?: ArtifactOpenOptions
}

// The candidate's open and close of a file: a file row, a link in the thread,
// the tour's demonstration, and the discard prompt over a draft with changes.
export function useOpenArtifactActions({
  api,
  backendState,
  openFile,
  panels,
  tour,
}: {
  api: CoworkWorkspaceApi | null
  backendState: CoworkWorkspaceBackendState | undefined
  openFile: OpenArtifactReadsState
  panels: WorkspacePanels
  tour: WorkspaceTourState
}) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const {
    artifactView,
    setArtifactView,
    setArtifactDraftDirty,
    artifactDraftDirtyRef,
    liveArtifactOpenIdRef,
    liveOpenArtifactIdRef,
    shownOpenRevisionRef,
    openAttemptRef,
    resetOpenArtifactRefresh,
    refreshOpenArtifact,
    startOpenAttempt,
    attemptRead,
    readArtifact,
    readOpenHistory,
    readOpenFile,
    fileMeasurementRef,
  } = openFile
  const { setPanelOpen, resizeFilesPreservingConversation, filesPanelRef, filesButtonRef } = panels
  const { tourDoItStep, tourOutputArtifact, tourRef } = tour
  const [pendingArtifactOpen, setPendingArtifactOpen] = useState<ArtifactOpenRequest | null>(null)
  const artifactOpenSeq = useRef(0)
  const fileCloseButtonRef = useRef<HTMLButtonElement | null>(null)

  const performArtifactOpen = (artifactId: string, title: string, tourArtifact?: CandidateWorkspaceArtifact, openRecorded = false) => {
    artifactOpenSeq.current += 1
    const openId = artifactOpenSeq.current
    // A newer open cancels an open not yet on screen. A tour demonstration is
    // not a candidate open, so it is not measured.
    fileMeasurementRef.current?.measurement.end("cancelled")
    const measurement = tourArtifact ? null : startPerformanceMeasurement("workspace.file")
    fileMeasurementRef.current = measurement ? { openId, measurement } : null
    artifactDraftDirtyRef.current = false
    setArtifactDraftDirty(false)
    liveArtifactOpenIdRef.current = openId
    liveOpenArtifactIdRef.current = artifactId
    resetOpenArtifactRefresh()
    // The file list says whether a deck opens, so the pane opens at its size
    // before the detail read lands.
    const listed = tourArtifact ?? backendState?.artifacts.items.find((item) => item.artifact_id === artifactId)
    const deck = listed ? isDeckArtifact(listed) : false
    setPanelOpen(true)
    resizeFilesPreservingConversation(() => {
      filesPanelRef.current?.expand()
      // Leave room for the active-file peer when it joins the shared group.
      if (!artifactView.active) filesPanelRef.current?.resize(openFilePanelSizes(deck).files)
    })
    if (!tourArtifact && !api?.getWorkspaceArtifact) {
      setArtifactView({ active: true, artifact: null, revisions: [], requestedTitle: title, loading: false, error: "artifact viewer endpoint is unavailable", mode: "preview", openId, refreshState: null, deck })
      return
    }
    const shownView = (artifact: CandidateWorkspaceArtifact): ArtifactViewState => ({
      active: true,
      artifact,
      revisions: artifact.latest_revision ? [artifact.latest_revision] : [],
      requestedTitle: title,
      loading: false,
      error: null,
      mode: "preview",
      openId,
      refreshState: null,
      deck: isDeckArtifact(artifact),
    })
    // The file is on screen at once from the polled list (L184). A tour
    // demonstration stops there: the detail endpoint records candidate
    // evidence, and a demonstration is not a candidate open.
    const loaded = tourArtifact ?? backendState?.artifacts.items.find((item) => item.artifact_id === artifactId && item.latest_revision)
    if (loaded) {
      shownOpenRevisionRef.current = loaded.latest_revision?.revision_number ?? 0
      setArtifactView(shownView(loaded))
    } else {
      // Not in the polled list with its content yet, such as a file a turn has
      // just made: the pane waits on the detail read.
      setArtifactView({ active: true, artifact: null, revisions: [], requestedTitle: title, loading: true, error: null, mode: "preview", openId, refreshState: null, deck })
    }
    if (tourArtifact) {
      readOpenHistory(startOpenAttempt(openId), tourArtifact)
      return Promise.resolve(tourArtifact)
    }
    if (loaded && openRecorded) {
      readOpenHistory(startOpenAttempt(openId), loaded, measurement?.traceParent)
      return Promise.resolve(loaded)
    }
    if (loaded) return readOpenFile(openId, loaded, measurement?.traceParent)
    const attempt = startOpenAttempt(openId)
    return attemptRead(
      attempt,
      readArtifact(artifactId, measurement?.traceParent),
      (artifact) => {
        if (liveArtifactOpenIdRef.current === openId) {
          shownOpenRevisionRef.current = artifact.latest_revision?.revision_number ?? 0
        }
        setArtifactView((current) => (current.openId === openId ? shownView(artifact) : current))
        if (liveArtifactOpenIdRef.current === openId) readOpenHistory(attempt, artifact, measurement?.traceParent)
      },
      (message) =>
        setArtifactView((current) =>
          current.openId === openId
            ? { ...current, loading: false, error: message }
            : current,
        ),
    )
  }

  const openArtifact = (artifactId: string, title: string, options?: ArtifactOpenOptions) => {
    // A do-it step owns the Files panel. The row it spotlights opens through the
    // tour's own path, so the detail endpoint — and the candidate-open evidence
    // it records — is not called for a demonstration; every other row is inert,
    // because the pointer shields stop short of the keyboard.
    if (tourDoItStep) {
      if (tourDoItStep === "open-file" && artifactId === tourOutputArtifact?.artifactId) {
        tourRef.current?.openFile()
      }
      return
    }
    if (artifactView.active && artifactView.artifact?.artifact_id === artifactId) {
      fileCloseButtonRef.current?.focus()
      options?.onOpened?.()
      // A draft with changes stays on its own base, as when switching files:
      // nothing is read under it, not even a retry.
      const openId = liveArtifactOpenIdRef.current
      if (openId === null || artifactDraftDirtyRef.current || options?.openRecorded) return
      // A click on the open file retries its reads when their latest attempt
      // failed; that retry is the open's read, so nothing else is read.
      const attempt = openAttemptRef.current
      if (attempt?.openId === artifactView.openId && attempt.failed) {
        void readOpenFile(attempt.openId, artifactView.artifact)
        return
      }
      // Otherwise a click on the open file is a real open, so it is read again
      // as a candidate open.
      const listedRevision =
        backendState?.artifacts.items.find((item) => item.artifact_id === artifactId)?.latest_revision
          ?.revision_number ?? 0
      void refreshOpenArtifact(
        openId,
        artifactId,
        Math.max(listedRevision, shownOpenRevisionRef.current ?? 0),
        { detail: true, history: false },
        "candidate",
      )
      return
    }
    if (
      artifactDraftDirtyRef.current &&
      artifactView.active &&
      artifactView.artifact
    ) {
      setPendingArtifactOpen({ artifactId, title, options })
      return
    }
    performArtifactOpen(artifactId, title, undefined, options?.openRecorded)
    options?.onOpened?.()
  }

  // The discard prompt's confirm: the draft is dropped and the file the
  // candidate asked for opens.
  const discardDraftAndOpen = () => {
    const request = pendingArtifactOpen
    setPendingArtifactOpen(null)
    if (!request) return
    performArtifactOpen(request.artifactId, request.title, undefined, request.options?.openRecorded)
    request.options?.onOpened?.()
  }

  // fromTour: the tour closes the file it opened as it leaves its do-it steps.
  // Its own popup keeps the keyboard then, so focus moves to the file's row only
  // from inside the closing pane. The tour's unmount cleanup calls this from its
  // mount-time render, so the closed file's id also comes from the live ref.
  const closeArtifact = ({ fromTour = false }: { fromTour?: boolean } = {}) => {
    // Close only the open preview and return the files panel to its file-list
    // (no-file-open) state — the panel stays open. Panel collapse is the top-bar
    // toggle's job, not the preview's X.
    const closedArtifactId = artifactView.artifact?.artifact_id ?? liveOpenArtifactIdRef.current
    const moveFocus = !fromTour || Boolean(document.getElementById("cowork-tour-preview")?.contains(document.activeElement))
    fileMeasurementRef.current?.measurement.end("cancelled")
    fileMeasurementRef.current = null
    artifactDraftDirtyRef.current = false
    setArtifactDraftDirty(false)
    liveArtifactOpenIdRef.current = null
    liveOpenArtifactIdRef.current = null
    resetOpenArtifactRefresh()
    setArtifactView((current) => ({ ...current, active: false }))
    if (!moveFocus) return
    window.setTimeout(() => {
      const row = closedArtifactId
        ? document.getElementById(`workspace-artifact-${closedArtifactId}`)
        : null
      if (row instanceof HTMLElement) row.focus()
      else filesButtonRef.current?.focus()
    }, 0)
  }

  return {
    pendingArtifactOpen,
    setPendingArtifactOpen,
    fileCloseButtonRef,
    performArtifactOpen,
    openArtifact,
    discardDraftAndOpen,
    closeArtifact,
  }
}
