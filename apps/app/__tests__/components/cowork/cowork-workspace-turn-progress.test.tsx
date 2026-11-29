/**
 * The turn-progress block in the Cowork Workspace when the candidate stops a
 * send (L530): before the turn starts, and during its first model call.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkSnapshot, servedApi } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CandidateWorkspaceConversationResponse, CandidateWorkspaceMessage } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

type Conversation = CandidateWorkspaceConversationResponse
type TurnResponse = Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>
type TurnItem = Extract<NonNullable<Conversation["items"]>[number], { kind: "assistant_turn" }>

const T0 = Date.parse("2026-11-07T10:00:00Z")
const at = (seconds: number) => new Date(T0 + seconds * 1000).toISOString()
const ASK: CandidateWorkspaceMessage = {
  message_id: "msg-request",
  tenant_id: "tenant-a",
  session_id: "session-1",
  role: "candidate",
  body: "Draft the email to Dana",
  metadata: { interaction_type: "ask" },
  seq: 1,
  created_by_actor: "candidate",
  created_at: at(0),
}
const askItem = { kind: "message" as const, stream_position: 1, occurred_at: at(0), message: ASK }
const CANCELLED: TurnResponse = { kind: "cancelled", outcome: "cancelled", turn_id: "turn-1" }

const stopped = (startedAt: string, endedAt: string, steps: TurnItem["steps"]): Conversation => ({
  active_turn: null,
  items: [askItem, {
    kind: "assistant_turn", stream_position: 2, assistant_turn_id: "turn-1", request_message_id: "msg-request",
    started_at: startedAt, ended_at: endedAt, outcome: "stopped", steps,
  }],
})

const advance = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

// Renders the workspace on fake timers and sends one ask whose turn runs until
// the test ends it. Each conversation read returns the current `durable()`.
async function sendAsk(durable: () => Conversation) {
  vi.useFakeTimers()
  vi.setSystemTime(T0)
  let endTurn!: (response: TurnResponse) => void
  const api = servedApi<CoworkWorkspaceApi>({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation: vi.fn(async () => durable()),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: null,
      timebox_deadline_at: null,
      deliverables: buildCoworkSnapshot("empty").task.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: null,
        selected_artifact_title: null,
        eligible_artifact_ids: [],
        linked_elsewhere: [],
      })),
    }),
    postWorkspaceMessage: vi.fn().mockResolvedValue(ASK),
    assistantTurn: vi.fn(() => new Promise<TurnResponse>((resolve) => (endTurn = resolve))),
    cancelAssistantTurn: vi.fn().mockResolvedValue({ turn_id: "turn-1", status: "cancelled" }),
  })
  render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
  await advance(10)
  const input = screen.getByLabelText("Ask the AI Assistant")
  fireEvent.change(input, { target: { value: ASK.body } })
  fireEvent.keyDown(input, { key: "Enter" })
  await advance(10)
  return { api, endTurn: (response: TurnResponse) => endTurn(response) }
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe("Cowork Workspace — the turn-progress block after a Stop (L530)", () => {
  it("shows a plain Stopped · 0s header when Stop comes before the turn starts", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { api, endTurn } = await sendAsk(() => durable)

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await advance(10)
    expect(api.cancelAssistantTurn).toHaveBeenCalledWith("msg-request")
    // A stop before the turn starts leaves a turn item with no step and no duration.
    durable = stopped(at(1), at(1), [])
    endTurn(CANCELLED)
    await advance(10)

    expect(screen.getByText("Stopped").closest("p")).toHaveTextContent("Stopped · 0s")
    expect(screen.queryByRole("button", { name: "Stopped" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
  })

  it("keeps the header a focused, open button when Stop cuts off the first model call", async () => {
    const thinking = { kind: "model" as const, heading: null, started_at: at(1), ended_at: null }
    let durable: Conversation = { active_turn: null, items: [] }
    const { endTurn } = await sendAsk(() => durable)
    durable = {
      active_turn: {
        request_message_id: "msg-request", assistant_turn_id: "turn-1", started_at: at(1),
        progress: { steps: [thinking] },
      },
      items: [askItem],
    }
    await advance(4100)
    const header = screen.getByRole("button", { name: "Thinking" })
    fireEvent.click(header)
    header.focus()

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await advance(10)
    // The server ends the turn with the model call it cut off, unnamed.
    durable = stopped(at(1), at(3), [thinking])
    endTurn(CANCELLED)
    await advance(10)

    const done = screen.getByRole("button", { name: "Stopped" })
    expect(done).toBe(header)
    expect(done).toHaveTextContent("Stopped · 2s")
    expect(done).toHaveAttribute("aria-expanded", "true")
    expect(done).toHaveFocus()
    expect(screen.getByText("Thinking · 2s · stopped")).toBeInTheDocument()
  })
})

// L607: a turn that outlasts the POST's wait answers 202 "running" and ends on
// the server; the page reads its outcome from the conversation poll.
describe("Cowork Workspace — a turn whose POST answers 202 running (L607)", () => {
  const thinking = { kind: "model" as const, heading: null, started_at: at(1), ended_at: null }
  const running = (turnId = "turn-1", startedAt = at(1), retryOf?: string): Conversation => ({
    active_turn: {
      request_message_id: "msg-request", assistant_turn_id: turnId, ...(retryOf ? { retry_of_assistant_turn_id: retryOf } : {}),
      started_at: startedAt, progress: { steps: [{ ...thinking, started_at: startedAt }] },
    },
    items: [askItem],
  })
  const failure = (turnId: string) => ({
    kind: "assistant_failure" as const, stream_position: 2, occurred_at: at(5), request_message_id: "msg-request",
    assistant_turn_id: turnId, error_code: "assistant_turn_provider_unavailable", can_retry: true,
  })
  const RUNNING: TurnResponse = { kind: "running", turn_id: "turn-1" }

  it("keeps the turn running with no failure card and shows the reply the poll returns", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { api, endTurn } = await sendAsk(() => durable)
    durable = running()
    endTurn(RUNNING)
    await advance(10)
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument()
    expect(screen.queryByText("Response unavailable")).toBeNull()

    const reply = { ...ASK, message_id: "msg-reply", role: "assistant" as const, body: "Here is the email.", seq: 2,
      metadata: { request_message_id: "msg-request" }, created_by_actor: "ai_assistant" }
    durable = { active_turn: null, items: [askItem, { kind: "message", stream_position: 2, occurred_at: at(5), message: reply }] }
    await advance(2100)
    expect(screen.getByText("Here is the email.")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
    expect(screen.queryByText("Response unavailable")).toBeNull()
    expect(api.assistantTurn).toHaveBeenCalledTimes(1)
  })

  it("shows today's failure receipt with one Retry when the turn fails after the 202", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { api, endTurn } = await sendAsk(() => durable)
    durable = running()
    endTurn(RUNNING)
    await advance(2100)
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()

    durable = { active_turn: null, items: [askItem, failure("turn-1")] }
    await advance(2100)
    expect(screen.getAllByText("Response unavailable")).toHaveLength(1)
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
    expect(api.assistantTurn).toHaveBeenCalledTimes(1)
  })

  it("shows the stopped state when the candidate stops the turn after the 202", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { api, endTurn } = await sendAsk(() => durable)
    durable = running()
    endTurn(RUNNING)
    await advance(2100)

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    durable = stopped(at(1), at(3), [thinking])
    await advance(10)
    expect(api.cancelAssistantTurn).toHaveBeenCalledWith("msg-request")
    expect(screen.getByRole("button", { name: "Stopped" })).toHaveTextContent("Stopped · 2s")
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()
  })

  it("keeps a retry answered 202 in flight: the failed receipt stays hidden and the clock counts from the click", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { api, endTurn } = await sendAsk(() => durable)
    durable = { active_turn: null, items: [askItem, failure("turn-1")] }
    endTurn(RUNNING)
    await advance(10)

    const clickedAt = Date.now()
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(10)
    expect(api.assistantTurn).toHaveBeenLastCalledWith("msg-request", "turn-1")
    // The server names the retry 3 s after the click, so the two clocks differ.
    durable = { ...running("turn-2", new Date(clickedAt + 3000).toISOString(), "turn-1"), items: [askItem, failure("turn-1")] }
    endTurn({ kind: "running", turn_id: "turn-2" })
    await advance(5000)
    expect(screen.queryByText("Response unavailable")).toBeNull()
    expect(screen.getByRole("button", { name: "Thinking" })).toHaveTextContent("Thinking · 5s")
    expect(api.assistantTurn).toHaveBeenCalledTimes(2)
  })

  it("keeps one Retry when a retry answered 202 ends with no outcome", async () => {
    let durable: Conversation = { active_turn: null, items: [] }
    const { endTurn } = await sendAsk(() => durable)
    durable = { active_turn: null, items: [askItem, failure("turn-1")] }
    endTurn(RUNNING)
    await advance(10)

    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(10)
    // The claimed retry turns the old receipt into "Retry requested.".
    const claimed = { ...failure("turn-1"), can_retry: false }
    durable = { ...running("turn-2", at(2), "turn-1"), items: [askItem, claimed] }
    endTurn({ kind: "running", turn_id: "turn-2" })
    await advance(2100)
    durable = { active_turn: null, items: [askItem, claimed] }
    await advance(2100)
    expect(screen.getByText("Retry requested.")).toBeInTheDocument()
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
  })
})
