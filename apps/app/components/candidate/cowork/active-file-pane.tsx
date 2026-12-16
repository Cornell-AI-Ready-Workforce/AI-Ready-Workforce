"use client"

import { type RefObject, Suspense } from "react"

import {
  isCandidateSessionPaused,
  isCandidateSessionTimeExpired,
  type CandidateApiClient,
  type CandidateWorkspaceArtifactViewInput,
} from "@/lib/aiw/candidate-client"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import { startPerformanceMeasurement } from "@/lib/aiw/performance"
import { Spinner } from "@/components/ui/spinner"

import type { AddWorkspaceContext } from "./context-selection"
import type { CoworkTourDoItStep } from "./cowork-tour"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import type { RefetchBackendState } from "./cowork-workspace-backend"
import { FileViewerPane } from "./lazy-file-viewer-pane"
import { newerArtifact, type OpenArtifactReadsState } from "./use-open-artifact-reads"

// A view-mode change the server did not record after one retry.
export const ARTIFACT_VIEW_NOT_RECORDED_MESSAGE = "The view could not be recorded."

// The open file in the active-file panel, wired to the workspace's writes and
// to the evidence its view changes record.
export function ActiveFilePane({
  api,
  backendState,
  openFile,
  fileCloseButtonRef,
  closeArtifact,
  workspaceMutable,
  directEditEnabled,
  tourDoItStep,
  setTourDraftDirty,
  tourShouldMount,
  refetchBackendState,
  routeForwardOnTimeExpiry,
  setBackendActionError,
  addWorkspaceContext,
  trackSave,
}: {
  api: CoworkWorkspaceApi | null
  backendState: CoworkWorkspaceBackendState | undefined
  openFile: OpenArtifactReadsState
  fileCloseButtonRef: RefObject<HTMLButtonElement | null>
  closeArtifact: () => void
  workspaceMutable: boolean
  directEditEnabled: boolean
  tourDoItStep: CoworkTourDoItStep | null
  setTourDraftDirty: (dirty: boolean) => void
  tourShouldMount: boolean
  refetchBackendState: RefetchBackendState
  routeForwardOnTimeExpiry: () => void
  setBackendActionError: (error: string | null) => void
  addWorkspaceContext?: AddWorkspaceContext
  // Counts the saves and restores that run, so a pause waits for them (L743).
  trackSave: <T,>(run: () => Promise<T>) => Promise<T>
}) {
  const {
    artifactView,
    setArtifactView,
    artifactDraftDirty,
    setArtifactDraftDirty,
    artifactDraftDirtyRef,
    fileViewerRef,
    liveArtifactOpenIdRef,
    shownOpenRevisionRef,
    refreshOpenArtifactAfterCancel,
    retryOpenArtifactRefresh,
    endFileMeasurement,
  } = openFile
  // A clean pane shows only a revision an artifact read returned, so the server
  // records an open for every revision the candidate sees; the refresh owner
  // reads each newer one. A dirty draft keeps its own base, and the polled
  // newer revision reaches the pane only so it floats "Load latest".
  const polledOpenArtifact = artifactView.artifact
    ? backendState?.artifacts.items.find((item) => item.artifact_id === artifactView.artifact?.artifact_id)
    : undefined
  const paneArtifact =
    artifactDraftDirty &&
    polledOpenArtifact &&
    (polledOpenArtifact.latest_revision?.revision_number ?? -1) >
      (artifactView.artifact?.latest_revision?.revision_number ?? -1)
      ? polledOpenArtifact
      : artifactView.artifact
  // Restore needs no direct-edit capability: it is the only undo of an AI change.
  const restoreArtifactRevision =
    workspaceMutable && artifactView.artifact && api?.restoreWorkspaceArtifactRevision
      ? async (
          revisionId: string,
          input: Parameters<CandidateApiClient["restoreWorkspaceArtifactRevision"]>[2],
        ) => {
          try {
            const result = await trackSave(() => api.restoreWorkspaceArtifactRevision!(artifactView.artifact!.artifact_id, revisionId, input))
            // The pane shows the restored revision from this response, so the
            // re-read below does not read it again as an assistant update.
            if (liveArtifactOpenIdRef.current === artifactView.openId) {
              shownOpenRevisionRef.current = Math.max(
                shownOpenRevisionRef.current ?? 0,
                result.artifact.latest_revision?.revision_number ?? 0,
              )
            }
            await refetchBackendState()
            return result
          } catch (error) {
            if (isCandidateSessionTimeExpired(error)) routeForwardOnTimeExpiry()
            // Paused from another tab (L743): the re-read shows the paused page.
            if (isCandidateSessionPaused(error)) void refetchBackendState()
            throw error
          }
        }
      : undefined
  const saveArtifactRevision =
    workspaceMutable && directEditEnabled && artifactView.artifact && api?.saveWorkspaceArtifactRevision
      ? async (input: Parameters<CandidateApiClient["saveWorkspaceArtifactRevision"]>[1]) => {
          const measurement = startPerformanceMeasurement("workspace.save")
          const artifactId = artifactView.artifact!.artifact_id
          try {
            const result = await trackSave(() => measurement
              ? api.saveWorkspaceArtifactRevision!(artifactId, input, measurement.traceParent)
              : api.saveWorkspaceArtifactRevision!(artifactId, input))
            // The editor adopts the stored revision from the save response.
            // Refresh the rest of the workspace through its usual query state.
            measurement?.end("ok")
            void refetchBackendState()
            return result
          } catch (error) {
            measurement?.end("error")
            if (isCandidateSessionTimeExpired(error)) {
              // Flip the surface read-only synchronously, then rethrow so the promise
              // SETTLES (no hang/leak). FileViewerPane recognizes this marker and
              // ignores it rather than rendering a save error.
              routeForwardOnTimeExpiry()
            }
            // Paused from another tab (L743): the re-read shows the paused page,
            // and the pane keeps the draft without a save error.
            if (isCandidateSessionPaused(error)) void refetchBackendState()
            throw error
          }
        }
      : undefined
  // A view-mode change is evidence: one retry, then the non-blocking error
  // strip. The pane never waits for it. A tour demonstration claims no view,
  // as it claims no open.
  const recordArtifactView =
    workspaceMutable && !tourDoItStep && api?.recordWorkspaceArtifactView
      ? (artifactId: string, view: CandidateWorkspaceArtifactViewInput) => {
          const recordView = api.recordWorkspaceArtifactView!.bind(api)
          void recordView(artifactId, view)
            .catch(() => recordView(artifactId, view))
            .catch((error: unknown) => {
              if (isCandidateSessionTimeExpired(error)) {
                routeForwardOnTimeExpiry()
                return
              }
              // Paused from another tab (L743): the re-read shows the paused page.
              if (isCandidateSessionPaused(error)) {
                void refetchBackendState()
                return
              }
              setBackendActionError(ARTIFACT_VIEW_NOT_RECORDED_MESSAGE)
            })
        }
      : undefined
  return (
    // The boundary sits outside the measured node: on a first open the node
    // mounts only once the viewer code has loaded. "Opening file…" is kept for
    // a running detail read; a file the workspace holds opens on a spinner.
    <Suspense fallback={<Spinner className="m-4" />}>
    <div ref={endFileMeasurement} id="cowork-tour-preview" data-telemetry-target="editor" className="h-full min-h-0">
    {artifactView.loading ? (
      <p role="status" className="p-4 text-[15px] text-[var(--color-body)]">Opening file…</p>
    ) : (
      <FileViewerPane
        key={artifactView.openId}
        ref={fileViewerRef}
        // From the open step on, not only the edit step: the opened
        // output is reachable by keyboard, and nothing typed in it
        // during the tour may be saved.
        tourDemo={tourDoItStep !== null}
        artifact={paneArtifact}
        revisions={artifactView.revisions}
        initialMode={artifactView.mode}
        requestedTitle={artifactView.requestedTitle}
        loading={false}
        error={artifactView.error}
        editable={workspaceMutable && directEditEnabled}
        submitted={!workspaceMutable}
        onSave={saveArtifactRevision}
        onRestore={restoreArtifactRevision}
        onReadLatestArtifact={
          api?.getWorkspaceArtifact && artifactView.artifact
            ? () => api.getWorkspaceArtifact!(artifactView.artifact!.artifact_id)
            : undefined
        }
        closeButtonRef={fileCloseButtonRef}
        autoFocusCloseButton={!tourShouldMount}
        onDirtyChange={(dirty) => {
          if (liveArtifactOpenIdRef.current !== artifactView.openId) return
          artifactDraftDirtyRef.current = dirty
          setArtifactDraftDirty(dirty)
          if (tourDoItStep) setTourDraftDirty(dirty)
        }}
        onDraftCancel={refreshOpenArtifactAfterCancel}
        onModeChange={(mode) => setArtifactView((current) => ({ ...current, mode }))}
        onView={recordArtifactView}
        onArtifactUpdated={(artifact) => {
          // A save, restore or "Load latest" shows this revision, so no
          // poll re-reads it as an assistant update, unless a refresh
          // already showed a newer one. History behind it is not read
          // here; the next clean poll reloads it.
          if (liveArtifactOpenIdRef.current === artifactView.openId) {
            shownOpenRevisionRef.current = Math.max(
              shownOpenRevisionRef.current ?? 0,
              artifact.latest_revision?.revision_number ?? 0,
            )
          }
          setArtifactView((current) => {
          if (!current.active || current.openId !== artifactView.openId) return current
          return {
            ...current,
            artifact: newerArtifact(current.artifact, artifact),
            revisions: artifact.latest_revision
              ? [...current.revisions.filter((revision) => revision.revision_id !== artifact.latest_revision?.revision_id), artifact.latest_revision]
              : current.revisions,
          }
          })
        }}
        refreshState={artifactView.refreshState}
        onRetryRefresh={retryOpenArtifactRefresh}
        onAddContext={addWorkspaceContext}
        onClose={closeArtifact}
      />
    )}
    </div>
    </Suspense>
  )
}
