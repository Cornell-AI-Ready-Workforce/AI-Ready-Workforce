/**
 * A failed workspace poll must not unmount a loaded Candidate Workspace. A
 * transient failure (network, conversation-conflict 409, 429, or 5xx) keeps the cached
 * workspace on screen behind a Reconnecting strip, and the third consecutive
 * one escalates to a recoverable banner with Retry. Non-transient failures and
 * a failed initial load keep today's blocked view.
 */

import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest"
import { act, cleanup, fireEvent, screen } from "@testing-library/react"
import { onlineManager } from "@tanstack/react-query"

import { progressResponse } from "@/__tests__/factories/cowork-workspace"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { isTransientPollError } from "@/components/candidate/cowork/cowork-poll"
import {
  CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE,
  CandidateApiClient,
  CandidateApiError,
} from "@/lib/aiw/candidate-client"
import { buildCoworkSnapshotFromSession } from "@/lib/aiw/cowork-session"
import type { CandidateSession, CandidateWorkspaceMessage } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(cleanup)

const ASSISTANT_LINE = "Grounded in bowers_routing_guide.md — the kickoff owner is the routing lead."
const POLL_INTERVAL_MS = 4000
// Mirrors CANDIDATE_READ_TIMEOUT_MS in candidate-client.ts.
const READ_DEADLINE_MS = 15_000
// Mirrors chat-composer.tsx STARTING_HINT_DELAY_MS.
const STARTING_HINT_DELAY_MS = 120_000
const STARTING_PROMPT = "Briefly describe each attached source in 1-2 sentences"

function liveSession(): CandidateSession {
  return {
    id: "session-live",
    organization_id: "org-1",
    task_family_id: "tf-1",
    candidate_id: "cand-1",
    status: "in_progress",
    policy: {
      raw_content_opt_in: false,
      retention_ttl_days: 90,
      time_limit_minutes: null,
      cowork_brief: {
        project: "Bowers Research Office",
        title: "PRO Intake & Kickoff Email",
        objective: "Prepare a first internal kickoff note.",
        deliverables: [{ key: "kickoff_email", label: "Kickoff email", done: false }],
      },
    } as CandidateSession["policy"],
    final_response: null,
    created_at: "2026-07-07T00:00:00Z",
    updated_at: "2026-07-07T00:00:00Z",
    task_prompt: "Complete the first internal kickoff email.",
    workspace_modes: ["cowork"],
  }
}

function assistantMessage(): CandidateWorkspaceMessage {
  return {
    message_id: "msg-assistant-1",
    tenant_id: "tenant-a",
    session_id: "session-live",
    role: "assistant",
    body: ASSISTANT_LINE,
    metadata: {},
    seq: 1,
    created_by_actor: "ai_assistant",
    created_at: "2026-07-07T00:00:02Z",
  }
}

// The poll's outcome is flipped by the test between ticks; the conversation read
// is the failing seam (the other two reads stay healthy, as they would behind a
// gateway that fails one request). `activeTurn` lets a test hold a turn open
// across the failures and clear it afterwards.
type PollState = {
  failure: unknown | null
  activeTurn?: Record<string, unknown> | null
  extraItems?: Array<Record<string, unknown>>
}

function pollingApi(state: PollState): CoworkWorkspaceApi {
  return {
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation: vi.fn().mockImplementation(async () => {
      if (state.failure) throw state.failure
      return {
        active_turn: state.activeTurn ?? null,
        items: [
          {
            kind: "message",
            stream_position: 1,
            occurred_at: "2026-07-07T00:00:02Z",
            message: assistantMessage(),
          },
          ...(state.extraItems ?? []),
        ],
      }
    }),
    getWorkspaceProgress: vi.fn().mockResolvedValue(
      progressResponse({ time_remaining_minutes: 28 }, [{ key: "kickoff_email", label: "Kickoff email" }]),
    ),
    postWorkspaceMessage: vi.fn(),
  }
}

// The real candidate client over a stubbed fetch that serves the healthy poll
// payloads. While `conversationHangs` is set, the conversation read never
// answers: like a real fetch, it settles only when its signal aborts.
function clientOverFetch(hang: { conversationHangs: boolean }): CoworkWorkspaceApi {
  const healthy = pollingApi({ failure: null })
  const payloads: Record<string, () => Promise<unknown>> = {
    "workspace/artifacts": () => healthy.listWorkspaceArtifacts(),
    "workspace/conversation": () => healthy.getWorkspaceConversation(),
    "workspace/progress": () => healthy.getWorkspaceProgress(),
  }
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      const path = url.replace("/api/candidate/session-live/", "")
      if (path === "workspace/conversation" && hang.conversationHangs) {
        return new Promise<never>((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(init.signal?.reason), { once: true })
        })
      }
      return new Response(JSON.stringify(await payloads[path]()), {
        headers: { "Content-Type": "application/json" },
      })
    }),
  )
  const client = new CandidateApiClient("session-live")
  return {
    listWorkspaceArtifacts: (signal) => client.listWorkspaceArtifacts(signal),
    getWorkspaceConversation: (signal) => client.getWorkspaceConversation(signal),
    getWorkspaceProgress: (signal) => client.getWorkspaceProgress(signal),
    postWorkspaceMessage: vi.fn(),
  }
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

