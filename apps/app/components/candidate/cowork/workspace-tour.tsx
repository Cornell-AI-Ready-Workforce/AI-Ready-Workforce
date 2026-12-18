"use client"

import { useRef, useState, type RefObject } from "react"

import {
  artifactBasename,
  fileTypeLabel,
  type CoworkArtifact,
  type CoworkWorkspaceBackendState,
  type CoworkWorkspaceSnapshot,
} from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import {
  CoworkTour,
  type CoworkTourDoItStep,
  type CoworkTourHandle,
  type CoworkTourTerminationReason,
} from "./cowork-tour"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import type { RefetchBackendState } from "./cowork-workspace-backend"
import type { FileViewerPaneHandle } from "./file-viewer-pane"
import { loadFileViewerPane } from "./load-file-viewer-pane"
import type { ArtifactViewState } from "./use-open-artifact-reads"

// The attempt-1 onboarding tour's state: the file it points at, whether it
// may raise, and its do-it steps.
export function useWorkspaceTour({
  liveSnapshot,
  outputs,
  backendState,
  fileViewerRef,
  workspaceMutable,
  attemptOneTourSeenKey,
  panelOpen,
  onAttemptOneTourTerminate,
  refetchBackendState,
}: {
  liveSnapshot: CoworkWorkspaceSnapshot
  outputs: CoworkArtifact[]
  backendState: CoworkWorkspaceBackendState | undefined
  fileViewerRef: RefObject<FileViewerPaneHandle | null>
  workspaceMutable: boolean
  attemptOneTourSeenKey: string | null
  panelOpen: boolean
  onAttemptOneTourTerminate?: (reason: CoworkTourTerminationReason) => void | Promise<unknown>
  refetchBackendState: RefetchBackendState
}) {
  // Which do-it step the tour is on, and whether its throwaway draft has been
  // touched. Both are tour-only: the edit step holds Save, and the step's own
  // control reads "Show me" until the draft is dirty.
  const [tourDoItStep, setTourDoItStep] = useState<CoworkTourDoItStep | null>(null)
  const [tourDraftDirty, setTourDraftDirty] = useState(false)
  const tourRef = useRef<CoworkTourHandle | null>(null)
  // Readable from the tour's unmount cleanup, which closes over the mount-time
  // handler and so cannot see the current state.
  const tourDoItStepRef = useRef<CoworkTourDoItStep | null>(null)
  // Set when the tour itself opens the file it demonstrates. Leaving the do-it
  // steps closes only that file, never one the candidate opened.
  const tourOpenedFileRef = useRef(false)
  // The one file the tour demonstrates (L183): the output linked to the email
  // deliverable, else the first output that is not a deck. The open step
  // spotlights its Files row, and the edit step types in it while it is still
  // open. A deck has no Work editor, so the edit step never opens one.
  const tourOutputs = outputs.filter((item) => (item.status === "active" || item.status === "candidate_owned") && !item.deck)
  const tourOutputArtifact =
    tourOutputs.find((item) => fileTypeLabel(item.ext) === "Email" && liveSnapshot.task.deliverables.some((slot) => slot.selectedArtifactId === item.artifactId)) ??
    tourOutputs[0]
  // Attempt-1 tour freshness: raise it only once the live payload has loaded and
  // it shows a genuinely fresh session — no candidate-authored message and no
  // candidate-touched output yet. Seed/import pipelines may normalize a template
  // into more than one system-authored revision, so revision number is not proof
  // of candidate activity. Provenance is: a direct candidate save, or an
  // assistant revision created from a Change Set, which a candidate's turn
  // writes. A resumed mid-attempt session carries messages/edited outputs, so
  // the tour (which traps focus) never re-raises over one. Deciding after the
  // load also avoids a flash on resume; the seen-flag inside CoworkTour is the
  // secondary suppressor.
  const candidateWorkedAnOutput = outputs.some(
    (output) =>
      output.createdByActor === "candidate" ||
      Boolean(output.createdFromChangeSetId) ||
      output.createdByActor === undefined,
  )
  const tourEligibleOnFreshSession =
    Boolean(backendState) &&
    !liveSnapshot.messages.some((message) => message.role === "user") &&
    !candidateWorkedAnOutput
  // WS19 P-2/P-3: the tour ends the deferred timebox. The header timer is driven
  // purely by the poll's server anchor (task.timeboxDeadlineAt) — null while the
  // timebox is deferred (static chip), the anchored deadline once it lands. Ingest
  // the termination, then, on success, fire one immediate refetch so the anchor
  // surfaces without waiting for the next poll — a latency nicety only. If the
  // ingestion fails the deadline stays null until the server anchors on its own
  // (at the latest the 3-minute hard cap); regular polling eventually observes
  // that anchor, so the chip stays static rather than fabricating a countdown.
  const handleTourTerminate = (reason: CoworkTourTerminationReason) => {
    setTourEnded(true)
    void (async () => {
      try {
        await onAttemptOneTourTerminate?.(reason)
      } catch {
        return
      }
      void refetchBackendState()
    })()
  }
  // The tour reports every do-it step it enters and leaves. Leaving the do-it
  // steps throws their demonstration draft away on the client — no revision is
  // written, so the session stays exactly as fresh as it was. It returns true
  // when the file the tour opened must close too: the tour has moved on from
  // the edit step, or has ended or unmounted during a do-it step.
  const handleTourDoItStep = (step: CoworkTourDoItStep | null) => {
    const leaving = tourDoItStepRef.current !== null && step === null
    if (leaving) fileViewerRef.current?.discardTourDraft()
    tourDoItStepRef.current = step
    setTourDoItStep(step)
    if (!leaving || !tourOpenedFileRef.current) return false
    tourOpenedFileRef.current = false
    return true
  }
  // A tour that mounts with nothing to show has ended for the task email too.
  const handleTourNothingToShow = () => setTourEnded(true)
  const tourShouldMount = Boolean(workspaceMutable && attemptOneTourSeenKey && tourEligibleOnFreshSession && !liveSnapshot.task.timeboxDeadlineAt && panelOpen)
  // The tour stays mounted, showing nothing, from its end until the deadline lands.
  const [tourEnded, setTourEnded] = useState(false)

  return {
    tourDoItStep,
    tourDraftDirty,
    setTourDraftDirty,
    tourRef,
    tourOutputArtifact,
    tourShouldMount,
    freshSession: tourEligibleOnFreshSession,
    tourRunning: tourShouldMount && !tourEnded,
    handleTourTerminate,
    handleTourNothingToShow,
    handleTourDoItStep,
    tourOpenedFileRef,
  }
}

