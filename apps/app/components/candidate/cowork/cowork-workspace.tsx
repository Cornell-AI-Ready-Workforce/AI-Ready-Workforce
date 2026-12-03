"use client"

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
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable"
import type { CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"
import { CandidateApiClient } from "@/lib/aiw/candidate-client"
import { cn } from "@/lib/utils"
import type { FeedbackCondition, WorkspaceDictationMode } from "@/lib/aiw/types"

import { ActiveFilePane } from "./active-file-pane"
import { ConversationPane } from "./conversation-pane"
import type { CoworkTourTerminationReason } from "./cowork-tour"
import { CoworkWorkspaceBlocked } from "./cowork-workspace-blocked"
import { LeftBrief } from "./left-brief"
import { OUTPUT_STATUSES, RightRail } from "./right-rail"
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
}

function scrollToTarget(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "center" })
}

// Panel sizes while a file is open. A deck opens the file pane at half the
// workspace; the candidate drags the handles for more.
const OPEN_FILE_PANEL_SIZES = {
  file: { task: "16%", conversation: "33%", activeFile: "38%" },
  deck: { task: "14%", conversation: "23%", activeFile: "50%" },
} as const

// L609: the conversation and the open file float as soft cards on the canvas.
// Panels with this class also carry data-cowork-tour-card: the tour lights a
// card it spotlights on the card's own box and corners.
const CARD_PANEL_CLASS = "min-w-0 rounded-[var(--radius-panel)] bg-[var(--color-surface-card)] shadow-[var(--shadow-soft)]"

const TASK_PANE_RESIZE_LABEL = "Resize task and conversation"
const FILE_PANE_RESIZE_LABEL = "Resize conversation and files"
const ACTIVE_FILE_RESIZE_LABEL = "Resize file navigator and active file"

