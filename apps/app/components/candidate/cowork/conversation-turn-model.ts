import {
  mapCandidateWorkspaceMessage,
  type CoworkWorkspaceBackendState,
  type CoworkWorkspaceSnapshot,
} from "@/lib/aiw/cowork-workspace"
import type {
  CandidateWorkspaceConversationResponse,
  CandidateWorkspaceMessage,
  CandidateWorkspaceQuestionAnswerMetadata,
  CandidateWorkspaceStartingSuggestionMetadata,
} from "@/lib/aiw/types"

import type {
  CoworkAssistantTransportFailure,
  CoworkConversationRenderItem,
  CoworkLiveTurnRenderItem,
  CoworkThreadMessage,
} from "./chat-thread"

export function nowLabel() {
  return new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
}

export type CoworkMessageState = {
  snapshot: CoworkWorkspaceSnapshot
  messages: CoworkThreadMessage[]
}

// A durable message keeps the ids of the sources sent with it (L346).
function threadMessage(message: CandidateWorkspaceMessage): CoworkThreadMessage {
  const attachedArtifactIds = message.attached_artifact_ids ?? []
  return {
    ...mapCandidateWorkspaceMessage(message),
    ...(attachedArtifactIds.length > 0 ? { attachedArtifactIds } : {}),
  }
}

export function withoutLocalMessage(
  state: CoworkMessageState,
  snapshot: CoworkWorkspaceSnapshot,
  localId: string,
): CoworkMessageState {
  const messages = state.snapshot === snapshot ? state.messages : snapshot.messages
  return { snapshot, messages: messages.filter((message) => message.id !== localId) }
}

// A structured send: a question answer, or the starting prompt from Try it.
export type CoworkSendMetadata =
  | CandidateWorkspaceQuestionAnswerMetadata
  | CandidateWorkspaceStartingSuggestionMetadata

export function assistantRequestHasDurableActionOrOutcome(
  items: CoworkWorkspaceBackendState["conversation"]["items"],
  requestMessageId: string,
): boolean {
  return items.some((item) => {
    if (item.kind === "assistant_failure") {
      return item.request_message_id === requestMessageId && item.can_retry
    }
    if (item.kind === "change_set") {
      return item.request_message_id === requestMessageId
    }
    if (item.kind === "assistant_turn") {
      return item.outcome === "stopped" && item.request_message_id === requestMessageId
    }
    return (
      item.message.role === "assistant" &&
      item.message.metadata.request_message_id === requestMessageId
    )
  })
}

function readActiveTurn(
  conversation: CandidateWorkspaceConversationResponse,
): CandidateWorkspaceConversationResponse["active_turn"] {
  return conversation.active_turn
}

// The thread's items: the durable conversation, then each local message the
// server has not returned yet, then the running turn's block; and the question
// that takes a free-text answer.
export function conversationRenderItems({
  backendState,
  messages,
  localMessages,
  persistedIdByLocalId,
  liveTurn,
}: {
  backendState: CoworkWorkspaceBackendState | undefined
  messages: CoworkThreadMessage[]
  localMessages: CoworkThreadMessage[]
  persistedIdByLocalId: ReadonlyMap<string, string>
  liveTurn: CoworkLiveTurnRenderItem | null
}) {
  // Each ended turn's progress block sits above its outcome (L530).
  const backendConversationItems: CoworkConversationRenderItem[] | null = backendState
    ? backendState.conversation.items.map<CoworkConversationRenderItem>((item) =>
        item.kind === "message"
          ? { kind: "message" as const, message: threadMessage(item.message) }
          : item,
      )
    : null
  const displayedItems: CoworkConversationRenderItem[] = backendConversationItems
    ? (() => {
        const backendMessages = backendConversationItems
          .filter((item): item is Extract<CoworkConversationRenderItem, { kind: "message" }> => item.kind === "message")
          .map((item) => item.message)
        const backendIds = new Set(backendMessages.map((message) => message.id))
        const pendingLocal = localMessages.filter((local) => {
          const persistedId = persistedIdByLocalId.get(local.id)
          if (persistedId && backendIds.has(persistedId)) return false
          return !backendMessages.some((message) => message.role === local.role && message.body === local.body)
        })
        return [...backendConversationItems, ...pendingLocal.map((message) => ({ kind: "message" as const, message }))]
      })()
    : messages.map((message) => ({ kind: "message", message }))
  const answeredQuestionIds = new Set(
    displayedItems.flatMap((item) =>
      item.kind === "message" && item.message.questionAnswer
        ? [item.message.questionAnswer.questionMessageId]
        : [],
    ),
  )
  const activeQuestion = [...displayedItems]
    .reverse()
    .find(
      (item): item is Extract<CoworkConversationRenderItem, { kind: "message" }> =>
        item.kind === "message" &&
        Boolean(item.message.assistantQuestion) &&
        !answeredQuestionIds.has(item.message.id),
    )?.message
  const activeFreeTextQuestion = activeQuestion?.assistantQuestion?.allowFreeText
    ? activeQuestion
    : undefined
  return { displayedItems: liveTurn ? [...displayedItems, liveTurn] : displayedItems, activeFreeTextQuestion }
}

