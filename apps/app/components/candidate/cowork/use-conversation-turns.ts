"use client"

import { useRef, useState, type RefObject } from "react"
import type { QueryClient, QueryKey } from "@tanstack/react-query"

import { useMountEffect } from "@/hooks/use-mount-effect"
import type { CoworkWorkspaceBackendState, CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"
import { isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type { PerformanceOutcome } from "@/lib/aiw/performance"
import type {
  CandidateWorkspaceAssistantTurnOutcome,
  CandidateWorkspaceContextItem,
  CandidateWorkspaceContextItemListResponse,
  CandidateWorkspaceMessageCreateMetadata,
} from "@/lib/aiw/types"

import {
  assistantTurnOutcome,
  cancelAssistantTurnTimings,
  observeAssistantTurnPaint,
  startAssistantTurnTiming,
  type AssistantTurnTiming,
} from "./assistant-turn-timing"
import type { CoworkAssistantTransportFailure, CoworkThreadMessage } from "./chat-thread"
import {
  assistantRequestHasDurableActionOrOutcome,
  assistantTurnView,
  conversationRenderItems,
  nowLabel,
  withoutLocalMessage,
  type CoworkMessageState,
  type CoworkSendMetadata,
} from "./conversation-turn-model"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import {
  backendErrorMessage,
  candidateErrorMessage,
  loadBackendState,
  type RefetchBackendState,
} from "./cowork-workspace-backend"
import type { OpenArtifactReadsState } from "./use-open-artifact-reads"

// Provisional owner copy for a message that never reached the server, kept as a
// single constant so it can be swapped without touching the send path.
const MESSAGE_SEND_FAILED_MESSAGE =
  "Your message wasn't sent. Check your connection and try again."

// The conversation's messages and the assistant turns they start: the send
// path, and what the thread and composer show while a turn runs.
export function useConversationTurns({
  snapshot,
  api,
  queryClient,
  workspaceQueryKey,
  contextQueryKey,
  backendState,
  backendStateLoading,
  refetchBackendState,
  refetchWorkspaceContext,
  pendingContextItems,
  openFile,
  scrollThreadToEndRef,
  setBackendActionError,
  routeForwardOnTimeExpiry,
}: {
  snapshot: CoworkWorkspaceSnapshot
  api: CoworkWorkspaceApi | null
  queryClient: QueryClient
  workspaceQueryKey: QueryKey
  contextQueryKey: QueryKey
  backendState: CoworkWorkspaceBackendState | undefined
  backendStateLoading: boolean
  refetchBackendState: RefetchBackendState
  refetchWorkspaceContext: () => Promise<unknown>
  pendingContextItems: CandidateWorkspaceContextItem[]
  openFile: OpenArtifactReadsState
  scrollThreadToEndRef: RefObject<boolean>
  setBackendActionError: (error: string | null) => void
  routeForwardOnTimeExpiry: () => void
}) {
  const { artifactView, fileViewerRef, refreshOpenArtifactFromState } = openFile
  const [messageState, setMessageState] = useState<CoworkMessageState>(() => ({ snapshot, messages: snapshot.messages }))
  const [responding, setResponding] = useState(false)
  // Epoch ms of the Send or Retry click that started this tab's latest attempt:
  // the live clock counts that attempt from it.
  const [respondingStartedAt, setRespondingStartedAt] = useState<number | null>(null)
  // The ask whose turn this client is awaiting, plus the turn it retries (null
  // for an initial turn). Covers the window before the durable feed publishes
  // active_turn, so Stop is live — and targets the retry — from the first moment.
  const [inFlightAssistantRequest, setInFlightAssistantRequest] = useState<{
    requestMessageId: string
    retryOfAssistantTurnId: string | null
  } | null>(null)
  const [assistantTransportFailure, setAssistantTransportFailure] =
    useState<CoworkAssistantTransportFailure | null>(null)
  // An open deck or output draft is saving before a message goes out.
  const [savingDraftBeforeSend, setSavingDraftBeforeSend] = useState(false)
  const [persistedIdByLocalId, setPersistedIdByLocalId] = useState<ReadonlyMap<string, string>>(() => new Map())
  // The composer's tray of attached sources, in attach order (L346, L531).
  const [attachedArtifactIds, setAttachedArtifactIds] = useState<string[]>([])
  const localSeq = useRef(0)
  // The timings of each send from its action until its paint, so a queued
  // send never takes over a turn that has not ended. Leaving the workspace
  // cancels them; retries and turns restored by a poll are not sends, so they
  // are not timed.
  const turnTimingsRef = useRef(new Set<AssistantTurnTiming>())
  // The cache subscriptions of turns that answered 202 and still run.
  const runningTurnWaitsRef = useRef(new Set<() => void>())
  useMountEffect(() => () => {
    cancelAssistantTurnTimings(turnTimingsRef.current)
    for (const unsubscribe of runningTurnWaitsRef.current) unsubscribe()
  })
  const messages = messageState.snapshot === snapshot ? messageState.messages : snapshot.messages
  const localMessages = messages.filter((message) => message.id.startsWith("m-local-") || message.id.startsWith("a-local-"))
  const {
    effectiveResponding,
    visibleAssistantTransportFailure,
    liveTurn,
    cancellableAssistantRequest,
  } = assistantTurnView({
    backendState,
    responding,
    respondingStartedAt,
    assistantTransportFailure,
    inFlightAssistantRequest,
  })
  const { displayedItems, activeFreeTextQuestion } = conversationRenderItems({
    backendState,
    messages,
    localMessages,
    persistedIdByLocalId,
    liveTurn,
  })

  const appendLocalMessage = (message: CoworkThreadMessage) => {
    setMessageState((previous) => {
      const current = previous.snapshot === snapshot ? previous.messages : snapshot.messages
      return { snapshot, messages: [...current, message] }
    })
  }

  const rememberPersistedMessage = (localId: string, persistedId: string) => {
    setPersistedIdByLocalId((previous) => new Map(previous).set(localId, persistedId))
  }

  // Every turn path (send, retry, transport retry, stop) settles through here,
  // so this is the one place a turn's write reaches the open file. Only a
  // timed send's own refresh carries its trace.
  const refreshAssistantRequest = async (requestMessageId: string, traceParent?: string) => {
    if (!api) return "unreachable" as const
    let refreshed: CoworkWorkspaceBackendState
    try {
      refreshed = await loadBackendState(api, undefined, traceParent)
    } catch {
      return "unreachable" as const
    }
    // A poll that left before this read could answer after it with the turn
    // still running; cancel it so its answer is dropped.
    await queryClient.cancelQueries({ queryKey: workspaceQueryKey })
    queryClient.setQueryData(workspaceQueryKey, refreshed)
    await refreshOpenArtifactFromState(refreshed)
    return assistantRequestHasDurableActionOrOutcome(
      refreshed.conversation.items,
      requestMessageId,
    )
      ? "settled" as const
      : "unsettled" as const
  }

  // L607: a turn that outlasts the POST's wait answers 202 "running" and ends
  // on the server. The attempt stays in flight until the conversation (this
  // read, then each poll) stops naming the turn active; the caller then
  // settles it as after a 201. Leaving the workspace ends the wait.
  const awaitRunningTurn = async (requestMessageId: string, turnId: string) => {
    await refreshAssistantRequest(requestMessageId)
    const ended = () =>
      queryClient.getQueryData<CoworkWorkspaceBackendState>(workspaceQueryKey)?.conversation.active_turn
        ?.assistant_turn_id !== turnId
    if (ended()) return
    await new Promise<void>((resolve) => {
      const unsubscribe = queryClient.getQueryCache().subscribe(() => {
        if (!ended()) return
        unsubscribe()
        runningTurnWaitsRef.current.delete(unsubscribe)
        resolve()
      })
      runningTurnWaitsRef.current.add(unsubscribe)
    })
  }

  // An open deck or output draft with changes is saved first, by the pane's
  // own Save, and the message goes out only after that save. A failed save
  // sends nothing: the composer gets the text back and the chips stay. The send's
  // timings start at the candidate's action, so they include that save; a
  // send that never leaves is not a turn.
  const sendMessage = (
    body: string,
    metadata?: CoworkSendMetadata,
  ): Promise<boolean> => {
    const timing = api?.assistantTurn ? startAssistantTurnTiming() : null
    if (timing) turnTimingsRef.current.add(timing)
    const draftSave = fileViewerRef.current?.saveHostDraft() ?? null
    if (!draftSave) return postMessage(body, metadata, timing)
    setSavingDraftBeforeSend(true)
    return draftSave.then((saved) => {
      setSavingDraftBeforeSend(false)
      if (saved) return postMessage(body, metadata, timing)
      if (timing) {
        timing.firstResponse.drop()
        timing.complete.drop()
        turnTimingsRef.current.delete(timing)
      }
      return false
    })
  }

  // Callback-ref body for the conversation's commits (assistant-turn-timing).
  const observeTurnPaint = (node: HTMLElement | null) => {
    if (node) observeAssistantTurnPaint(turnTimingsRef.current, backendState?.conversation.items ?? [])
  }

  const postMessage = (
    body: string,
    metadata?: CoworkSendMetadata,
    timing: AssistantTurnTiming | null = null,
  ): Promise<boolean> => {
    const rawOpenArtifactPath = artifactView.active
      ? artifactView.artifact?.latest_revision?.metadata.path
      : null
    const openArtifactPath =
      typeof rawOpenArtifactPath === "string" && rawOpenArtifactPath.trim()
        ? rawOpenArtifactPath.trim().replaceAll("\\", "/")
        : null
    // A structured send (a question answer or the starting prompt) leaves the
    // Add to chat items pending for the next ordinary send.
    const contextItemIds = metadata
      ? []
      : pendingContextItems.map((item) => item.context_item_id)
    // Every send takes the tray (a typed answer and Try it too); only an
    // answer option leaves it pending.
    const takesTray = metadata?.interaction_type !== "question_answer" || metadata.free_text !== null
    const sentAttachmentIds = takesTray ? attachedArtifactIds : []
    const requestMetadata: CandidateWorkspaceMessageCreateMetadata | undefined = metadata
      ? {
          ...metadata,
          ...(openArtifactPath ? { open_artifact_path: openArtifactPath } : {}),
        }
      : contextItemIds.length > 0
        ? {
            context_item_ids: contextItemIds,
            ...(openArtifactPath ? { open_artifact_path: openArtifactPath } : {}),
          }
        : openArtifactPath
        ? { open_artifact_path: openArtifactPath }
        : undefined
    setBackendActionError(null)
    setAssistantTransportFailure(null)
    localSeq.current += 1
    const localId = `m-local-${localSeq.current}`
    appendLocalMessage({
      id: localId,
      role: "user",
      body,
      createdAt: nowLabel(),
      ...(sentAttachmentIds.length > 0 ? { attachedArtifactIds: sentAttachmentIds } : {}),
      ...(metadata?.interaction_type === "question_answer"
        ? {
            questionAnswer: {
              questionMessageId: metadata.question_message_id,
              selectedOptionId: metadata.selected_option_id,
              freeText: metadata.free_text,
            },
          }
        : {}),
    })
    // The candidate's own send always jumps the thread to the newest content so
    // their message and the running turn's block are in view.
    scrollThreadToEndRef.current = true
    // The sent files leave the tray now, so a file picked again before the POST
    // answers stays for the next send. A pre-persist failure puts them back.
    if (sentAttachmentIds.length > 0) {
      const sent = new Set(sentAttachmentIds)
      setAttachedArtifactIds((current) => current.filter((artifactId) => !sent.has(artifactId)))
    }
    // No backend (dev preview): the optimistic message is the send — it stays in
    // the thread, so the composer clears with nothing left to restore.
    if (!api) return Promise.resolve(true)
    const pendingWorkspaceLoad = backendStateLoading ? refetchBackendState() : null

    // Resolves the moment the candidate message is persisted (true), or false if
    // the POST fails before persistence. The composer reads it to return an
    // unsent draft to the input; a later assistant-turn failure never flips it.
    let resolvePersisted!: (persisted: boolean) => void
    const persistedResult = new Promise<boolean>((resolve) => {
      resolvePersisted = resolve
    })

    const traceParent = timing?.complete.traceParent
    // How the timed turn ended, from the state the thread shows for it.
    const settledOutcome = (requestMessageId: string) =>
      assistantTurnOutcome(
        queryClient.getQueryData<CoworkWorkspaceBackendState>(workspaceQueryKey)?.conversation.items ?? [],
        requestMessageId,
      )

    const runAssistantTurn = async () => {
      let assistantTurnStarted = false
      let messagePersisted = false
      let persistedMessageId: string | null = null
      // A transport failure or a send that never landed is an error.
      let timingOutcome: PerformanceOutcome = "error"
      const turnStartedAt = Date.now()
      if (api.assistantTurn) {
        setResponding(true)
        setRespondingStartedAt(turnStartedAt)
      }
      try {
        // An untraced send without attachments keeps its usual arguments.
        const persisted = sentAttachmentIds.length > 0
          ? await api.postWorkspaceMessage(body, requestMetadata, traceParent, sentAttachmentIds)
          : traceParent
            ? await api.postWorkspaceMessage(body, requestMetadata, traceParent)
            : requestMetadata
              ? await api.postWorkspaceMessage(body, requestMetadata)
              : await api.postWorkspaceMessage(body)
        messagePersisted = true
        resolvePersisted(true)
        persistedMessageId = persisted.message_id
        if (timing) timing.requestMessageId = persisted.message_id
        rememberPersistedMessage(localId, persisted.message_id)
        if (contextItemIds.length > 0) {
          const consumedIds = new Set(contextItemIds)
          queryClient.setQueryData<CandidateWorkspaceContextItemListResponse>(
            contextQueryKey,
            (current) => ({
              items: (current?.items ?? []).filter(
                (item) => !consumedIds.has(item.context_item_id),
              ),
            }),
          )
          void refetchWorkspaceContext()
        }
        let turnOutcome: CandidateWorkspaceAssistantTurnOutcome | undefined
        if (api.assistantTurn) {
          assistantTurnStarted = true
          setInFlightAssistantRequest({
            requestMessageId: persisted.message_id,
            retryOfAssistantTurnId: null,
          })
          const turn = traceParent
            ? await api.assistantTurn(persisted.message_id, undefined, traceParent)
            : await api.assistantTurn(persisted.message_id)
          if (turn.kind === "running") await awaitRunningTurn(persisted.message_id, turn.turn_id)
          else turnOutcome = turn.outcome
        }
        if (pendingWorkspaceLoad) await pendingWorkspaceLoad
        const requestState = await refreshAssistantRequest(persisted.message_id, traceParent)
        if (turnOutcome === "cancelled") timingOutcome = "cancelled"
        else if (requestState === "settled") timingOutcome = settledOutcome(persisted.message_id)
        // A stopped turn is an outcome, not a transport failure: no Retry receipt.
        setAssistantTransportFailure(
          turnOutcome === "cancelled" || requestState === "settled"
            ? null
            : {
                requestMessageId: persisted.message_id,
                retryOfAssistantTurnId: null,
              },
        )
      } catch (error) {
        if (isCandidateSessionTimeExpired(error)) {
          if (!messagePersisted) {
            setMessageState((previous) => withoutLocalMessage(previous, snapshot, localId))
          }
          // The attempt ended under the turn: the candidate did not get it.
          if (timing) timing.settled = "cancelled"
          if (api.assistantTurn) setResponding(false)
          routeForwardOnTimeExpiry()
          // The surface is flipping to the terminal footer, so the composer is
          // gone; report the send as handled rather than restoring a draft.
          resolvePersisted(true)
          return
        }
        if (assistantTurnStarted && persistedMessageId) {
          const requestState = await refreshAssistantRequest(persistedMessageId, traceParent)
          if (requestState === "settled") timingOutcome = settledOutcome(persistedMessageId)
          setAssistantTransportFailure(
            requestState === "settled"
              ? null
              : {
                  requestMessageId: persistedMessageId,
                  retryOfAssistantTurnId: null,
                },
          )
          setBackendActionError(null)
        } else {
          // A pre-persist POST failure keeps the typed text recoverable and shows
          // the candidate-safe send-failure strip; a post-persist read failure
          // over a message that already landed keeps today's generic strip.
          // A send refused because the timer is paused (L743, from another
          // tab) is not an error: the re-read below shows the paused page.
          setBackendActionError(
            isCandidateSessionPaused(error)
              ? null
              : messagePersisted
                ? backendErrorMessage(error)
                : candidateErrorMessage(error, MESSAGE_SEND_FAILED_MESSAGE),
          )
          // Return the unsent draft to the composer and drop its bubble the
          // instant a pre-persist POST fails — before the recovery refetch,
          // which can hang offline.
          if (!messagePersisted) {
            resolvePersisted(false)
            setMessageState((previous) => withoutLocalMessage(previous, snapshot, localId))
            if (sentAttachmentIds.length > 0) {
              setAttachedArtifactIds((current) => {
                const kept = new Set(current)
                return [...sentAttachmentIds.filter((artifactId) => !kept.has(artifactId)), ...current]
              })
            }
          }
          try {
            await refetchBackendState()
          } catch {
            // The persisted-message error remains visible; cleanup continues below.
          }
        }
      }
      if (timing) timing.settled = timingOutcome
      if (api.assistantTurn) setResponding(false)
      setInFlightAssistantRequest(null)
    }
    void runAssistantTurn()
    return persistedResult
  }

  return {
    messages,
    displayedItems,
    activeFreeTextQuestion,
    effectiveResponding,
    visibleAssistantTransportFailure,
    cancellableAssistantRequest,
    setResponding,
    setRespondingStartedAt,
    setInFlightAssistantRequest,
    setAssistantTransportFailure,
    savingDraftBeforeSend,
    refreshAssistantRequest,
    awaitRunningTurn,
    sendMessage,
    observeTurnPaint,
    attachedArtifactIds,
    setAttachedArtifactIds,
  }
}

export type ConversationTurnsState = ReturnType<typeof useConversationTurns>