export type WorkspaceTourState = ReturnType<typeof useWorkspaceTour>

export function WorkspaceTour({
  tour,
  attemptOneTourSeenKey,
  api,
  directEditEnabled,
  liveSnapshot,
  outputs,
  backendState,
  artifactView,
  performArtifactOpen,
  closeArtifact,
}: {
  tour: WorkspaceTourState
  attemptOneTourSeenKey: string | null
  api: CoworkWorkspaceApi | null
  directEditEnabled: boolean
  liveSnapshot: CoworkWorkspaceSnapshot
  outputs: CoworkArtifact[]
  backendState: CoworkWorkspaceBackendState | undefined
  artifactView: ArtifactViewState
  performArtifactOpen: (
    artifactId: string,
    title: string,
    tourArtifact?: CandidateWorkspaceArtifact,
  ) => Promise<CandidateWorkspaceArtifact | null> | undefined
  closeArtifact: (options?: { fromTour?: boolean }) => void
}) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const { tourRef, handleTourTerminate, handleTourNothingToShow, tourOutputArtifact, tourDraftDirty, handleTourDoItStep, tourOpenedFileRef } = tour
  return (
    <CoworkTour
      ref={tourRef}
      seenKey={attemptOneTourSeenKey!}
      onTerminate={handleTourTerminate}
      onNothingToShow={handleTourNothingToShow}
      fileRowId={tourOutputArtifact?.artifactId ? `workspace-artifact-${tourOutputArtifact.artifactId}` : null}
      fileName={artifactBasename(tourOutputArtifact?.name ?? "")}
      draftDirty={tourDraftDirty}
      // The task starts with no file open: the file the tour opened closes as
      // the tour leaves its do-it steps. No later step points into it.
      onDoItStep={(step) => {
        if (handleTourDoItStep(step)) closeArtifact({ fromTour: true })
      }}
      fileAvailable={Boolean(api?.getWorkspaceArtifact && tourOutputArtifact)}
      outputAvailable={Boolean(directEditEnabled && api?.getWorkspaceArtifact && tourOutputArtifact)}
      linkingRequired={liveSnapshot.task.deliverables.some((slot) => slot.selectedArtifactId === null) || outputs.filter((artifact) => artifact.status === "active" || artifact.status === "candidate_owned").length > liveSnapshot.task.deliverables.length}
      onPrepareFile={async () => {
        // The edit step types into the viewer as soon as this resolves.
        await loadFileViewerPane()
        // The tour unmounted while the viewer code loaded (the server's tour
        // limit), so its cleanup has run and nothing would close the file.
        if (!tourRef.current) return false
        const artifact = tourOutputArtifact
        const tourArtifact = backendState?.artifacts.items.find((item) => item.artifact_id === artifact?.artifactId)
        if (!artifact?.artifactId || !tourArtifact?.latest_revision) return false
        // The edit step finds the output the open step left on screen, and
        // keeps it rather than opening it a second time.
        if (artifactView.active && artifactView.artifact?.artifact_id === artifact.artifactId) return true
        // The detail endpoint records candidate evidence. A tour demonstration
        // uses the already-loaded content instead of claiming a candidate open.
        tourOpenedFileRef.current = true
        return Boolean(await performArtifactOpen(artifact.artifactId, artifact.name, tourArtifact))
      }}
    />
  )
}