function renderWorkspace(state: PollState, overrides: Partial<CoworkWorkspaceApi> = {}) {
  const api = { ...pollingApi(state), ...overrides }
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={buildCoworkSnapshotFromSession(liveSession())}
      sessionId="session-live"
      api={api}
    />,
  )
  return api
}

function conversationReads(api: CoworkWorkspaceApi): number {
  return (api.getWorkspaceConversation as unknown as Mock).mock.calls.length
}

function composerTextarea(): HTMLTextAreaElement {
  return screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
}

// Enter sends when the workspace is idle and queues while a turn runs, which is
// the seam this file needs on both sides of an outage.
function send(body: string) {
  const input = composerTextarea()
  fireEvent.change(input, { target: { value: body } })
  fireEvent.keyDown(input, { key: "Enter" })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => {
    resolve = res
  })
  return { promise, resolve }
}

type TurnResponse = Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>

function candidateMessage(body: string, messageId: string): CandidateWorkspaceMessage {
  return {
    message_id: messageId,
    tenant_id: "tenant-a",
    session_id: "session-live",
    role: "candidate",
    body,
    metadata: {},
    seq: 2,
    created_by_actor: "candidate",
    created_at: "2026-07-07T00:00:03Z",
  }
}

describe("workspace poll error classification", () => {
  it("treats a browser network error as transient", () => {
    expect(isTransientPollError(new TypeError("Failed to fetch"))).toBe(true)
  })

  it.each([429, 503])("treats %i as transient", (status) => {
    expect(isTransientPollError(new CandidateApiError("upstream", status, "bad_gateway"))).toBe(true)
  })

  it.each([404])("treats %i as non-transient", (status) => {
    expect(isTransientPollError(new CandidateApiError("denied", status, "denied"))).toBe(false)
  })

  it("treats the attempt-deadline 409 as final", () => {
    expect(
      isTransientPollError(
        new CandidateApiError("Conflict", 409, CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE),
      ),
    ).toBe(false)
  })

  it("treats a non-API error as non-transient", () => {
    expect(isTransientPollError(new Error("malformed workspace payload"))).toBe(false)
  })
})

