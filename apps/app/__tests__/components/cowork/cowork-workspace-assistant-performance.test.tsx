/**
 * Operational timings of a candidate send (lib/aiw/performance): the first
 * visible reply and the terminal turn, through the workspace composer, with
 * the batch the page sends when the candidate leaves it.
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { readFileSync } from "node:fs"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { focusManager } from "@tanstack/react-query"

import { served } from "@/__tests__/factories/server-format"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { appPath } from "@/__tests__/test-paths"
import { buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import { installPerformanceReporting } from "@/lib/aiw/performance"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceConversationResponse, CandidateWorkspaceMessage } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

const empty = buildCoworkSnapshot("empty")
const TRACE_PARENT = /^00-[0-9a-f]{32}-[0-9a-f]{16}-00$/
type Measurement = { operation: string; outcome: string; trace_parent?: string }
type Conversation = CandidateWorkspaceConversationResponse

function message(role: "candidate" | "assistant", body: string, seq: number): CandidateWorkspaceMessage {
  return {
    message_id: role === "candidate" ? "msg-request" : "msg-reply",
    tenant_id: "tenant-a",
    session_id: "session-1",
    role,
    body,
    metadata: role === "candidate" ? { interaction_type: "ask" } : { request_message_id: "msg-request" },
    seq,
    created_by_actor: role === "candidate" ? "candidate" : "ai_assistant",
    created_at: "2026-07-29T17:00:00Z",
  }
}

const ASK = message("candidate", "Tighten the kickoff email.", 1)
const asked: Conversation = {
  active_turn: null,
  items: [{ kind: "message", stream_position: 1, occurred_at: ASK.created_at, message: ASK }],
}
const answered: Conversation = {
  active_turn: null,
  items: [...asked.items, { kind: "message", stream_position: 2, occurred_at: ASK.created_at, message: message("assistant", "Here is a tighter draft.", 2) }],
}
const failed: Conversation = {
  active_turn: null,
  items: [
    ...asked.items,
    {
      kind: "assistant_failure",
      stream_position: 2,
      occurred_at: ASK.created_at,
      request_message_id: "msg-request",
      assistant_turn_id: "turn-failed",
      error_code: "assistant_turn_provider_unavailable",
      can_retry: true,
    },
  ],
}

// The conversation each read returns: the first load, then `after` once the
// turn has ended.
function workspaceApi(after: Conversation, overrides: Partial<CoworkWorkspaceApi> = {}) {
  let turnEnded = false
  const api: CoworkWorkspaceApi = {
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation: vi.fn(async () => (turnEnded ? after : { active_turn: null, items: [] })),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: null,
      timebox_deadline_at: null,
      timebox_state: "running",
      deliverables: empty.task.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: null,
        selected_artifact_title: null,
        eligible_artifact_ids: [],
        linked_elsewhere: [],
      })),
    }),
    postWorkspaceMessage: vi.fn().mockResolvedValue(ASK),
    cancelAssistantTurn: vi.fn().mockResolvedValue({ turn_id: "turn-1", status: "cancelled" }),
    ...overrides,
  }
  const turn = overrides.assistantTurn ?? vi.fn().mockResolvedValue({ kind: "assistant_message" })
  api.assistantTurn = vi.fn(async (...args: Parameters<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>) => {
    try {
      return await turn(...args)
    } finally {
      turnEnded = true
    }
  })
  return api
}

async function send(api: CoworkWorkspaceApi, { mounted = true } = {}) {
  const view = render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
  const input = screen.getByLabelText("Ask the AI Assistant")
  await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())
  fireEvent.change(input, { target: { value: ASK.body } })
  fireEvent.keyDown(input, { key: "Enter" })
  if (mounted) await waitFor(() => expect(screen.queryByText("Thinking")).toBeNull())
  return view
}

// The page closes two hours after the candidate left the workspace. A timing
// still pending then is past the intake range and dropped, so only one the
// workspace ended when they left is sent.
function closePageLater() {
  const now = performance.now()
  vi.spyOn(performance, "now").mockReturnValue(now + 7_200_000)
}

function type(body: string) {
  const input = screen.getByLabelText("Ask the AI Assistant")
  fireEvent.change(input, { target: { value: body } })
  fireEvent.keyDown(input, { key: "Enter" })
}

// An open deck Output with an unsaved edit, so a send first saves the deck.
async function openDirtyDeck(saveWorkspaceArtifactRevision: CoworkWorkspaceApi["saveWorkspaceArtifactRevision"]) {
  const owner = { tenant_id: "tenant-a", session_id: "session-1", created_by_actor: "candidate", created_at: ASK.created_at }
  const deck: CandidateWorkspaceArtifact = served({
    ...owner,
    artifact_id: "artifact-deck",
    artifact_type: "html",
    title: "workforce_plan.html",
    status: "active",
    latest_revision_id: "deck-revision-3",
    latest_revision: {
      ...owner,
      revision_id: "deck-revision-3",
      artifact_id: "artifact-deck",
      parent_revision_id: null,
      revision_number: 3,
      content: readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8"),
      content_hash: "hash",
      metadata: { path: "outputs/workforce_plan.html", content_mode: "deck_html_v1" },
      created_from_changeset_id: null,
    },
    updated_at: ASK.created_at,
  })
  const api = workspaceApi(answered, {
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [deck] }),
    getWorkspaceArtifact: vi.fn().mockResolvedValue(deck),
    saveWorkspaceArtifactRevision,
  })
  const view = render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} directEditEnabled />)
  const rail = await screen.findByRole("complementary", { name: "Files & activity" })
  fireEvent.click(await within(rail).findByRole("button", { name: "Open workforce_plan.html" }))
  expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
  // jsdom cannot type into contenteditable: the text node changes and an input event announces it.
  const bullet = screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
  fireEvent.click(bullet)
  ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
  fireEvent.input(bullet)
  expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
  type(ASK.body)
  return { api, view }
}

function afterNextPaint() {
  return new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)))
}

function sentMeasurements(): Measurement[] {
  window.dispatchEvent(new Event("pagehide"))
  return vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => url === "/api/telemetry/performance")
    .flatMap(([, init]) => (JSON.parse(String(init?.body)) as { measurements: Measurement[] }).measurements)
    .filter((measurement) => measurement.operation.startsWith("assistant."))
    .map(({ operation, outcome, trace_parent }) => ({ operation, outcome, ...(trace_parent ? { trace_parent } : {}) }))
}

beforeAll(() => {
  vi.stubEnv("NEXT_PUBLIC_AIW_TELEMETRY_ENABLED", "true")
  installPerformanceReporting()
})

afterAll(() => {
  vi.unstubAllEnvs()
})

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
})

afterEach(() => {
  cleanup()
  window.dispatchEvent(new Event("pagehide"))
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("Cowork Workspace — assistant turn timings", () => {
  it("times the first reply and the settled turn once, with one trace on the send's own requests", async () => {
    const api = workspaceApi(answered)
    await send(api)
    expect(await screen.findByText("Here is a tighter draft.")).toBeInTheDocument()
    await afterNextPaint()

    const traceParent = vi.mocked(api.postWorkspaceMessage).mock.calls[0][2]
    expect(traceParent).toMatch(TRACE_PARENT)
    expect(vi.mocked(api.assistantTurn!).mock.calls[0]).toEqual(["msg-request", undefined, traceParent])
    // Of the conversation reads, only the turn's own refresh is the send's.
    const reads = vi.mocked(api.getWorkspaceConversation).mock.calls.map((call) => call[1])
    expect(reads[0]).toBeUndefined()
    expect(reads.filter(Boolean)).toEqual([traceParent])
    expect(sentMeasurements()).toEqual([
      { operation: "assistant.first_response", outcome: "ok" },
      { operation: "assistant.complete", outcome: "ok", trace_parent: traceParent },
    ])
  })

  it("reports a turn the durable conversation shows as failed as an error", async () => {
    await send(workspaceApi(failed))
    await afterNextPaint()

    expect(sentMeasurements()).toEqual([
      { operation: "assistant.first_response", outcome: "error" },
      { operation: "assistant.complete", outcome: "error", trace_parent: expect.stringMatching(TRACE_PARENT) },
    ])
  })

  it("reports a transport failure with no durable outcome, and a message that never stored, as errors", async () => {
    await send(workspaceApi(asked, { assistantTurn: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) }))
    await afterNextPaint()
    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "error"],
      ["assistant.complete", "error"],
    ])
    cleanup()
    vi.mocked(fetch).mockClear()

    const api = workspaceApi(asked, { postWorkspaceMessage: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) })
    await send(api)
    await afterNextPaint()
    expect(api.assistantTurn).not.toHaveBeenCalled()
    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "error"],
      ["assistant.complete", "error"],
    ])
  })

  // L607: a 202 "running" answer is not the turn's end; the outcome item is.
  it.each([["ok", answered], ["error", failed]] as const)(
    "settles a turn whose POST answered 202 running on its %s outcome item",
    async (outcome, after) => {
      let current: Conversation = { active_turn: null, items: [] }
      const running: Conversation = {
        ...asked,
        active_turn: { request_message_id: "msg-request", assistant_turn_id: "turn-1", started_at: ASK.created_at, progress: { steps: [] } },
      }
      const api = workspaceApi(after, {
        getWorkspaceConversation: vi.fn(async () => current),
        assistantTurn: vi.fn(async () => {
          current = running
          return { kind: "running" as const, turn_id: "turn-1" }
        }),
      })
      await send(api, { mounted: false })
      await waitFor(() => expect(api.assistantTurn).toHaveBeenCalled())
      await act(() => new Promise((resolve) => setTimeout(resolve, 50)))
      current = after
      await screen.findByText(outcome === "ok" ? "Here is a tighter draft." : "Response unavailable", undefined, { timeout: 4000 })
      await afterNextPaint()

      expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
        ["assistant.first_response", outcome],
        ["assistant.complete", outcome],
      ])
    },
  )

  it("reports a turn the candidate stopped as cancelled", async () => {
    await send(workspaceApi(asked, { assistantTurn: vi.fn().mockResolvedValue({ outcome: "cancelled" }) }))
    await afterNextPaint()

    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "cancelled"],
      ["assistant.complete", "cancelled"],
    ])
  })

  it("reports a lost turn that the conversation shows as stopped as cancelled", async () => {
    const stopped: Conversation = {
      active_turn: null,
      items: [...asked.items, {
        kind: "assistant_turn", stream_position: 2, assistant_turn_id: "turn-1", request_message_id: "msg-request",
        started_at: ASK.created_at, ended_at: ASK.created_at, outcome: "stopped", steps: [],
      }],
    }
    await send(workspaceApi(stopped, { assistantTurn: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) }))
    await afterNextPaint()

    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "cancelled"],
      ["assistant.complete", "cancelled"],
    ])
  })

  it("cancels a running turn the candidate leaves the workspace during", async () => {
    let finishTurn!: () => void
    const api = workspaceApi(answered, {
      assistantTurn: vi.fn(() => new Promise<never>((resolve) => (finishTurn = () => resolve({ kind: "assistant_message" } as never)))),
    })
    const { unmount } = await send(api, { mounted: false })
    await waitFor(() => expect(api.assistantTurn).toHaveBeenCalled())

    unmount()
    await act(async () => finishTurn())
    await afterNextPaint()
    closePageLater()

    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "cancelled"],
      ["assistant.complete", "cancelled"],
    ])
  })

  it("cancels a send the candidate leaves the workspace during while its deck saves", async () => {
    const { api, view } = await openDirtyDeck(vi.fn(() => new Promise<never>(() => {})))
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()

    view.unmount()
    closePageLater()

    expect(sentMeasurements().map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "cancelled"],
      ["assistant.complete", "cancelled"],
    ])
  })

  it("does not time a send whose deck save fails, since no message goes out", async () => {
    const { api } = await openDirtyDeck(vi.fn().mockRejectedValue(new CandidateApiError("The workspace request could not be completed.", 503, "candidate_request_failed")))
    await waitFor(() => expect(screen.getByLabelText("Ask the AI Assistant")).toHaveValue(ASK.body))
    cleanup()

    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
    expect(sentMeasurements()).toEqual([])
  })

  it("times a queued send and the turn it waited behind, each to its own reply", async () => {
    const SECOND = { ...ASK, message_id: "msg-second", body: "Now shorten it.", seq: 3 }
    const replied = new Set<string>()
    const reply = (request: CandidateWorkspaceMessage, body: string, seq: number) => ({
      kind: "message" as const,
      stream_position: seq,
      occurred_at: ASK.created_at,
      message: { ...message("assistant", body, seq), message_id: `reply-${seq}`, metadata: { request_message_id: request.message_id } },
    })
    let finishFirst!: () => void
    const api = workspaceApi(asked, {
      getWorkspaceConversation: vi.fn(async () => ({
        active_turn: null,
        items: [
          ...(replied.has("first") ? [...asked.items, reply(ASK, "First reply.", 2)] : []),
          ...(replied.has("second") ? [{ kind: "message" as const, stream_position: 3, occurred_at: ASK.created_at, message: SECOND }, reply(SECOND, "Second reply.", 4)] : []),
        ],
      })),
      postWorkspaceMessage: vi.fn().mockResolvedValueOnce(ASK).mockResolvedValueOnce(SECOND),
      assistantTurn: vi.fn()
        .mockImplementationOnce(() => new Promise((resolve) => (finishFirst = () => (replied.add("first"), resolve({ kind: "assistant_message" } as never)))))
        .mockImplementationOnce(async () => (replied.add("second"), { kind: "assistant_message" })),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())
    type(ASK.body)
    await waitFor(() => expect(api.assistantTurn).toHaveBeenCalledTimes(1))
    type(SECOND.body)
    expect(screen.getByText("Queued")).toBeInTheDocument()

    // The first turn's last commit also sends the queued draft.
    await act(async () => finishFirst())
    expect(await screen.findByText("Second reply.")).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText("Thinking")).toBeNull())
    await afterNextPaint()

    const sent = sentMeasurements()
    expect(sent.map(({ operation, outcome }) => [operation, outcome])).toEqual([
      ["assistant.first_response", "ok"],
      ["assistant.complete", "ok"],
      ["assistant.first_response", "ok"],
      ["assistant.complete", "ok"],
    ])
    expect(sent[1].trace_parent).not.toBe(sent[3].trace_parent)
  })

  it("does not time a turn the workspace finds already running, or its later polls", async () => {
    const running: Conversation = {
      active_turn: { assistant_turn_id: "turn-1", request_message_id: "msg-request", started_at: "2026-07-29T17:00:00Z", activity: [], progress: { steps: [] } },
      items: asked.items,
    } as unknown as Conversation
    const api = workspaceApi(answered, { getWorkspaceConversation: vi.fn().mockResolvedValueOnce(running).mockResolvedValue(answered) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())

    // The next poll finds the turn answered.
    act(() => (focusManager.setFocused(false), focusManager.setFocused(true)))
    expect(await screen.findByText("Here is a tighter draft.")).toBeInTheDocument()
    await afterNextPaint()

    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
    expect(sentMeasurements()).toEqual([])
  })
})
