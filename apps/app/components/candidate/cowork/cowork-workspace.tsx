"use client"

import { useMemo } from "react"
import { useQueryClient } from "@tanstack/react-query"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import type { CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"
import { CandidateApiClient } from "@/lib/aiw/candidate-client"
import type { FeedbackCondition, WorkspaceDictationMode } from "@/lib/aiw/types"

import { ActiveFilePane } from "./active-file-pane"
import { ConversationPane } from "./conversation-pane"
import type { CoworkTourTerminationReason } from "./cowork-tour"
import { CoworkWorkspaceBlocked } from "./cowork-workspace-blocked"
import { LeftBrief } from "./left-brief"
import { PausedPage } from "./paused-page"
import { RightRail } from "./right-rail"
import { SubmitDeliverables, SubmittedSessionFooter, type CoworkSubmitResult } from "./submit-deliverables"
import { TimeUpDialog, useTimeUpDialog } from "./time-up-dialog"
import { TopBar } from "./top-bar"
import { useConversationControls } from "./use-conversation-controls"
import { useConversationTurns } from "./use-conversation-turns"
import {
  deliverableContractMatches,
  deliverableValidationKey,
  useDeliverableSelection,
} from "./use-deliverable-selection"
import { useOpenArtifactActions } from "./use-open-artifact-actions"
import { useOpenArtifactReads } from "./use-open-artifact-reads"
import { useWorkspaceBackend } from "./use-workspace-backend"
import { useWorkspaceContext } from "./use-workspace-context"
import { useWorkspacePanels } from "./use-workspace-panels"
import { useTimeboxPause, type TimeboxClock } from "./use-timebox-pause"
import { OUTPUT_STATUSES } from "./workspace-artifact-renderer"
import { WorkspacePanelLayout } from "./workspace-panel-layout"
import { useWorkspaceTour, WorkspaceTour } from "./workspace-tour"

export const STARTING_PROMPT_SUGGESTION =
  "Briefly describe each attached source in 1-2 sentences"

export type CoworkWorkspaceApi = Pick<
  CandidateApiClient,
  | "listWorkspaceArtifacts"
  | "getWorkspaceConversation"
  | "getWorkspaceProgress"
  | "postWorkspaceMessage"
> & {
  ingestEvents?: CandidateApiClient["ingestEvents"]
  getWorkspaceArtifact?: CandidateApiClient["getWorkspaceArtifact"]
  recordWorkspaceArtifactView?: CandidateApiClient["recordWorkspaceArtifactView"]
  listWorkspaceArtifactRevisions?: CandidateApiClient["listWorkspaceArtifactRevisions"]
  saveWorkspaceArtifactRevision?: CandidateApiClient["saveWorkspaceArtifactRevision"]
  restoreWorkspaceArtifactRevision?: CandidateApiClient["restoreWorkspaceArtifactRevision"]
  assistantTurn?: CandidateApiClient["assistantTurn"]
  cancelAssistantTurn?: CandidateApiClient["cancelAssistantTurn"]
  selectWorkspaceDeliverable?: CandidateApiClient["selectWorkspaceDeliverable"]
  listWorkspaceContext?: CandidateApiClient["listWorkspaceContext"]
  addWorkspaceContext?: CandidateApiClient["addWorkspaceContext"]
  removeWorkspaceContext?: CandidateApiClient["removeWorkspaceContext"]
  transcribeWorkspaceDictation?: CandidateApiClient["transcribeWorkspaceDictation"]
  pauseTimebox?: CandidateApiClient["pauseTimebox"]
  resumeTimebox?: CandidateApiClient["resumeTimebox"]
}

function scrollToTarget(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "center" })
}