describe("Cowork Workspace — reconnecting on a failed poll", () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    onlineManager.setOnline(true)
  })

  it("keeps the loaded workspace, thread, and typed draft behind a Reconnecting strip", async () => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()

    fireEvent.change(composerTextarea(), { target: { value: "Draft the kickoff email" } })
    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS)

    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
    expect(composerTextarea()).toHaveValue("Draft the kickoff email")
    expect(composerTextarea()).not.toBeDisabled()
  })

  // #412: the proxy forwards a conversation read refused mid-write as a 409, and
  // a crash in front of the proxy reaches the browser as a bare 500.
  it.each([
    ["conversation-malformed 409", new CandidateApiError("The workspace request could not be completed.", 409, "candidate_workspace_conversation_malformed")],
    ["500", new CandidateApiError("Request failed (500)", 500, "unknown_error")],
  ])("keeps the last good workspace when one poll fails with %s", async (_status, failure) => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)

    state.failure = failure
    await advance(POLL_INTERVAL_MS)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()

    state.failure = null
    await advance(POLL_INTERVAL_MS)
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  it("restarts the failure count after a successful poll", async () => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)
    const refused = new CandidateApiError("The workspace request could not be completed.", 409, "candidate_workspace_conversation_malformed")

    state.failure = refused
    await advance(POLL_INTERVAL_MS * 2)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")

    state.failure = null
    await advance(POLL_INTERVAL_MS)
    expect(screen.queryByText("Reconnecting")).toBeNull()

    // Two more failures after the success are failures 1 and 2 again, not 3 and 4.
    state.failure = refused
    await advance(POLL_INTERVAL_MS * 2)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByText("Workspace connection lost")).toBeNull()

    await advance(POLL_INTERVAL_MS)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  // Each interval tick joins a still-running fetch instead of starting one, so
  // a read that never answers would stop the poll with no failure counted.
  it("shows Reconnecting when a poll read hangs past the read deadline", async () => {
    const hang = { conversationHangs: false }
    renderWorkspace({ failure: null }, clientOverFetch(hang))
    await advance(1)
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()

    hang.conversationHangs = true
    await advance(POLL_INTERVAL_MS + READ_DEADLINE_MS)

    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  it("clears the strip on the next successful poll", async () => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)

    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")

    state.failure = null
    await advance(POLL_INTERVAL_MS)
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  // A browser that reports offline pauses every query instead of failing it, so
  // no failure count ever rises; the strip has to read the online state itself.
  it("shows the strip while the browser reports offline", async () => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)
    expect(screen.queryByText("Reconnecting")).toBeNull()

    act(() => {
      onlineManager.setOnline(false)
    })
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()

    await act(async () => {
      onlineManager.setOnline(true)
    })
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  it("escalates on the third consecutive failure, one cadence and one request at a time", async () => {
    const state: PollState = { failure: null }
    const api = renderWorkspace(state)
    await advance(1)
    expect(conversationReads(api)).toBe(1)

    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")

    // Failure 1 — the interval tick. Strip, and a retry is scheduled.
    await advance(POLL_INTERVAL_MS)
    expect(conversationReads(api)).toBe(2)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByText("Workspace connection lost")).toBeNull()

    // Failure 2 — the first retry, at the poll cadence. Still the strip; the
    // concurrent interval tick dedupes into the running retryer, not a 4th read.
    await advance(POLL_INTERVAL_MS)
    expect(conversationReads(api)).toBe(3)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.queryByText("Workspace connection lost")).toBeNull()

    // Failure 3 — the retryer is exhausted and the banner takes over.
    await advance(POLL_INTERVAL_MS)
    expect(conversationReads(api)).toBe(4)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument()
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
    expect(composerTextarea()).toBeDisabled()

    // A further failed interval attempt re-raises the failure count, but the
    // alert must never regress to the quieter status strip.
    await advance(POLL_INTERVAL_MS)
    expect(conversationReads(api)).toBe(5)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.queryByRole("status")).toBeNull()

    // Only a success clears it.
    state.failure = null
    await advance(POLL_INTERVAL_MS)
    expect(screen.queryByText("Workspace connection lost")).toBeNull()
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(composerTextarea()).not.toBeDisabled()
  })

  it("sends nothing when the starting-prompt hint's Try is pressed under the banner", async () => {
    const state: PollState = { failure: null }
    const post = vi.fn()
    renderWorkspace(state, { postWorkspaceMessage: post })
    await advance(1)

    // The hint appears two minutes into an untouched workspace.
    await advance(STARTING_HINT_DELAY_MS)
    expect(screen.getByText("Need something to start with?")).toBeInTheDocument()

    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS * 3)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")

    const tryIt = screen.getByRole("button", { name: "Try it" })
    expect(tryIt).toBeDisabled()
    fireEvent.click(tryIt)
    await advance(1)

    // Nothing was sent: no request, and no candidate turn in the thread. The
    // hint stays put (it still previews the prompt) rather than being consumed.
    expect(post).not.toHaveBeenCalled()
    expect(screen.queryByText("You")).toBeNull()
    expect(screen.getByText(STARTING_PROMPT)).toBeInTheDocument()
  })

  it("does not restart the retry sequence when Retry is clicked twice", async () => {
    const state: PollState = { failure: null }
    const api = renderWorkspace(state)
    await advance(1)

    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS * 3)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")
    const readsBeforeRetry = conversationReads(api)

    const retry = screen.getByRole("button", { name: "Retry" })
    await act(async () => {
      fireEvent.click(retry)
      fireEvent.click(retry)
    })

    expect(conversationReads(api)).toBe(readsBeforeRetry + 1)
  })

  it("clears the banner and re-enables the composer when Retry succeeds", async () => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)

    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS * 3)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")

    state.failure = null
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Retry" }))
      await vi.advanceTimersByTimeAsync(1)
    })

    expect(screen.queryByText("Workspace connection lost")).toBeNull()
    expect(composerTextarea()).not.toBeDisabled()
    expect(screen.getByText(ASSISTANT_LINE)).toBeInTheDocument()
  })

  it.each([
    ["expired session", new CandidateApiError("Candidate session expired.", 401, "unauthorized")],
    ["permanent conflict", new CandidateApiError("The workspace request could not be completed.", 409, "conflict")],
    ["attempt deadline", new CandidateApiError("The workspace request could not be completed.", 409, CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE)],
  ])("blocks the surface immediately when a poll fails with %s", async (_reason, failure) => {
    const state: PollState = { failure: null }
    renderWorkspace(state)
    await advance(1)

    state.failure = failure
    await advance(POLL_INTERVAL_MS)

    expect(screen.getByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(screen.getByRole("alert")).toHaveTextContent(failure.message)
    expect(screen.queryByText("Reconnecting")).toBeNull()
  })

  it("carries a running turn, its Stop control, and a queued draft through the outage", async () => {
    const state: PollState = { failure: null }
    const posted: string[] = []
    const post = vi.fn().mockImplementation(async (body: string) => {
      posted.push(body)
      return candidateMessage(body, `msg-${posted.length}`)
    })
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi.fn().mockReturnValue(turn.promise)
    const cancelAssistantTurn = vi.fn().mockResolvedValue({ turn_id: "turn-1", status: "cancelled" })
    renderWorkspace(state, { postWorkspaceMessage: post, assistantTurn, cancelAssistantTurn })
    await advance(1)

    // Ask once: an optimistic candidate message plus a turn the server is running.
    send("Draft the kickoff email")
    await advance(1)
    expect(assistantTurn).toHaveBeenCalledWith("msg-1")

    state.activeTurn = { request_message_id: "msg-1", assistant_turn_id: "turn-1", started_at: "2026-07-07T00:00:03Z", progress: { steps: [] } }
    await advance(POLL_INTERVAL_MS)
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Stop" })).not.toBeDisabled()

    // Queue the next ask behind the running turn.
    send("Then send it to Rene")
    expect(screen.getByText("Queued")).toBeInTheDocument()

    // Strip: the turn, the draft, and Stop all survive.
    state.failure = new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway")
    await advance(POLL_INTERVAL_MS)
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting")
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(composerTextarea()).toHaveValue("Then send it to Rene")
    expect(screen.getByRole("button", { name: "Stop" })).not.toBeDisabled()

    // Banner: same state, but Stop goes inert with the rest of the composer.
    await advance(POLL_INTERVAL_MS * 2)
    expect(screen.getByRole("alert")).toHaveTextContent("Workspace connection lost")
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(composerTextarea()).toHaveValue("Then send it to Rene")
    expect(screen.getByRole("button", { name: "Stop" })).toBeDisabled()
    expect(post).toHaveBeenCalledTimes(1)

    // A successful poll that still projects the same turn restores Stop only.
    state.failure = null
    await advance(POLL_INTERVAL_MS)
    expect(screen.queryByText("Workspace connection lost")).toBeNull()
    expect(screen.getByRole("button", { name: "Stop" })).not.toBeDisabled()
    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(post).toHaveBeenCalledTimes(1)

    // The turn ends. The queued ask leaves exactly once, with no duplicate.
    state.activeTurn = null
    state.extraItems = [
      {
        kind: "message",
        stream_position: 3,
        occurred_at: "2026-07-07T00:00:09Z",
        message: {
          ...assistantMessage(),
          message_id: "msg-assistant-reply",
          seq: 3,
          metadata: { request_message_id: "msg-1" },
        },
      },
    ]
    await act(async () => {
      turn.resolve({ kind: "assistant_message", outcome: "completed" } as TurnResponse)
    })
    await advance(POLL_INTERVAL_MS)

    expect(post).toHaveBeenCalledTimes(2)
    expect(post).toHaveBeenLastCalledWith("Then send it to Rene")
    expect(posted.filter((body) => body === "Then send it to Rene")).toHaveLength(1)
    expect(screen.queryByText("Queued")).toBeNull()
  })

  it("blocks the surface when the initial load fails, transient or not", async () => {
    const state: PollState = {
      failure: new CandidateApiError("Workspace backend is unavailable.", 502, "bad_gateway"),
    }
    renderWorkspace(state)
    await advance(1)

    expect(screen.getByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(screen.queryByText("Reconnecting")).toBeNull()
    expect(screen.queryByText("Workspace connection lost")).toBeNull()
  })
})


it("aborts pending workspace reads when the candidate leaves", () => {
  const pendingRead = vi.fn(() => new Promise<never>(() => {}))
  const api = { ...pollingApi({ failure: null }), getWorkspaceConversation: pendingRead }
  const { unmount } = render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={buildCoworkSnapshotFromSession(liveSession())}
      sessionId="session-live"
      api={api}
    />,
  )
  const signal = (pendingRead.mock.calls[0] as unknown as [AbortSignal])[0]
  expect(signal.aborted).toBe(false)
  unmount()
  expect(signal.aborted).toBe(true)
})