// "use no memo" keeps this component and the hooks and panes that carry it
// uncompiled, so callback refs such as drainQueuedDraft change identity on every
// render. The other split-out hooks and panes stay uncompiled because React
// Compiler cannot handle their syntax.
export function CoworkWorkspace({ snapshot, sessionId, api: providedApi, directEditEnabled = false, dictationMode = "off", feedbackCondition, onSubmit, attemptOneTourSeenKey = null, onAttemptOneTourTerminate, timeLimitMinutes, measureLoad = false }: {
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
}) {
  "use no memo"
  const panels = useWorkspacePanels()
  const { panelOpen, setPanelOpen, filesButtonRef, taskPanelRef, filesPanelRef, activeFilePanelRef, resizeFilesPreservingConversation } = panels
  const api = providedApi ?? (sessionId ? new CandidateApiClient(sessionId) : null)
  const queryClient = useQueryClient()
  const workspaceQueryKey = ["candidate", sessionId ?? snapshot.task.id, "cowork-workspace"] as const
  const contextQueryKey = ["candidate", sessionId ?? snapshot.task.id, "cowork-workspace-context"] as const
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
  const { deliverableSelection, handleSubmitWithExpiry, selectDeliverable, linkDeliverable } =
    useDeliverableSelection({ api, snapshot, onSubmit: timeUp.onSubmit, refetchBackendState, routeForwardOnTimeExpiry })
  const { pendingArtifactOpen, setPendingArtifactOpen, fileCloseButtonRef, performArtifactOpen, openArtifact, closeArtifact } =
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
  const conversationPane = (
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
  )
  const navigatorPane = (
    <RightRail
      steps={liveSnapshot.progress.steps}
      artifacts={liveSnapshot.artifacts}
      onStepClick={scrollToTarget}
      onArtifactOpen={openArtifact}
    />
  )
  const openFileSizes = OPEN_FILE_PANEL_SIZES[artifactView.deck ? "deck" : "file"]
  return (
    <section
      ref={endLoadOnWorkspace}
      aria-label="Candidate workspace"
      onPasteCapture={onTelemetryPaste}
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
      />
      <div className="min-h-0 flex-1 overflow-x-auto" tabIndex={0} role="region" aria-label="Workspace panels">
      <ResizablePanelGroup orientation="horizontal" className={cn("h-full pr-2 pb-2", artifactView.active ? "min-w-[1100px]" : "min-w-[768px]")}>
        <ResizablePanel id="task" panelRef={taskPanelRef} defaultSize={artifactView.active ? openFileSizes.task : "18%"} minSize={220} className="min-w-0">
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
        </ResizablePanel>
        <ResizableHandle
          withHandle
          id="cowork-tour-resize"
          aria-label={TASK_PANE_RESIZE_LABEL}
          title="Double-click to reset widths"
          onDoubleClick={() => taskPanelRef.current?.resize(artifactView.active ? openFileSizes.task : "18%")}
          className="w-2 bg-transparent after:w-2 after:bg-transparent hover:after:bg-[var(--color-border-strong)] focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"
        />
        <ResizablePanel id="conversation" defaultSize={artifactView.active ? openFileSizes.conversation : "60%"} minSize={320} className={CARD_PANEL_CLASS} data-cowork-tour-card>
          {conversationPane}
        </ResizablePanel>
        <ResizableHandle
          withHandle
          aria-label={FILE_PANE_RESIZE_LABEL}
          title="Double-click to reset widths"
          onDoubleClick={() => filesPanelRef.current?.resize(artifactView.active ? "13%" : "22%")}
          // L609: with Files collapsed this gap would double the 8 px card
          // gap and inset; the 8 px drag area stays over the edge.
          className={cn("w-2 bg-transparent after:w-2 after:bg-transparent hover:after:bg-[var(--color-border-strong)] focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]", !panelOpen && "w-0 [&>div]:hidden")}
        />
        <ResizablePanel
          id="files"
          panelRef={filesPanelRef}
          collapsible
          collapsedSize="0%"
          defaultSize={artifactView.active ? "13%" : "22%"}
          minSize={192}
          className="min-w-0"
          // Keep panelOpen the single source of truth: a separator drag or
          // keyboard resize below minSize collapses this panel without going
          // through the TopBar toggle, so mirror the collapsed/expanded state
          // back into panelOpen. This keeps the toggle label, the hidden
          // wiring, and the tour mount gate in sync with the real pane size.
          onResize={(size) => setPanelOpen(size.asPercentage > 0)}
        >
          <div hidden={!panelOpen} className="h-full min-h-0 min-w-0">{navigatorPane}</div>
        </ResizablePanel>
        {artifactView.active ? (
          <>
            <ResizableHandle
              withHandle
              aria-label={ACTIVE_FILE_RESIZE_LABEL}
              title="Double-click to reset widths"
              onDoubleClick={() => {
                filesPanelRef.current?.resize("13%")
                activeFilePanelRef.current?.resize(openFileSizes.activeFile)
              }}
              className="w-2 bg-transparent after:w-2 after:bg-transparent hover:after:bg-[var(--color-border-strong)] focus-visible:ring-2 focus-visible:ring-[var(--color-accent)]"
            />
            {/* The panel library remembers a layout per set of panel ids, so a
                deck's own id gives it its own layout: the first deck opens at
                half the workspace, and a later one where the candidate left it. */}
            <ResizablePanel id={artifactView.deck ? "active-deck" : "active-file"} panelRef={activeFilePanelRef} defaultSize={openFileSizes.activeFile} minSize={320} className={CARD_PANEL_CLASS} data-cowork-tour-card>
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
              />
            </ResizablePanel>
          </>
        ) : null}
      </ResizablePanelGroup>
      </div>
      <AlertDialog
        open={pendingArtifactOpen !== null}
        onOpenChange={(open) => {
          if (!open) setPendingArtifactOpen(null)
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
            <AlertDialogAction
              variant="dark"
              onClick={() => {
                const request = pendingArtifactOpen
                setPendingArtifactOpen(null)
                if (request) performArtifactOpen(request.artifactId, request.title)
              }}
            >
              Discard changes and open file
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <TimeUpDialog timeUp={timeUp} sessionId={feedbackSessionId} feedbackCondition={feedbackCondition} />
      {/* Defer the tour until the Files pane is open: it snapshots its visible
          anchors once at mount, and two of them live in the Files pane, so
          mounting while it is collapsed would strand the tour at a shortened
          step set. Fresh sessions open Files by default, so this normally mounts
          immediately; if the pane is collapsed first, the tour waits for it. */}
      {tour.tourShouldMount ? (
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
  )
}
