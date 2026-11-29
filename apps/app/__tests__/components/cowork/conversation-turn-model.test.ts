import { describe, expect, it } from "vitest"

import { assistantTurnView, conversationRenderItems } from "@/components/candidate/cowork/conversation-turn-model"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceConversationResponse } from "@/lib/aiw/types"

type Conversation = CandidateWorkspaceConversationResponse
type Item = Conversation["items"][number]

const START = "2026-11-07T10:00:00Z"
const END = "2026-11-07T10:01:10Z"

const message = (position: number, id: string, role: "candidate" | "assistant", metadata = {}): Item => ({
  kind: "message",
  stream_position: position,
  occurred_at: START,
  message: {
    message_id: id, tenant_id: "tenant-a", session_id: "session-1", role, body: id, metadata,
    seq: position, created_by_actor: role, created_at: START,
  },
})
const turn = (position: number, id: string, outcome: "completed" | "stopped" | "failed" = "completed"): Item => ({
  kind: "assistant_turn",
  stream_position: position,
  assistant_turn_id: id,
  request_message_id: "msg-ask",
  started_at: START,
  ended_at: END,
  outcome,
  steps: [],
})
const failure = (position: number, id: string): Item => ({
  kind: "assistant_failure",
  stream_position: position,
  occurred_at: END,
  request_message_id: "msg-ask",
  assistant_turn_id: id,
  error_code: "assistant_turn_provider_unavailable",
  can_retry: true,
})
const RUNNING = {
  request_message_id: "msg-ask",
  assistant_turn_id: "turn-2",
  started_at: START,
  progress: { steps: [{ kind: "model" as const, heading: "Planning the day", started_at: START, ended_at: null }] },
}

const state = (conversation: Conversation) => ({ conversation }) as unknown as CoworkWorkspaceBackendState

function view(
  conversation: Conversation,
  client: {
    responding?: boolean
    startedAt?: number
    request?: { requestMessageId: string; retryOfAssistantTurnId: string | null }
    transportFailure?: { requestMessageId: string; retryOfAssistantTurnId: string | null }
  } = {},
) {
  const backendState = state(conversation)
  const { liveTurn } = assistantTurnView({
    backendState,
    responding: client.responding ?? false,
    respondingStartedAt: client.startedAt ?? (client.responding ? Date.parse(START) : null),
    assistantTransportFailure: client.transportFailure ?? null,
    inFlightAssistantRequest: client.request ?? null,
  })
  return conversationRenderItems({ backendState, messages: [], localMessages: [], persistedIdByLocalId: new Map(), liveTurn })
    .displayedItems
}

const shape = (items: ReturnType<typeof view>) =>
  items.map((item) =>
    item.kind === "message"
      ? item.message.id
      : item.kind === "assistant_turn" || item.kind === "assistant_failure"
        ? `${item.kind}:${item.assistant_turn_id}`
        : item.kind === "live_turn"
          ? `live_turn:${item.assistantTurnId}`
          : item.kind,
  )

