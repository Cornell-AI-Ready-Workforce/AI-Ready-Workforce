"use client"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { isCandidateSessionPaused } from "@/lib/aiw/candidate-client"
import { artifactBasename, ASSISTANT_NAME, type CoworkArtifact } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceDictationTranscription, WorkspaceDictationMode } from "@/lib/aiw/types"

import { Composer } from "./chat-composer"
import { ChatThread } from "./chat-thread"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { TaskEmailSlot } from "./task-email-notice"
import type { ConversationControlsState } from "./use-conversation-controls"
import type { ConversationTurnsState } from "./use-conversation-turns"
import type { WorkspaceBackend } from "./use-workspace-backend"
import type { WorkspaceContextState } from "./use-workspace-context"
import type { TaskEmailState } from "./use-task-email"

type ConversationPaneProps = {
  api: CoworkWorkspaceApi | null
  backend: WorkspaceBackend
  context: WorkspaceContextState
  turns: ConversationTurnsState
  controls: ConversationControlsState
  artifactById: ReadonlyMap<string, CoworkArtifact>
  openArtifact: (artifactId: string, title: string) => void
  dictationMode: WorkspaceDictationMode
  startingPromptSuggestion: string | undefined
  // Reports a dictation that records or transcribes, which holds the pause.
  onDictationBusyChange: (busy: boolean) => void
  taskEmail: TaskEmailState
  // The Task 1 tour runs. A message would end its fresh session, so the
  // composer is out of reach until the tour ends (L751).
  tourRunning: boolean
}

// The center conversation: the connection and error strips, the thread, and
// the composer at the bottom from the first paint (L764). While the chat is
// empty, the task email takes the thread's place above the composer; the
// first message removes it at once.
//
// With the notification, the chat is a grid: strips, free space, the
// notification, free space, the composer. The composer's rows are subgrid
// rows, so the starting hint sits at the end of the lower free space and the
// draft box in the last row. Both free rows are 1fr, so the notification stays
// centred above the draft box when the hint opens or closes. A hint taller
// than its free row makes that row grow and the upper one shrink, so on a
// short chat the notification moves up to stay clear of the hint.
// A browser without subgrid keeps the column layout of L764.
export function ConversationPane({ openArtifact, taskEmail, ...shared }: ConversationPaneProps) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const { backend, context, turns, controls, artifactById } = shared
  const { workspaceMutable } = backend
  const { displayedItems, effectiveResponding, visibleAssistantTransportFailure, observeTurnPaint } = turns
  const {
    retryingAssistantTurnId,
    retryAssistantTransportFailure,
    retryAssistantFailure,
    answerQuestion,
    drainQueuedDraft,
    syncConversationScroll,
  } = controls
  // The email leaves at the send: also while an open draft saves before the
  // message goes out. A send that fails first leaves the chat empty again.
  const emailShown = displayedItems.length === 0 && !turns.savingDraftBeforeSend && taskEmail.display !== null
  const noteShown = emailShown && taskEmail.display === "note"
  return (
    <main
      // The turn that just ended is observed before a queued draft starts the next.
      ref={(node) => {
        observeTurnPaint(node)
        drainQueuedDraft(node)
      }}
      className={cn(
        "flex h-full min-w-0 flex-1 flex-col bg-[var(--color-surface-card)]",
        noteShown &&
          "supports-[grid-template-rows:subgrid]:grid supports-[grid-template-rows:subgrid]:grid-cols-[minmax(0,1fr)] supports-[grid-template-rows:subgrid]:grid-rows-[auto_1fr_minmax(0,auto)_1fr_auto]",
      )}>
      <WorkspaceStrips backend={backend} />
      <div
        ref={syncConversationScroll}
        data-cowork-conversation-scroll
        hidden={emailShown}
        className="min-h-0 flex-1 overflow-y-auto ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent"
      >
        <ChatThread
          items={displayedItems}
          assistantName={ASSISTANT_NAME}
          responding={effectiveResponding}
          onQuestionAnswer={workspaceMutable ? answerQuestion : undefined}
          onAssistantFailureRetry={workspaceMutable ? retryAssistantFailure : undefined}
          assistantTransportFailure={visibleAssistantTransportFailure}
          onAssistantTransportRetry={workspaceMutable ? retryAssistantTransportFailure : undefined}
          retryingAssistantTurnId={retryingAssistantTurnId}
          artifactById={artifactById}
          onArtifactOpen={openArtifact}
          onAddContext={context.addWorkspaceContext}
        />
      </div>
      {emailShown ? <TaskEmailSlot taskEmail={taskEmail} /> : null}
      {workspaceMutable ? <ConversationComposer {...shared} noteShown={noteShown} /> : null}
    </main>
  )
}

