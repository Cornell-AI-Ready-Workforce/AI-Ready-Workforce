"use client"

import type { RefObject } from "react"

import { Button } from "@/components/ui/button"
import { isCandidateSessionPaused } from "@/lib/aiw/candidate-client"
import { artifactBasename, ASSISTANT_NAME, type CoworkArtifact } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceDictationTranscription, WorkspaceDictationMode } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

import { AssistantHeader } from "./assistant-header"
import { Composer } from "./chat-composer"
import { ChatThread } from "./chat-thread"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { TaskEmailRow, TaskEmailSlot } from "./task-email-notice"
import type { ConversationControlsState } from "./use-conversation-controls"
import type { ConversationTurnsState } from "./use-conversation-turns"
import type { WorkspaceBackend } from "./use-workspace-backend"
import type { WorkspaceContextState } from "./use-workspace-context"
import { useFirstSendMotion } from "./use-first-send-motion"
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

type FirstSendMotion = ReturnType<typeof useFirstSendMotion>

// The center conversation: the connection and error strips, the thread, and
// the composer. An empty chat puts the assistant row and the composer in the
// middle of the card instead of the thread (L734), with the task email above
// them while it waits to be opened.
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
  const { centred, rowLeaving, rowTop, rowRef, composerRef, threadRef, send } = useFirstSendMotion({
    empty: displayedItems.length === 0,
    available: workspaceMutable,
  })
  const emailInMiddle = centred && taskEmail.display !== null
  // A send before the email opened leaves it as a row at the top of the thread.
  const sendFirst: FirstSendMotion["send"] = (run) => {
    taskEmail.toRow()
    return send(run)
  }
  return (
    <main
      // The turn that just ended is observed before a queued draft starts the next.
      ref={(node) => {
        observeTurnPaint(node)
        drainQueuedDraft(node)
      }}
      data-chat-layout={centred ? "centred" : "bottom"}
      // Relative: the leaving assistant row is placed over the thread (L734).
      className="relative flex h-full min-w-0 flex-1 flex-col bg-[var(--color-surface-card)]">
      <WorkspaceStrips backend={backend} centred={centred} />
      <div
        // A new callback on each render of this pane: the first-send steps
        // re-render only the pane, and the sync must run on the commit that
        // shows the thread.
        ref={(node) => {
          threadRef.current = node
          syncConversationScroll(node)
        }}
        data-cowork-conversation-scroll
        hidden={centred}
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
          lead={!centred && taskEmail.display === "row" ? <TaskEmailRow taskEmail={taskEmail} /> : undefined}
        />
      </div>
      {emailInMiddle ? <TaskEmailSlot taskEmail={taskEmail} /> : null}
      {centred || rowLeaving ? <CentredAssistantRow rowRef={rowRef} leaving={rowLeaving} top={rowTop} belowEmail={emailInMiddle} /> : null}
      {workspaceMutable ? <ConversationComposer {...shared} centred={centred} composerRef={composerRef} send={sendFirst} /> : null}
    </main>
  )
}

// The connection and error strips. Over the centred state the strips take no
// space, so none moves the composer; they stack in one group, so none covers
// another (L734).
function WorkspaceStrips({ backend, centred }: { backend: WorkspaceBackend; centred: boolean }) {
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
    <div className={cn(centred && "absolute inset-x-0 top-0")}>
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

// The assistant row of an empty chat. After the first send the row leaves the
// layout and fades out at the place it had; the same element stays, so its
// fade starts at once.
function CentredAssistantRow({ rowRef, leaving, top, belowEmail }: {
  rowRef: RefObject<HTMLDivElement | null>
  leaving: boolean
  top: number
  // The task email above takes the free space over the row.
  belowEmail: boolean
}) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  return (
    <div
      ref={rowRef}
      data-leaving={leaving ? "" : undefined}
      aria-hidden={leaving || undefined}
      style={leaving ? { top } : undefined}
      className={leaving ? "pointer-events-none absolute inset-x-0 flex justify-center" : cn("mx-auto mb-4 flex", !belowEmail && "mt-auto")}
    >
      <AssistantHeader name={ASSISTANT_NAME} />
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
  centred,
  composerRef,
  send,
  tourRunning,
}: Omit<ConversationPaneProps, "openArtifact" | "taskEmail"> & Pick<FirstSendMotion, "centred" | "composerRef" | "send">) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  const { backendState, workspaceConnectionLost } = backend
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
      ref={composerRef}
      inert={tourRunning}
      className={cn("mx-auto flex w-[calc(100%-80px)] max-w-[720px] flex-col", centred ? "mb-auto" : "mb-[22px]")}
    >
      <Composer
        id="cowork-tour-composer"
        onSend={(body) => send(() => sendComposerMessage(body))}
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
        placeholder={activeFreeTextQuestion?.body ?? (centred ? "How can I help?" : undefined)}
        contextItems={pendingContextItems}
        removingContextId={removingContextId}
        onRemoveContext={removeWorkspaceContext}
        attachments={{ sources: attachableSources(artifactById), attachedIds: attachedArtifactIds, onChange: setAttachedArtifactIds }}
        dictationMode={dictationMode}
        startingPrompt={
          startingPromptSuggestion
            ? {
                text: startingPromptSuggestion,
                send: () => send(() => sendMessage(startingPromptSuggestion, { interaction_type: "starting_suggestion" })),
                // Until the state loads, also while a fetch waits offline.
                pending: Boolean(api) && !backendState,
              }
            : undefined
        }
        hintBelow={centred}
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