// Whether the turn this client awaits has ended: the request's newest
// assistant_turn item exists and is not the failed turn a retry replaces.
function inFlightTurnEnded(
  items: CoworkWorkspaceBackendState["conversation"]["items"],
  request: { requestMessageId: string; retryOfAssistantTurnId: string | null },
): boolean {
  const newest = items.findLast(
    (item) => item.kind === "assistant_turn" && item.request_message_id === request.requestMessageId,
  )
  return newest?.kind === "assistant_turn" && newest.assistant_turn_id !== request.retryOfAssistantTurnId
}

// The running assistant turn as the thread and composer show it.
export function assistantTurnView({
  backendState,
  responding,
  respondingStartedAt,
  assistantTransportFailure,
  inFlightAssistantRequest,
}: {
  backendState: CoworkWorkspaceBackendState | undefined
  responding: boolean
  respondingStartedAt: number | null
  assistantTransportFailure: CoworkAssistantTransportFailure | null
  inFlightAssistantRequest: { requestMessageId: string; retryOfAssistantTurnId: string | null } | null
}) {
  // Reload/rehydration false-idle guard: the client `responding` flag is lost on
  // reload, but the conversation payload carries the authoritative in-flight turn.
  // `active_turn` is the unique started-but-not-terminal assistant turn at the
  // stream head — present even when the newest durable item is an old failure card
  // (a running retry), and null when the newest candidate message never started a
  // turn (a reload between message-persist and turn-start, which stays idle so the
  // composer is not stuck). Surface the job-running state while it is set.
  // Client `responding` still covers the optimistic window before the durable feed
  // catches up to a just-sent message.
  const activeTurn = backendState ? readActiveTurn(backendState.conversation) : null
  const effectiveResponding = responding || activeTurn !== null
  // A turn can outlive its POST: the ALB idle timeout fails the request while
  // the server keeps working. While active_turn still names the request, the
  // running block is the state; the card shows only if the turn ends with no
  // durable outcome for it.
  const visibleAssistantTransportFailure =
    assistantTransportFailure &&
    activeTurn?.request_message_id !== assistantTransportFailure.requestMessageId &&
    !assistantRequestHasDurableActionOrOutcome(
      backendState?.conversation.items ?? [],
      assistantTransportFailure.requestMessageId,
    )
      ? assistantTransportFailure
      : null
  // The running turn's block goes last: no other item enters the stream while a
  // turn runs. From Send or Retry until a poll returns active_turn, the block
  // has no steps. The block goes when the turn's ended item arrives, which then
  // shows the block, so the thread never shows both. Each Send and Retry sets
  // respondingStartedAt.
  // The clock counts the whole attempt from this tab's click, so it never goes
  // back when a poll names the turn. The attempt is the one this tab awaits, or
  // the one whose request failed while the server kept the turn running. A
  // turn this tab did not click, as after a reload, counts from the server start.
  const ownAttempt = inFlightAssistantRequest ?? assistantTransportFailure
  const clickedThisTurn =
    activeTurn !== null &&
    ownAttempt !== null &&
    ownAttempt.requestMessageId === activeTurn.request_message_id &&
    ownAttempt.retryOfAssistantTurnId === (activeTurn.retry_of_assistant_turn_id ?? null)
  const liveTurn: CoworkLiveTurnRenderItem | null = activeTurn
    ? {
        kind: "live_turn",
        assistantTurnId: activeTurn.assistant_turn_id,
        startedAt: (clickedThisTurn ? respondingStartedAt : null) ?? Date.parse(activeTurn.started_at),
        steps: activeTurn.progress.steps,
      }
    : responding &&
        respondingStartedAt !== null &&
        !(
          inFlightAssistantRequest &&
          inFlightTurnEnded(backendState?.conversation.items ?? [], inFlightAssistantRequest)
        )
      ? { kind: "live_turn", assistantTurnId: null, startedAt: respondingStartedAt, steps: [] }
      : null
  const cancellableAssistantRequest =
    inFlightAssistantRequest ??
    (activeTurn
      ? {
          requestMessageId: activeTurn.request_message_id,
          retryOfAssistantTurnId: activeTurn.retry_of_assistant_turn_id ?? null,
        }
      : null)
  return {
    effectiveResponding,
    visibleAssistantTransportFailure,
    liveTurn,
    cancellableAssistantRequest,
  }
}
