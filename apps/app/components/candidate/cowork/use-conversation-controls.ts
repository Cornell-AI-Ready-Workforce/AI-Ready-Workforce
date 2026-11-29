"use client"

import { useRef, useState, type RefObject } from "react"

import { resolveConversationAutoScroll } from "@/lib/aiw/conversation-scroll"
import type { CoworkQuestionOption } from "@/lib/aiw/cowork-workspace"
import type {
  CandidateWorkspaceAssistantTurnOutcome,
  CandidateWorkspaceConversationAssistantFailureItem,
} from "@/lib/aiw/types"

import type { CoworkAssistantTransportFailure } from "./chat-thread"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { backendErrorMessage } from "./cowork-workspace-backend"
import type { ConversationTurnsState } from "./use-conversation-turns"

// What the candidate does around a turn: answer a question, send or queue from
// the composer, retry a failed turn, or stop a running one; and the scroll that
// keeps the newest content in view.
export function useConversationControls({
  api,
  workspaceMutable,
  turns,
  conversationScrollRef,
  scrollThreadToEndRef,
  setBackendActionError,
}: {
  api: CoworkWorkspaceApi | null
  workspaceMutable: boolean
  turns: ConversationTurnsState
  conversationScrollRef: RefObject<HTMLDivElement | null>
  scrollThreadToEndRef: RefObject<boolean>
  setBackendActionError: (error: string | null) => void
}) {
  const {
    displayedItems,
    activeFreeTextQuestion,
    effectiveResponding,
    cancellableAssistantRequest,
    setResponding,
    setRespondingStartedAt,
    setInFlightAssistantRequest,
    setAssistantTransportFailure,
    refreshAssistantRequest,
    awaitRunningTurn,
    sendMessage,
  } = turns
  const [retryingAssistantTurnId, setRetryingAssistantTurnId] = useState<string | null>(null)
  const [stopPending, setStopPending] = useState(false)
  const [queuedDraft, setQueuedDraft] = useState<string | null>(null)
  const lastRenderedConversationItemCountRef = useRef(0)
  const lastConversationScrollHeightRef = useRef(0)
  // The queued body as the commit-time drain owner sees it. Cleared before the
  // send so a draft can never leave twice, whichever commit observes idle first.
  const queuedDraftRef = useRef<string | null>(null)

  const retryAssistantTransportFailure = (
    failure: CoworkAssistantTransportFailure,
  ) => {
    const assistantTurn = api?.assistantTurn?.bind(api)
    if (!assistantTurn || effectiveResponding || retryingAssistantTurnId) return
    const transportTurnId = `transport:${failure.requestMessageId}:${failure.retryOfAssistantTurnId ?? "initial"}`
    setBackendActionError(null)
    setResponding(true)
    // A retry is an attempt of its own, so its clock starts at the click.
    setRespondingStartedAt(Date.now())
    setRetryingAssistantTurnId(transportTurnId)
    setInFlightAssistantRequest({
      requestMessageId: failure.requestMessageId,
      retryOfAssistantTurnId: failure.retryOfAssistantTurnId,
    })

    const runRetry = async () => {
      let assistantTurnSucceeded = false
      let turnOutcome: CandidateWorkspaceAssistantTurnOutcome | undefined
      try {
        const turn = failure.retryOfAssistantTurnId
          ? await assistantTurn(
              failure.requestMessageId,
              failure.retryOfAssistantTurnId,
            )
          : await assistantTurn(failure.requestMessageId)
        if (turn.kind === "running") await awaitRunningTurn(failure.requestMessageId, turn.turn_id)
        else turnOutcome = turn.outcome
        // A 202 is no ended turn: only the conversation settles it (L607).
        assistantTurnSucceeded = turn.kind !== "running"
      } catch {
        // The durable feed decides whether this attempt failed or the transport did.
      }
      scrollThreadToEndRef.current = true
      const requestState = await refreshAssistantRequest(failure.requestMessageId)
      setAssistantTransportFailure(
        turnOutcome === "cancelled" ||
          (assistantTurnSucceeded && requestState !== "unreachable") ||
          requestState === "settled"
          ? null
          : failure,
      )
      setRetryingAssistantTurnId(null)
      setResponding(false)
      setInFlightAssistantRequest(null)
    }
    void runRetry()
  }

  const retryAssistantFailure = (
    item: CandidateWorkspaceConversationAssistantFailureItem,
  ) => {
    const assistantTurn = api?.assistantTurn?.bind(api)
    if (!assistantTurn || effectiveResponding || retryingAssistantTurnId) return
    setBackendActionError(null)
    setResponding(true)
    setRespondingStartedAt(Date.now())
    setRetryingAssistantTurnId(item.assistant_turn_id)
    setInFlightAssistantRequest({
      requestMessageId: item.request_message_id,
      retryOfAssistantTurnId: item.assistant_turn_id,
    })

    const runRetry = async () => {
      let assistantTurnSucceeded = false
      let turnOutcome: CandidateWorkspaceAssistantTurnOutcome | undefined
      try {
        const turn = await assistantTurn(
          item.request_message_id,
          item.assistant_turn_id,
        )
        if (turn.kind === "running") await awaitRunningTurn(item.request_message_id, turn.turn_id)
        else turnOutcome = turn.outcome
        // A 202 is no ended turn: only the conversation settles it (L607).
        assistantTurnSucceeded = turn.kind !== "running"
      } catch {
        // The durable feed decides whether this attempt failed or the transport did.
      }
      scrollThreadToEndRef.current = true
      const requestState = await refreshAssistantRequest(item.request_message_id)
      setAssistantTransportFailure(
        turnOutcome === "cancelled" ||
          (assistantTurnSucceeded && requestState !== "unreachable") ||
          requestState === "settled"
          ? null
          : {
              requestMessageId: item.request_message_id,
              retryOfAssistantTurnId: item.assistant_turn_id,
            },
      )
      setBackendActionError(null)
      setRetryingAssistantTurnId(null)
      setResponding(false)
      setInFlightAssistantRequest(null)
    }
    void runRetry()
  }

  const answerQuestion = (questionMessageId: string, option: CoworkQuestionOption) => {
    void sendMessage(option.label, {
      interaction_type: "question_answer",
      question_message_id: questionMessageId,
      selected_option_id: option.id,
      free_text: null,
    })
  }

  const sendComposerMessage = (body: string): Promise<boolean> => {
    if (!activeFreeTextQuestion) {
      return sendMessage(body)
    }
    return sendMessage(body, {
      interaction_type: "question_answer",
      question_message_id: activeFreeTextQuestion.id,
      selected_option_id: null,
      free_text: body,
    })
  }

  const changeQueuedDraft = (body: string | null) => {
    queuedDraftRef.current = body
    setQueuedDraft(body)
  }

  // Single owner of the turn-end transition. Like syncConversationScroll above,
  // this callback ref runs on every commit (fresh identity each render), so it
  // sees the idle transition whether the turn was this client's own promise or
  // one restored from active_turn and cleared by the poll. It sends through the
  // render-current sendComposerMessage, so the queued ask carries the context
  // chips, open file, and question state the candidate can see at that moment —
  // not the ones a frozen closure captured earlier. Clearing before sending
  // keeps it to exactly one send across commits.
  const drainQueuedDraft = (node: HTMLElement | null) => {
    if (!node || !workspaceMutable || effectiveResponding) return
    const queued = queuedDraftRef.current
    if (queued === null) return
    queuedDraftRef.current = null
    setQueuedDraft(null)
    if (queued.trim()) void sendComposerMessage(queued)
  }

  const stopAssistantTurn = () => {
    const cancelAssistantTurn = api?.cancelAssistantTurn?.bind(api)
    const request = cancellableAssistantRequest
    if (!cancelAssistantTurn || !request || stopPending) return
    const requestMessageId = request.requestMessageId
    setStopPending(true)
    setBackendActionError(null)

    const runCancel = async () => {
      try {
        // A retry is named by the turn it replaces: the server derives the retry
        // turn from it, so Stop lands even before the retry's start does.
        const cancelled = request.retryOfAssistantTurnId
          ? await cancelAssistantTurn(requestMessageId, request.retryOfAssistantTurnId)
          : await cancelAssistantTurn(requestMessageId)
        // Land the projected stopped item now instead of waiting for the poll.
        // already_finished means a real reply exists — nothing to refresh for.
        if (cancelled.status === "cancelled") await refreshAssistantRequest(requestMessageId)
      } catch (error) {
        setBackendActionError(backendErrorMessage(error))
      }
      setStopPending(false)
    }
    void runCancel()
  }

  // Keep the thread pinned to the newest messages without fighting a candidate
  // who has scrolled up. This callback ref runs on every commit (a fresh
  // function identity each render), so it also catches messages appended by the
  // durable refetch/poll — no Effect needed. A forced sync (own send, reload)
  // always jumps to the end; an append only follows when the viewport was
  // already at/near the bottom before the new content committed.
  const syncConversationScroll = (node: HTMLDivElement | null) => {
    conversationScrollRef.current = node
    if (!node) return
    const forced = scrollThreadToEndRef.current
    const scrollToEnd = resolveConversationAutoScroll({
      forced,
      grew: displayedItems.length > lastRenderedConversationItemCountRef.current,
      scrollTop: node.scrollTop,
      clientHeight: node.clientHeight,
      previousScrollHeight: lastConversationScrollHeightRef.current,
    })
    lastRenderedConversationItemCountRef.current = displayedItems.length
    lastConversationScrollHeightRef.current = node.scrollHeight
    if (!scrollToEnd) return
    queueMicrotask(() => {
      node.scrollTop = node.scrollHeight
      if (forced) scrollThreadToEndRef.current = false
    })
  }

  return {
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
  }
}

export type ConversationControlsState = ReturnType<typeof useConversationControls>