// The connection and error strips.
function WorkspaceStrips({ backend }: { backend: WorkspaceBackend }) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const {
    workspaceLoading,
    workspaceReconnecting,
    workspaceConnectionLost,
    backendStateFetching,
    refetchBackendState,
    backendActionError,
    workspaceContextIsError,
  } = backend
  return (
    <div>
      {workspaceLoading ? <p role="status" className="border-b border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-5 py-2 text-[14px] text-[var(--color-body)]">Loading your workspace…</p> : null}
      {workspaceReconnecting ? (
        <p role="status" className="flex items-center gap-2 border-b border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-5 py-2 text-[14px] text-[var(--color-body)]">
          <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-[var(--color-muted)] motion-safe:animate-pulse" />
          Reconnecting
        </p>
      ) : null}
      {workspaceConnectionLost ? (
        <div role="alert" className="flex items-center justify-between gap-3 border-b border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-5 py-2">
          <p className="text-[14px] text-[var(--color-heading)]">Workspace connection lost</p>
          {/* cancelRefetch defaults to true, which would abandon an in-flight
              attempt and start a fresh request on every click; keep the running
              one instead so Retry cannot be used to hammer a failing backend. */}
          <Button
            type="button"
            variant="ghost"
            aria-busy={backendStateFetching}
            disabled={backendStateFetching}
            onClick={() => void refetchBackendState({ cancelRefetch: false })}
          >
            Retry
          </Button>
        </div>
      ) : null}
      {backendActionError ? (
        <p role="alert" className="border-b border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-5 py-2 text-[14px] text-[var(--color-heading)]">{backendActionError}</p>
      ) : null}
      {workspaceContextIsError ? (
        <p role="alert" className="border-b border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-5 py-2 text-[14px] text-[var(--color-heading)]">Chat context is unavailable. Reload the workspace and try again.</p>
      ) : null}
    </div>
  )
}

// The + list shows `source` files only: no outputs (L346), and no `read_only`
// file, which the backend refuses.
function attachableSources(artifactById: ReadonlyMap<string, CoworkArtifact>) {
  return [...artifactById]
    .flatMap(([artifactId, artifact]) =>
      artifact.status === "source" ? [{ ...artifact, artifactId }] : [],
    )
    .sort((left, right) => artifactBasename(left.name).localeCompare(artifactBasename(right.name)))
}

// The composer: what it sends, stops, queues, attaches and transcribes.
function ConversationComposer({
  api,
  backend,
  context,
  turns,
  controls,
  artifactById,
  dictationMode,
  startingPromptSuggestion,
  onDictationBusyChange,
  tourRunning,
  noteShown,
}: Omit<ConversationPaneProps, "openArtifact" | "taskEmail"> & { noteShown: boolean }) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const { workspaceConnectionLost } = backend
  const { pendingContextItems, removingContextId, removeWorkspaceContext } = context
  const {
    activeFreeTextQuestion,
    effectiveResponding,
    cancellableAssistantRequest,
    savingDraftBeforeSend,
    sendMessage,
    attachedArtifactIds,
    setAttachedArtifactIds,
  } = turns
  const { stopPending, queuedDraft, sendComposerMessage, changeQueuedDraft, stopAssistantTurn } = controls
  return (
    <div
      inert={tourRunning}
      className={cn(
        "mx-auto mb-[22px] flex w-[calc(100%-80px)] max-w-[720px] flex-col",
        noteShown &&
          "supports-[grid-template-rows:subgrid]:row-span-2 supports-[grid-template-rows:subgrid]:row-start-4 supports-[grid-template-rows:subgrid]:grid supports-[grid-template-rows:subgrid]:grid-cols-[minmax(0,1fr)] supports-[grid-template-rows:subgrid]:grid-rows-subgrid",
      )}
    >
      <Composer
        id="cowork-tour-composer"
        onSend={sendComposerMessage}
        busy={effectiveResponding || savingDraftBeforeSend}
        disabled={workspaceConnectionLost}
        onStop={
          effectiveResponding && cancellableAssistantRequest && api?.cancelAssistantTurn
            ? stopAssistantTurn
            : undefined
        }
        stopPending={stopPending}
        queuedDraft={queuedDraft}
        // Nothing queues behind a draft save: the drain would send it while the save runs.
        onQueueChange={savingDraftBeforeSend ? undefined : changeQueuedDraft}
        holdStatus={savingDraftBeforeSend ? "Saving revision…" : null}
        placeholder={activeFreeTextQuestion?.body}
        contextItems={pendingContextItems}
        removingContextId={removingContextId}
        onRemoveContext={removeWorkspaceContext}
        attachments={{ sources: attachableSources(artifactById), attachedIds: attachedArtifactIds, onChange: setAttachedArtifactIds }}
        dictationMode={dictationMode}
        startingPrompt={
          startingPromptSuggestion
            ? {
                text: startingPromptSuggestion,
                send: () => sendMessage(startingPromptSuggestion, { interaction_type: "starting_suggestion" }),
              }
            : undefined
        }
        onDictationBusyChange={onDictationBusyChange}
        onTranscribeDictation={
          api?.transcribeWorkspaceDictation
            ? (audio, durationMs): Promise<CandidateWorkspaceDictationTranscription> =>
                // L743: an upload refused because another tab paused re-reads, and
                // the read shows the paused page. The recording is lost, so the
                // composer keeps its dictation error for after Resume.
                api.transcribeWorkspaceDictation!(audio, durationMs).catch((caught: unknown) => {
                  if (isCandidateSessionPaused(caught)) void backend.refetchBackendState()
                  throw caught
                })
            : undefined
        }
      />
    </div>
  )
}
