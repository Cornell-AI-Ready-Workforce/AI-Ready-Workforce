"use client"

import { Button } from "@/components/ui/button"
import { artifactBasename, ASSISTANT_NAME, type CoworkArtifact } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceDictationTranscription, WorkspaceDictationMode } from "@/lib/aiw/types"

import { Composer } from "./chat-composer"
import { ChatThread } from "./chat-thread"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import type { ConversationControlsState } from "./use-conversation-controls"
import type { ConversationTurnsState } from "./use-conversation-turns"
import type { WorkspaceBackend } from "./use-workspace-backend"
import type { WorkspaceContextState } from "./use-workspace-context"

// The center conversation: the connection and error strips, the thread, and
// the composer.
export function ConversationPane({
  api,
  backend,
  context,
  turns,
  controls,
  artifactById,
  openArtifact,
  dictationMode,
  startingPromptSuggestion,
}: {
  api: CoworkWorkspaceApi | null
  backend: WorkspaceBackend
  context: WorkspaceContextState
  turns: ConversationTurnsState
  controls: ConversationControlsState
  artifactById: ReadonlyMap<string, CoworkArtifact>
  openArtifact: (artifactId: string, title: string) => void
  dictationMode: WorkspaceDictationMode
  startingPromptSuggestion: string | undefined
}) {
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
    workspaceMutable,
  } = backend
  const { pendingContextItems, addWorkspaceContext, removingContextId, removeWorkspaceContext } = context
  const {
    displayedItems,
    activeFreeTextQuestion,
    effectiveResponding,
    visibleAssistantTransportFailure,
    cancellableAssistantRequest,
    savingDraftBeforeSend,
    sendMessage,
    observeTurnPaint,
    attachedArtifactIds,
    setAttachedArtifactIds,
  } = turns
  const {
    retryingAssistantTurnId,
    stopPending,
    queuedDraft,
    retryAssistantTransportFailure,
    retryAssistantFailure,
    answerQuestion,
    sendComposerMessage,
    changeQueuedDraft,
    drainQueuedDraft,
    stopAssistantTurn,
    syncConversationScroll,
  } = controls
  // The + list shows `source` files only: no outputs (L346), and no `read_only`
  // file, which the backend refuses.
  const sources = [...artifactById]
    .flatMap(([artifactId, artifact]) =>
      artifact.status === "source" ? [{ ...artifact, artifactId }] : [],
    )
    .sort((left, right) => artifactBasename(left.name).localeCompare(artifactBasename(right.name)))
  return (
    <main
      // The turn that just ended is observed before a queued draft starts the next.
      ref={(node) => {
        observeTurnPaint(node)
        drainQueuedDraft(node)
      }}
      className="flex h-full min-w-0 flex-1 flex-col bg-[var(--color-surface-card)]">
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
      <div ref={syncConversationScroll} data-cowork-conversation-scroll className="min-h-0 flex-1 overflow-y-auto ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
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
          onAddContext={addWorkspaceContext}
        />
      </div>
      {workspaceMutable ? (
        <div className="mx-auto mb-[22px] flex w-[calc(100%-80px)] max-w-[720px] flex-col">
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
            attachments={{ sources, attachedIds: attachedArtifactIds, onChange: setAttachedArtifactIds }}
            dictationMode={dictationMode}
            startingPrompt={
              startingPromptSuggestion
                ? {
                    text: startingPromptSuggestion,
                    send: () => sendMessage(startingPromptSuggestion, { interaction_type: "starting_suggestion" }),
                  }
                : undefined
            }
            onTranscribeDictation={
              api?.transcribeWorkspaceDictation
                ? (audio, durationMs): Promise<CandidateWorkspaceDictationTranscription> =>
                    api.transcribeWorkspaceDictation!(audio, durationMs)
                : undefined
            }
          />
        </div>
      ) : null}
    </main>
  )
}