describe("conversation turn blocks (L530)", () => {
  it("places each ended turn's block above its outcome", () => {
    const items: Item[] = [
      message(1, "msg-ask", "candidate"),
      turn(2, "turn-1"),
      message(3, "msg-reply", "assistant", { request_message_id: "msg-ask" }),
      message(4, "msg-next", "candidate"),
      turn(5, "turn-2", "stopped"),
    ]

    expect(shape(view({ items, active_turn: null }))).toEqual([
      "msg-ask",
      "assistant_turn:turn-1",
      "msg-reply",
      "msg-next",
      "assistant_turn:turn-2",
    ])
  })

  it("puts the running turn's block last, with its progress and its server start", () => {
    const items = view({ items: [message(1, "msg-ask", "candidate")], active_turn: RUNNING })

    expect(shape(items)).toEqual(["msg-ask", "live_turn:turn-2"])
    expect(items.at(-1)).toMatchObject({ startedAt: Date.parse(START), steps: RUNNING.progress.steps })
  })

  it("counts the whole attempt from this tab's click, whether the server started it later or earlier", () => {
    const request = { requestMessageId: "msg-ask", retryOfAssistantTurnId: "turn-1" }
    const retry = { ...RUNNING, retry_of_assistant_turn_id: "turn-1" }
    for (const click of [Date.parse(START) - 3_000, Date.parse(START) + 2_000]) {
      const client = { responding: true, startedAt: click, request }
      expect(view({ items: [], active_turn: null }, client)).toMatchObject([{ startedAt: click }])
      expect(view({ items: [], active_turn: retry }, client)).toMatchObject([{ startedAt: click }])
    }
  })

  it("keeps the click when the request fails while the server keeps the turn running", () => {
    const click = Date.parse(START) - 3_000
    const transportFailure = { requestMessageId: "msg-ask", retryOfAssistantTurnId: null }

    expect(view({ items: [], active_turn: RUNNING }, { startedAt: click, transportFailure })).toMatchObject([
      { startedAt: click },
    ])
  })

  it("hides a lost request's Retry receipt once the conversation shows its turn stopped", () => {
    const { visibleAssistantTransportFailure } = assistantTurnView({
      backendState: state({ items: [message(1, "msg-ask", "candidate"), turn(2, "turn-1", "stopped")], active_turn: null }),
      responding: false,
      respondingStartedAt: null,
      assistantTransportFailure: { requestMessageId: "msg-ask", retryOfAssistantTurnId: null },
      inFlightAssistantRequest: null,
    })

    expect(visibleAssistantTransportFailure).toBeNull()
  })

  it("counts from the server start for a turn this tab did not click, as after a reload", () => {
    const otherAttempt = { requestMessageId: "msg-ask", retryOfAssistantTurnId: "turn-1" }

    expect(view({ items: [], active_turn: RUNNING }, { startedAt: Date.parse(START) - 9_000 })).toMatchObject([
      { startedAt: Date.parse(START) },
    ])
    expect(
      view({ items: [], active_turn: RUNNING }, { responding: true, startedAt: 0, request: otherAttempt }),
    ).toMatchObject([{ startedAt: Date.parse(START) }])
  })

  it("shows an unnamed block from Send until a poll names the turn", () => {
    const items = view(
      { items: [], active_turn: null },
      { responding: true, request: { requestMessageId: "msg-ask", retryOfAssistantTurnId: null } },
    )

    expect(items).toEqual([{ kind: "live_turn", assistantTurnId: null, startedAt: Date.parse(START), steps: [] }])
  })

  it("drops the running block once the turn's ended item arrives, before the client settles", () => {
    const conversation = {
      items: [message(1, "msg-ask", "candidate"), turn(2, "turn-1"), message(3, "msg-reply", "assistant")],
      active_turn: null,
    }

    expect(shape(view(conversation, { responding: true, request: { requestMessageId: "msg-ask", retryOfAssistantTurnId: null } })))
      .toEqual(["msg-ask", "assistant_turn:turn-1", "msg-reply"])
  })

  it("shows a retry's block below the failed turn until the retry's own ended item arrives", () => {
    const failed = [message(1, "msg-ask", "candidate"), turn(2, "turn-1", "failed"), failure(3, "turn-1")]
    const retry = { requestMessageId: "msg-ask", retryOfAssistantTurnId: "turn-1" }

    expect(shape(view({ items: failed, active_turn: null }, { responding: true, request: retry }))).toEqual([
      "msg-ask",
      "assistant_turn:turn-1",
      "assistant_failure:turn-1",
      "live_turn:null",
    ])
    expect(shape(view({ items: [...failed, turn(4, "turn-2"), message(5, "msg-reply", "assistant")], active_turn: null }, { responding: true, request: retry })))
      .toEqual(["msg-ask", "assistant_turn:turn-1", "assistant_failure:turn-1", "assistant_turn:turn-2", "msg-reply"])
  })
})