// The prompt before another file replaces an open draft that has changes.
function DiscardDraftDialog({ open, onKeep, onDiscard }: {
  open: boolean
  onKeep: () => void
  onDiscard: () => void
}) {
  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onKeep()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Discard unsaved changes?</AlertDialogTitle>
          <AlertDialogDescription>
            Your unsaved draft will be lost before the other file opens.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep editing</AlertDialogCancel>
          <AlertDialogAction variant="dark" onClick={onDiscard}>
            Discard changes and open file
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

// Not compiled ("use no memo"): ConversationPane's inline callback refs
// (drainQueuedDraft, syncConversationScroll) must run on every commit.
// Compiling the pane or this parent would stop queued drafts draining and stop
// the scroll syncing. The compiled file measurement ref changes identity when
// the artifact view's openId, loading, artifact or error changes, including
// when the detail read lands.
export function CoworkWorkspace({ snapshot, sessionId, api: providedApi, directEditEnabled = false, dictationMode = "off", feedbackCondition, onSubmit, attemptOneTourSeenKey = null, onAttemptOneTourTerminate, timeLimitMinutes, measureLoad = false, initialTimebox }: {
  snapshot: CoworkWorkspaceSnapshot
  sessionId?: string
  timeLimitMinutes?: number | null
  api?: CoworkWorkspaceApi
  directEditEnabled?: boolean
  dictationMode?: WorkspaceDictationMode
  // RCT arm of this sitting, derived from the session policy by the caller.
  // It decides where the terminal submitted footer sends the candidate. Required
  // with no default: a missing arm is a wiring error, never a silent journey.
  feedbackCondition: FeedbackCondition
  onSubmit?: () => Promise<CoworkSubmitResult>
  // When set (attempt 1 only, decided by the caller), the one-time onboarding
  // tour is eligible to show; the key namespaces its localStorage seen-flag.
  attemptOneTourSeenKey?: string | null
  onAttemptOneTourTerminate?: (reason: CoworkTourTerminationReason) => void | Promise<unknown>
  // Measure the first load from the navigation that opened the workspace.
  measureLoad?: boolean
  // The clock from the session read: a reload while paused shows the paused
  // page at once (L743).
  initialTimebox?: TimeboxClock
}) {
  "use no memo"
  const panels = useWorkspacePanels()
  const { panelOpen, setPanelOpen, filesButtonRef, filesPanelRef, resizeFilesPreservingConversation } = panels
  // The default client holds only its session id, and TanStack Query matches
  // keys by value, so one identity per input keeps the compiled hooks' memos
  // without changing which session or cache entry they read.
  const api = useMemo(
    () => providedApi ?? (sessionId ? new CandidateApiClient(sessionId) : null),
    [providedApi, sessionId],
  )
  const queryClient = useQueryClient()
  const queryScope = sessionId ?? snapshot.task.id
  const workspaceQueryKey = useMemo(() => ["candidate", queryScope, "cowork-workspace"] as const, [queryScope])
  const contextQueryKey = useMemo(() => ["candidate", queryScope, "cowork-workspace-context"] as const, [queryScope])
  const openFile = useOpenArtifactReads({ api, queryClient, workspaceQueryKey })
  const { artifactView } = openFile
  const backend = useWorkspaceBackend({
    snapshot,
    sessionId,
    api,
    queryClient,
    workspaceQueryKey,
    contextQueryKey,
    timeLimitMinutes,
    refreshOpenArtifactFromState: openFile.refreshOpenArtifactFromState,
    measureLoad,
  })
  const {
    setBackendActionError,
    attemptExpired,
    routeForwardOnTimeExpiry,
    backendState,
    backendStateFetching,
    refetchBackendState,
    liveSnapshot,
    workspaceMutable,
    onTelemetryPaste,
    workspaceLoadError,
    workspaceLoading,
    endLoadOnWorkspace,
    endLoadOnBlocked,
  } = backend
  const context = useWorkspaceContext({
    api,
    queryClient,
    contextQueryKey,
    contextApiReady: backend.contextApiReady,
    workspaceContext: backend.workspaceContext,
    workspaceMutable,
    setBackendActionError,
    routeForwardOnTimeExpiry,
    refetchBackendState,
  })
  const outputs = liveSnapshot.artifacts.filter(
    (artifact) => artifact.status && OUTPUT_STATUSES.has(artifact.status),
  )
  const tour = useWorkspaceTour({
    liveSnapshot,
    outputs,
    backendState,
    fileViewerRef: openFile.fileViewerRef,
    workspaceMutable,
    attemptOneTourSeenKey,
    panelOpen,
    onAttemptOneTourTerminate,
    refetchBackendState,
  })
  const turns = useConversationTurns({
    snapshot,
    api,
    queryClient,
    workspaceQueryKey,
    contextQueryKey,
    backendState,
    backendStateLoading: backend.backendStateLoading,
    refetchBackendState,
    refetchWorkspaceContext: backend.refetchWorkspaceContext,
    pendingContextItems: context.pendingContextItems,
    openFile,
    scrollThreadToEndRef: panels.scrollThreadToEndRef,
    setBackendActionError,
    routeForwardOnTimeExpiry,
  })
  const { messages } = turns
  const controls = useConversationControls({
    api,
    workspaceMutable,
    turns,
    conversationScrollRef: panels.conversationScrollRef,
    scrollThreadToEndRef: panels.scrollThreadToEndRef,
    setBackendActionError,
  })
  const timeUp = useTimeUpDialog({ progress: backendState?.progress, workspaceMutable, onSubmit })
  const timebox = useTimeboxPause({
    api,
    queryClient,
    workspaceQueryKey,
    progress: backendState?.progress,
    initialTimebox,
    fileViewerRef: openFile.fileViewerRef,
    setBackendActionError,
    routeForwardOnTimeExpiry,
    refetchBackendState,
  })
  const { deliverableSelection, handleSubmitWithExpiry, selectDeliverable, linkDeliverable } =
    useDeliverableSelection({ api, snapshot, onSubmit: timeUp.onSubmit, refetchBackendState, routeForwardOnTimeExpiry })
  const { pendingArtifactOpen, setPendingArtifactOpen, fileCloseButtonRef, performArtifactOpen, openArtifact, discardDraftAndOpen, closeArtifact } =
    useOpenArtifactActions({ api, backendState, openFile, panels, tour })
  const candidateHasSentPrompt = [...liveSnapshot.messages, ...messages].some(
    (message) => message.role === "user",
  )
  // Known while the workspace loads, so the centred composer keeps the hint's
  // space from the start; the pane holds the hint back until the load ends (L734).
  const startingPromptSuggestion = !candidateHasSentPrompt ? STARTING_PROMPT_SUGGESTION : undefined
  const deliverableContractError =
    backendState && !deliverableContractMatches(snapshot.task.deliverables, liveSnapshot.task.deliverables)
      ? "Workspace deliverables do not match the task brief."
      : null
  const feedbackSessionId = sessionId ?? liveSnapshot.task.id
  const briefError = snapshot.briefError ?? null
  const artifactById = new Map(
    liveSnapshot.artifacts.flatMap((artifact) => (artifact.artifactId ? [[artifact.artifactId, artifact] as const] : [])),
  )

  const toggleFiles = () => {
    if (panelOpen) {
      setPanelOpen(false)
      resizeFilesPreservingConversation(() => filesPanelRef.current?.collapse())
      return
    }
    setPanelOpen(true)
    resizeFilesPreservingConversation(() => {
      filesPanelRef.current?.expand()
      // Reopen the compact navigator only when a preview is actually open —
      // never resurrect one the X closed. `active` is the source of truth.
      if (artifactView.active) filesPanelRef.current?.resize("13%")
    })
  }

  // Once the attempt has terminally expired, a failed best-effort re-read must not
  // blank the surface with the load-error screen — the read-only submitted footer
  // (workspaceMutable === false) is the correct terminal state. The initial-load
  // failure path is unaffected: the flag only turns true after a mutation, which
  // requires a prior successful load.
  if (briefError || (workspaceLoadError && !attemptExpired) || deliverableContractError) {
    return (
      <CoworkWorkspaceBlocked
        ref={endLoadOnBlocked}
        briefError={briefError}
        loadError={workspaceLoadError ?? deliverableContractError}
        onRetry={workspaceLoadError ? () => void refetchBackendState() : undefined}
        retrying={backendStateFetching}
      />
    )
  }

  const submitFooter = handleSubmitWithExpiry
    ? workspaceMutable
      ? (
          <SubmitDeliverables
            onSubmit={handleSubmitWithExpiry}
            onLink={linkDeliverable}
            deliverables={liveSnapshot.task.deliverables}
            outputs={outputs}
            validationKey={deliverableValidationKey(liveSnapshot.task.deliverables)}
            loading={workspaceLoading}
            locked={deliverableSelection.pendingKey !== null}
          />
        )
      : <SubmittedSessionFooter sessionId={feedbackSessionId} feedbackCondition={feedbackCondition} />
    : undefined
  // A pause waits for an assistant turn, a save, a submit, or a pause or resume that runs.
  const pauseDisabled =
    timebox.pending !== null ||
    turns.effectiveResponding ||
    turns.savingDraftBeforeSend ||
    Boolean(backendState?.conversation.active_turn) ||
    timebox.saveRunning ||
    timeUp.submitting
  // L743: while paused, the paused page covers the workspace. The workspace
  // stays mounted under it and inert, so a typed message or an unsaved draft is
  // still there after Resume; its dialogs and the tour do not show.
  const { paused } = timebox
  return (
    <>
    <section
      ref={endLoadOnWorkspace}
      aria-label="Candidate workspace"
      onPasteCapture={onTelemetryPaste}
      inert={paused}
      aria-hidden={paused || undefined}
      className="flex h-screen w-full flex-col overflow-hidden bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <TopBar
        project={liveSnapshot.task.project}
        timeRemainingMinutes={liveSnapshot.task.timeRemainingMinutes ?? null}
        timeboxDeadlineAt={liveSnapshot.task.timeboxDeadlineAt}
        workspaceMutable={workspaceMutable}
        panelOpen={panelOpen}
        onTogglePanel={toggleFiles}
        filesButtonRef={filesButtonRef}
        onPause={api?.pauseTimebox ? () => void timebox.pause() : undefined}
        pauseDisabled={pauseDisabled}
        pausing={timebox.pending === "pause"}
        pauseButtonRef={timebox.pauseButtonRef}
      />
      <WorkspacePanelLayout
        panels={panels}
        fileOpen={artifactView.active}
        deckOpen={artifactView.deck}
        brief={
          <LeftBrief
            task={liveSnapshot.task}
            footer={submitFooter}
            outputs={outputs}
            artifacts={liveSnapshot.artifacts}
            onArtifactOpen={openArtifact}
            selectionPendingKey={deliverableSelection.pendingKey}
            selectionError={deliverableSelection.error}
            onDeliverableSelectionChange={
              workspaceMutable && api?.selectWorkspaceDeliverable ? selectDeliverable : undefined
            }
          />
        }
        conversation={
          <ConversationPane
            api={api}
            backend={backend}
            context={context}
            turns={turns}
            controls={controls}
            artifactById={artifactById}
            openArtifact={openArtifact}
            dictationMode={dictationMode}
            startingPromptSuggestion={startingPromptSuggestion}
          />
        }
        navigator={
          <RightRail
            steps={liveSnapshot.progress.steps}
            artifacts={liveSnapshot.artifacts}
            onStepClick={scrollToTarget}
            onArtifactOpen={openArtifact}
          />
        }
        activeFile={
          <ActiveFilePane
            api={api}
            backendState={backendState}
            openFile={openFile}
            fileCloseButtonRef={fileCloseButtonRef}
            closeArtifact={closeArtifact}
            workspaceMutable={workspaceMutable}
            directEditEnabled={directEditEnabled}
            tourDoItStep={tour.tourDoItStep}
            setTourDraftDirty={tour.setTourDraftDirty}
            tourShouldMount={tour.tourShouldMount}
            refetchBackendState={refetchBackendState}
            routeForwardOnTimeExpiry={routeForwardOnTimeExpiry}
            setBackendActionError={setBackendActionError}
            addWorkspaceContext={context.addWorkspaceContext}
            trackSave={timebox.trackSave}
          />
        }
      />
      <DiscardDraftDialog
        open={!paused && pendingArtifactOpen !== null}
        onKeep={() => setPendingArtifactOpen(null)}
        onDiscard={discardDraftAndOpen}
      />
      <TimeUpDialog timeUp={timeUp} sessionId={feedbackSessionId} feedbackCondition={feedbackCondition} />
      {/* Defer the tour until the Files pane is open: it snapshots its visible
          anchors once at mount, and two of them live in the Files pane, so
          mounting while it is collapsed would strand the tour at a shortened
          step set. Fresh sessions open Files by default, so this normally mounts
          immediately; if the pane is collapsed first, the tour waits for it. */}
      {tour.tourShouldMount && !paused ? (
        <WorkspaceTour
          tour={tour}
          attemptOneTourSeenKey={attemptOneTourSeenKey}
          api={api}
          directEditEnabled={directEditEnabled}
          liveSnapshot={liveSnapshot}
          outputs={outputs}
          backendState={backendState}
          artifactView={artifactView}
          performArtifactOpen={performArtifactOpen}
        />
      ) : null}
    </section>
    {paused ? (
      <PausedPage
        remainingSeconds={timebox.remainingSeconds}
        resuming={timebox.pending === "resume"}
        error={timebox.resumeError}
        onResume={() => void timebox.resume()}
      />
    ) : null}
    </>
  )
}
