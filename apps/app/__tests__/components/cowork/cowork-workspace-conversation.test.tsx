import { readFileSync } from "node:fs"

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkSnapshot, served, servedApi } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import { appPath } from "@/__tests__/test-paths"
import { discardDraft } from "@/__tests__/discard-draft"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceChangeSet,
  CandidateWorkspaceConversationResponse,
  CandidateWorkspaceMessage,
} from "@/lib/aiw/types"

const panelControl = vi.hoisted(() => ({
  collapse: vi.fn(),
  expand: vi.fn(),
  getSize: vi.fn(() => ({ asPercentage: 35, inPixels: 350 })),
  isCollapsed: vi.fn(() => false),
  resize: vi.fn(),
}))

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))
vi.mock("react-resizable-panels", () => ({
  usePanelRef: () => ({ current: panelControl }),
}))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  for (const control of Object.values(panelControl)) control.mockClear()
})

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise
    reject = rejectPromise
  })
  return { promise, resolve, reject }
}

const persistedMessage = (
  body: string,
  metadata: Record<string, unknown> = { interaction_type: "ask" },
): CandidateWorkspaceMessage => ({
  message_id: "msg-request",
  tenant_id: "tenant-a",
  session_id: "session-1",
  role: "candidate",
  body,
  metadata,
  seq: 1,
  created_by_actor: "candidate",
  created_at: "2026-07-29T17:00:00Z",
})

const assistantQuestionMessage = (): CandidateWorkspaceMessage => ({
  ...persistedMessage("Which direction should I use for the kickoff note?"),
  message_id: "msg-question",
  role: "assistant",
  created_by_actor: "ai_assistant",
  metadata: {
    interaction_type: "question",
    assistant_turn_id: "turn-question",
    request_message_id: "msg-request",
    assistant_tool_invocation_id: "invocation-question",
    provider_tool_call_id: "provider-question",
    question: {
      prompt: "Which direction should I use for the kickoff note?",
      options: [
        {
          id: "concise",
          label: "Keep it concise",
          description: "Use a short operational summary.",
        },
        {
          id: "detailed",
          label: "Add more detail",
          description: "Include the supporting evidence and owners.",
        },
      ],
      allow_free_text: true,
    },
  },
  seq: 2,
})

const changeSet = (status = "pending"): CandidateWorkspaceChangeSet => ({
  changeset_id: "cs-1",
  tenant_id: "tenant-a",
  session_id: "session-1",
  status,
  summary: "Update the kickoff note",
  rationale: "Adds the confirmed sponsor deadline.",
  operations: [
    {
      operation_type: "update_artifact",
      target_artifact_id: "artifact-output",
      target_artifact_type: "markdown",
      base_revision_id: "revision-1",
      operation_payload: {},
      before_preview: "Sponsor: NSF\nDeadline: TBD",
      after_preview: "Sponsor: NSF\nDeadline: August 12",
      summary: "Add the sponsor deadline",
    },
  ],
  created_by_actor: "ai_assistant",
  supersedes_changeset_id: null,
  apply_error_code: null,
  created_at: "2026-07-29T17:00:01Z",
  decided_at: null,
  applied_at: null,
})

const conversation = (
  displayState: "awaiting_approval" | "discussion_open" | "applying" | "applied" | "not_applied" | "replaced" | "apply_failed" | "stale" = "awaiting_approval",
): CandidateWorkspaceConversationResponse => ({
  active_turn: null,
  items: [
    {
      kind: "message",
      stream_position: 1,
      occurred_at: "2026-07-29T17:00:00Z",
      message: persistedMessage("Please add the sponsor deadline.", {}),
    },
    {
      kind: "change_set",
      stream_position: 2,
      occurred_at: "2026-07-29T17:00:01Z",
      request_message_id: "msg-request",
      display_state: displayState,
      chat_opened_at: displayState === "discussion_open" ? "2026-07-29T17:01:00Z" : null,
      changeset: changeSet(displayState === "awaiting_approval" ? "pending" : displayState),
      changed_artifacts: displayState === "applied"
        ? [{ artifact_id: "artifact-output", path: "outputs/kickoff.txt", created: false }]
        : [],
    },
  ],
})

const artifact = (
  artifactId: string,
  title: string,
  status: string,
  path: string,
  fromChangeSet: string | null = null,
): CandidateWorkspaceArtifact => served({
  artifact_id: artifactId,
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_type: title.split(".").at(-1) ?? "file",
  title,
  status,
  latest_revision_id: `${artifactId}-revision`,
  latest_revision: {
    revision_id: `${artifactId}-revision`,
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_id: artifactId,
    parent_revision_id: null,
    revision_number: 3,
    content: `Contents of ${title}`,
    content_hash: "hash",
    metadata: { path, content_mode: "full" },
    created_by_actor: fromChangeSet ? "ai_assistant" : "candidate",
    created_from_changeset_id: fromChangeSet,
    created_at: "2026-07-29T17:02:00Z",
  },
  created_by_actor: "candidate",
  created_at: "2026-07-29T16:00:00Z",
  updated_at: "2026-07-29T17:02:00Z",
})

function workspaceApi(overrides: Partial<CoworkWorkspaceApi> = {}): CoworkWorkspaceApi {
  return servedApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceConversation: vi.fn().mockResolvedValue({ active_turn: null, items: [] }),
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
    postWorkspaceMessage: vi.fn().mockResolvedValue(persistedMessage("sent")),
    assistantTurn: vi.fn().mockResolvedValue({
      kind: "assistant_message",
      message: {
        ...persistedMessage("Grounded answer."),
        message_id: "msg-assistant-default",
        role: "assistant",
        created_by_actor: "ai_assistant",
      },
    }),
    cancelAssistantTurn: vi.fn().mockResolvedValue({ turn_id: "turn-default", status: "cancelled" }),
    ...overrides,
  })
}

describe("Cowork Workspace — conversational AI changes", () => {
  it("renders choices only when the agent asks a persisted inline question", async () => {
    const question = assistantQuestionMessage()
    const postWorkspaceMessage = vi.fn().mockResolvedValue({
      ...persistedMessage("Keep it concise"),
      message_id: "msg-answer",
      metadata: {
        interaction_type: "question_answer",
        question_message_id: question.message_id,
        selected_option_id: "concise",
        free_text: null,
      },
      seq: 3,
    })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 2,
            occurred_at: question.created_at,
            message: question,
          },
        ],
      }),
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const concise = await screen.findByRole("button", { name: /Keep it concise/ })
    const main = concise.closest("main")
    const rail = screen.getByRole("complementary", { name: "Files & activity" })
    expect(main).not.toBeNull()
    expect(within(rail).queryByRole("button", { name: /Keep it concise/ })).toBeNull()
    expect(screen.getByText("Use a short operational summary.")).toBeInTheDocument()

    fireEvent.click(concise)

    await waitFor(() => {
      expect(postWorkspaceMessage).toHaveBeenCalledWith("Keep it concise", {
        interaction_type: "question_answer",
        question_message_id: "msg-question",
        selected_option_id: "concise",
        free_text: null,
      })
    })
  })

  it("does not render generic question actions on ordinary assistant messages", async () => {
    const ordinary: CandidateWorkspaceMessage = {
      ...persistedMessage("Review the source note before choosing an owner."),
      message_id: "msg-assistant-ordinary",
      role: "assistant",
      created_by_actor: "ai_assistant",
      metadata: {},
    }
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 1,
            occurred_at: ordinary.created_at,
            message: ordinary,
          },
        ],
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    expect(await screen.findByText("Review the source note before choosing an owner.")).toBeInTheDocument()
    expect(screen.queryByRole("group", { name: "Answer options" })).toBeNull()
  })

  it("retries an inline assistant failure without duplicating the candidate message", async () => {
    const retryTurn = deferred<Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>>()
    const assistantTurn = vi.fn().mockReturnValue(retryTurn.promise)
    const postWorkspaceMessage = vi.fn()
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 1,
            occurred_at: "2026-07-29T17:00:00Z",
            message: persistedMessage("What evidence should I check?"),
          },
          {
            kind: "assistant_failure",
            stream_position: 2,
            occurred_at: "2026-07-29T17:00:01Z",
            request_message_id: "msg-request",
            assistant_turn_id: "turn-failed",
            error_code: "assistant_turn_provider_unavailable",
            can_retry: true,
          },
        ],
      }),
      assistantTurn,
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")
    expect(thread).not.toBeNull()
    Object.defineProperty(thread, "scrollHeight", { configurable: true, value: 720 })

    const retry = await screen.findByRole("button", { name: "Retry" })
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
    expect(screen.getByText("The AI Assistant couldn’t respond.")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Chat" })).toBeNull()

    fireEvent.click(retry)

    await waitFor(() => {
      expect(assistantTurn).toHaveBeenCalledWith("msg-request", "turn-failed")
    })
    expect(assistantTurn.mock.contexts[0]).toBe(api)
    expect(postWorkspaceMessage).not.toHaveBeenCalled()
    // Owner finding (Slice 2): once the retry has started, the error card is
    // removed — the live activity row is the working indicator, not a disabled
    // Retry button left in place.
    expect(screen.queryByText("The AI Assistant couldn’t respond.")).toBeNull()
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()
    expect(screen.getByText("Thinking")).toBeInTheDocument()

    await act(async () => retryTurn.resolve({
      kind: "assistant_message",
      message: {
        ...persistedMessage("Retry succeeded."),
        message_id: "msg-assistant-retry",
        role: "assistant",
        created_by_actor: "ai_assistant",
      },
      outcome: "completed",
    }))
    await waitFor(() => expect(thread?.scrollTop).toBe(720))
  })

  it("moves the single Retry action to a newly failed retry attempt", async () => {
    const messageItem = {
      kind: "message" as const,
      stream_position: 1,
      occurred_at: "2026-07-29T17:00:00Z",
      message: persistedMessage("What evidence should I check?"),
    }
    let conversation: CandidateWorkspaceConversationResponse = {
      active_turn: null,
      items: [
        messageItem,
        {
          kind: "assistant_failure",
          stream_position: 2,
          occurred_at: "2026-07-29T17:00:01Z",
          request_message_id: "msg-request",
          assistant_turn_id: "turn-failed",
          error_code: "assistant_turn_provider_unavailable",
          can_retry: true,
        },
      ],
    }
    const postWorkspaceMessage = vi.fn()
    const assistantTurn = vi.fn().mockImplementation(async () => {
      conversation = {
        active_turn: null,
        items: [
          messageItem,
          {
            kind: "assistant_failure",
            stream_position: 2,
            occurred_at: "2026-07-29T17:00:01Z",
            request_message_id: "msg-request",
            assistant_turn_id: "turn-failed",
            error_code: "assistant_turn_provider_unavailable",
            can_retry: false,
          },
          {
            kind: "assistant_failure",
            stream_position: 4,
            occurred_at: "2026-07-29T17:00:03Z",
            request_message_id: "msg-request",
            assistant_turn_id: "turn-retry-failed",
            error_code: "assistant_turn_provider_unavailable",
            can_retry: true,
          },
        ],
      }
      throw new CandidateApiError(
        "assistant_turn_provider_unavailable",
        503,
        "assistant_turn_provider_unavailable",
      )
    })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => conversation),
      assistantTurn,
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }))

    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
      expect(screen.getAllByText("The AI Assistant couldn’t respond.")).toHaveLength(2)
    })
    expect(assistantTurn).toHaveBeenCalledWith("msg-request", "turn-failed")
    expect(postWorkspaceMessage).not.toHaveBeenCalled()
    expect(screen.queryByText("The change could not be applied.")).toBeNull()
  })

  it("keeps one retry action and releases the composer when failure refetch is offline", async () => {
    const assistantTurn = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("connection lost"))
      .mockResolvedValueOnce({
        kind: "assistant_message",
        message: {
          ...persistedMessage("Recovered response."),
          message_id: "msg-assistant-recovered",
          role: "assistant",
          created_by_actor: "ai_assistant",
        },
      })
    const postWorkspaceMessage = vi.fn().mockResolvedValue({
      ...persistedMessage("What evidence should I check?"),
      message_id: "msg-request",
    })
    const getWorkspaceConversation = vi
      .fn()
      .mockResolvedValueOnce({ active_turn: null, items: [] })
      .mockRejectedValueOnce(new TypeError("still offline"))
      .mockResolvedValue({ active_turn: null, items: [] })
    const api = workspaceApi({
      getWorkspaceConversation,
      postWorkspaceMessage,
      assistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const composer = await screen.findByLabelText("Ask the AI Assistant")
    fireEvent.change(composer, { target: { value: "What evidence should I check?" } })
    fireEvent.keyDown(composer, { key: "Enter", code: "Enter" })

    const retry = await screen.findByRole("button", { name: "Retry" })
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
    await waitFor(() => expect(composer).not.toBeDisabled())
    expect(postWorkspaceMessage).toHaveBeenCalledTimes(1)

    fireEvent.click(retry)

    await waitFor(() => {
      expect(assistantTurn).toHaveBeenNthCalledWith(2, "msg-request")
    })
    expect(postWorkspaceMessage).toHaveBeenCalledTimes(1)
  })

  it("routes composer text as the free-text answer to an unresolved agent question", async () => {
    const question = assistantQuestionMessage()
    const postWorkspaceMessage = vi.fn().mockResolvedValue({
      ...persistedMessage("The executive reviewer is unavailable Friday."),
      message_id: "msg-free-answer",
      metadata: {
        interaction_type: "question_answer",
        question_message_id: question.message_id,
        selected_option_id: null,
        free_text: "The executive reviewer is unavailable Friday.",
      },
      seq: 3,
    })
    const assistantTurn = vi.fn().mockResolvedValue({
      kind: "assistant_message",
      message: persistedMessage("I will account for that constraint."),
    })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 2,
            occurred_at: question.created_at,
            message: question,
          },
        ],
      }),
      postWorkspaceMessage,
      assistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const composer = (await screen.findByLabelText("Ask the AI Assistant")) as HTMLTextAreaElement
    await waitFor(() => expect(composer).toHaveAttribute("placeholder", question.body))
    fireEvent.change(composer, {
      target: { value: "The executive reviewer is unavailable Friday." },
    })
    fireEvent.keyDown(composer, { key: "Enter" })

    await waitFor(() => {
      expect(postWorkspaceMessage).toHaveBeenCalledWith(
        "The executive reviewer is unavailable Friday.",
        {
          interaction_type: "question_answer",
          question_message_id: "msg-question",
          selected_option_id: null,
          free_text: "The executive reviewer is unavailable Friday.",
        },
      )
    })
  })

  it("restores the selected question answer as an immutable receipt after refetch", async () => {
    const question = assistantQuestionMessage()
    const answer: CandidateWorkspaceMessage = {
      ...persistedMessage("Keep it concise"),
      message_id: "msg-answer",
      metadata: {
        interaction_type: "question_answer",
        question_message_id: question.message_id,
        selected_option_id: "concise",
        free_text: null,
      },
      seq: 3,
    }
    const postWorkspaceMessage = vi.fn()
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 2,
            occurred_at: question.created_at,
            message: question,
          },
          {
            kind: "message",
            stream_position: 3,
            occurred_at: answer.created_at,
            message: answer,
          },
        ],
      }),
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const concise = await screen.findByRole("button", { name: /Keep it concise/ })
    const detailed = screen.getByRole("button", { name: /Add more detail/ })
    expect(concise).toBeDisabled()
    expect(concise).toHaveAttribute("aria-pressed", "true")
    expect(detailed).toBeDisabled()
    expect(detailed).toHaveAttribute("aria-pressed", "false")
    fireEvent.click(detailed)
    expect(postWorkspaceMessage).not.toHaveBeenCalled()
  })

  it("restores a free-text question answer and closes the prior actions", async () => {
    const question = assistantQuestionMessage()
    const answer: CandidateWorkspaceMessage = {
      ...persistedMessage("The executive reviewer is unavailable Friday."),
      message_id: "msg-free-answer",
      metadata: {
        interaction_type: "question_answer",
        question_message_id: question.message_id,
        selected_option_id: null,
        free_text: "The executive reviewer is unavailable Friday.",
      },
      seq: 3,
    }
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 2,
            occurred_at: question.created_at,
            message: question,
          },
          {
            kind: "message",
            stream_position: 3,
            occurred_at: answer.created_at,
            message: answer,
          },
        ],
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const concise = await screen.findByRole("button", { name: /Keep it concise/ })
    const detailed = screen.getByRole("button", { name: /Add more detail/ })
    expect(concise).toBeDisabled()
    expect(detailed).toBeDisabled()
    expect(concise).toHaveAttribute("aria-pressed", "false")
    expect(detailed).toHaveAttribute("aria-pressed", "false")
    await waitFor(() => {
      expect(screen.getByLabelText("Ask the AI Assistant")).toHaveAttribute(
        "placeholder",
        "Ask AI Assistant",
      )
    })
  })

  it("uses one neutral chat composer without candidate-selected action modes", async () => {
    const candidateMessage = persistedMessage("Please help me improve the kickoff email.")
    const candidateMessageWrite = deferred<CandidateWorkspaceMessage>()
    const assistantMessage: CandidateWorkspaceMessage = {
      ...persistedMessage("Which part of the kickoff email should we improve first?"),
      message_id: "msg-assistant",
      role: "assistant",
      seq: 2,
      created_by_actor: "ai_assistant",
    }
    let durableConversation: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const getWorkspaceConversation = vi.fn().mockImplementation(async () => durableConversation)
    const postWorkspaceMessage = vi.fn().mockReturnValue(candidateMessageWrite.promise)
    const assistantTurn = vi.fn().mockImplementation(async () => {
      durableConversation = {
        active_turn: null,
        items: [
          {
            kind: "message",
            stream_position: 1,
            occurred_at: candidateMessage.created_at,
            message: candidateMessage,
          },
          {
            kind: "message",
            stream_position: 2,
            occurred_at: assistantMessage.created_at,
            message: assistantMessage,
          },
        ],
      }
      return { kind: "assistant_message" as const, message: assistantMessage }
    })
    const api = workspaceApi({
      getWorkspaceConversation,
      postWorkspaceMessage,
      assistantTurn,
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
      />,
    )

    expect(screen.queryByRole("group", { name: "Composer mode" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Request change" })).toBeNull()
    expect(screen.queryByText("Discuss without editing")).toBeNull()

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, {
      target: { value: "Please help me improve the kickoff email." },
    })
    fireEvent.keyDown(input, { key: "Enter" })

    await waitFor(() => {
      expect(postWorkspaceMessage).toHaveBeenCalledWith("Please help me improve the kickoff email.")
    })
    expect(assistantTurn).not.toHaveBeenCalled()

    await act(async () => candidateMessageWrite.resolve(candidateMessage))

    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))
    expect(
      await screen.findByText("Which part of the kickoff email should we improve first?"),
    ).toBeInTheDocument()
    expect(getWorkspaceConversation).toHaveBeenCalledTimes(2)
  })

  it("shows the AI change card with no Apply step after the turn and durable refetch", async () => {
    const turn = deferred<{ kind: "change_set"; changeset: CandidateWorkspaceChangeSet }>()
    let durableConversation: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const getWorkspaceConversation = vi.fn().mockImplementation(async () => durableConversation)
    const assistantTurn = vi.fn().mockReturnValue(turn.promise)
    const api = workspaceApi({ getWorkspaceConversation, assistantTurn })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Add the sponsor deadline." } })
    fireEvent.keyDown(input, { key: "Enter" })

    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(input).not.toBeDisabled()
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument()

    durableConversation = conversation("applied")
    await act(async () => turn.resolve({ kind: "change_set", changeset: changeSet("applied") }))

    const card = await screen.findByRole("article", { name: "Changes" })
    expect(within(card).queryByText("Update the kickoff note")).toBeNull()
    expect(within(card).getByText("Document · Updated")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(getWorkspaceConversation).toHaveBeenCalledTimes(2)
  })

  // One composer turn whose Change Set the server writes to kickoff.txt in the turn.
  const aiChangeToKickoff = (overrides: Partial<CoworkWorkspaceApi> = {}) => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const updatedRevision = {
      ...output.latest_revision!,
      revision_id: "artifact-output-revision-4",
      parent_revision_id: output.latest_revision_id,
      revision_number: 4,
      content: "Deadline: August 12",
      content_hash: "hash-4",
      created_by_actor: "ai_assistant" as const,
      created_from_changeset_id: "cs-1",
      creation_reason: "changeset_apply" as const,
    }
    const updatedOutput: CandidateWorkspaceArtifact = {
      ...output,
      latest_revision_id: updatedRevision.revision_id,
      latest_revision: updatedRevision,
    }
    let applied = false
    const getWorkspaceArtifact = vi.fn().mockImplementation(async () => applied ? updatedOutput : output)
    const api = workspaceApi({
      assistantTurn: vi.fn().mockImplementation(async () => {
        applied = true
        return { kind: "change_set", changeset: changeSet("applied") }
      }),
      getWorkspaceArtifact,
      getWorkspaceConversation: vi.fn().mockImplementation(async () =>
        applied ? conversation("applied") : { active_turn: null, items: [] },
      ),
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [applied ? updatedOutput : output] })),
      saveWorkspaceArtifactRevision: vi.fn(),
      ...overrides,
    })
    return { api, getWorkspaceArtifact, output, updatedRevision }
  }

  const openKickoffFromFiles = async () => {
    const rail = await screen.findByRole("complementary", { name: "Files & activity" })
    fireEvent.click(await within(rail).findByRole("button", { name: "Open kickoff.txt" }))
  }

  const sendAsk = () => {
    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Add the sponsor deadline." } })
    fireEvent.keyDown(input, { key: "Enter" })
  }

  it("loads a settled turn's change into the open clean editor with no click and no remount", async () => {
    const { api, getWorkspaceArtifact } = aiChangeToKickoff()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    await openKickoffFromFiles()
    expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
    const pane = screen.getByTestId("cowork-file-viewer")

    sendAsk()

    expect(await screen.findByText("Saved · revision 4")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Deadline: August 12")
    expect(screen.getByTestId("cowork-file-viewer")).toBe(pane)
    await waitFor(() =>
      expect(getWorkspaceArtifact).toHaveBeenLastCalledWith("artifact-output", { openTrigger: "assistant_update" }),
    )
  })

  it("leaves a dirty editor on its own revision after an AI change, letting the server raise the conflict", async () => {
    const { api, getWorkspaceArtifact, output, updatedRevision } = aiChangeToKickoff({
      saveWorkspaceArtifactRevision: vi.fn().mockImplementation(async () => {
        throw new CandidateApiError("stale_base_revision", 409, "stale_base_revision", updatedRevision)
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    await openKickoffFromFiles()
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My unsaved draft" },
    })
    sendAsk()
    expect(await screen.findByText("Document · Updated")).toBeInTheDocument()

    // The draft keeps the editor and its own base revision — no re-read of the open
    // artifact, no conflict raised by the client.
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("My unsaved draft")
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole("textbox", { name: "Conflicting draft" })).toBeNull()

    // The server owns the truth: the save it rejects is what surfaces both versions.
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    expect(await screen.findByRole("textbox", { name: "Conflicting draft" })).toHaveValue("My unsaved draft")
    expect(screen.getByRole("textbox", { name: "Latest saved content" })).toHaveValue("Deadline: August 12")
    expect(vi.mocked(api.saveWorkspaceArtifactRevision!).mock.calls[0][1]).toMatchObject({
      base_revision_id: output.latest_revision_id,
    })
  })

  it("floats the assistant-updated notice on a dirty editor after an AI change, keeping the draft", async () => {
    const { api, getWorkspaceArtifact } = aiChangeToKickoff()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    await openKickoffFromFiles()
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My unsaved draft" },
    })
    expect(screen.queryByText("The assistant updated this file")).toBeNull()

    sendAsk()
    expect(await screen.findByText("Document · Updated")).toBeInTheDocument()

    // The newer revision is offered through the floating notice; the open editor
    // stays on its own base with the candidate's draft intact (no re-read swap).
    expect(await screen.findByText("The assistant updated this file")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("My unsaved draft")
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)
  })

  // An open deck Output whose Save answers with revision 4.
  const openDeckOutput = async (save: CoworkWorkspaceApi["saveWorkspaceArtifactRevision"]) => {
    const base = artifact("artifact-deck", "workforce_plan.html", "active", "outputs/workforce_plan.html")
    const deck: CandidateWorkspaceArtifact = {
      ...base,
      artifact_type: "html",
      latest_revision: {
        ...base.latest_revision!,
        content: readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8"),
        metadata: { path: "outputs/workforce_plan.html", content_mode: "deck_html_v1" },
      },
    }
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [deck] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(deck),
      saveWorkspaceArtifactRevision: save,
    })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} directEditEnabled />,
    )
    const rail = await screen.findByRole("complementary", { name: "Files & activity" })
    fireEvent.click(await within(rail).findByRole("button", { name: "Open workforce_plan.html" }))
    expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
    // jsdom cannot type into contenteditable: the text node changes and an input event announces it.
    const bullet = screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
    fireEvent.click(bullet)
    ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
    fireEvent.input(bullet)
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    return { api, deck }
  }

  const composerForm = () => screen.getByLabelText("Ask the AI Assistant").closest("form")!

  it("saves a dirty deck before the message goes out, with the send control busy during the save", async () => {
    const save = deferred<Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["saveWorkspaceArtifactRevision"]>>>>()
    const saveWorkspaceArtifactRevision = vi.fn(() => save.promise)
    const { api, deck } = await openDeckOutput(saveWorkspaceArtifactRevision)

    sendAsk()

    expect(saveWorkspaceArtifactRevision).toHaveBeenCalledTimes(1)
    expect(vi.mocked(saveWorkspaceArtifactRevision).mock.calls[0]).toMatchObject([
      "artifact-deck",
      { base_revision_id: "artifact-deck-revision", ops: [{ kind: "set_text", id: "s3-b2" }] },
    ])
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
    // The composer says why the message waits, beside the deck's own Save row.
    expect(within(composerForm()).getByText("Saving revision…")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled()

    await act(async () => {
      save.resolve({
        artifact: {
          ...deck,
          latest_revision_id: "artifact-deck-revision-4",
          latest_revision: { ...deck.latest_revision!, revision_id: "artifact-deck-revision-4", revision_number: 4 },
        },
      } as Awaited<typeof save.promise>)
    })

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.postWorkspaceMessage).mock.calls[0][0]).toBe("Add the sponsor deadline.")
    expect(await screen.findByText("Saved · revision 4")).toBeInTheDocument()
  })

  it("sends nothing when the deck save is refused, and keeps the message in the composer", async () => {
    const saveWorkspaceArtifactRevision = vi.fn()
    const { api } = await openDeckOutput(saveWorkspaceArtifactRevision)
    // Markup the editor never writes, as a browser extension might.
    screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b1"]')!.setAttribute("onclick", "alert(1)")

    sendAsk()

    expect(await screen.findByText("This change adds a script trigger, which the deck doesn’t allow.")).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText("Ask the AI Assistant")).toHaveValue("Add the sponsor deadline."))
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
    expect(screen.queryByText("Add the sponsor deadline.", { selector: "p" })).toBeNull()
  })

  it("holds a message sent during a running deck save until that save lands, and sends it once", async () => {
    const save = deferred<Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["saveWorkspaceArtifactRevision"]>>>>()
    const saveWorkspaceArtifactRevision = vi.fn(() => save.promise)
    const { api, deck } = await openDeckOutput(saveWorkspaceArtifactRevision)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    sendAsk()

    expect(await within(composerForm()).findByText("Saving revision…")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled()
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()

    await act(async () => {
      save.resolve({
        artifact: {
          ...deck,
          latest_revision_id: "artifact-deck-revision-4",
          latest_revision: { ...deck.latest_revision!, revision_id: "artifact-deck-revision-4", revision_number: 4 },
        },
      } as Awaited<typeof save.promise>)
    })

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledTimes(1))
    expect(vi.mocked(api.postWorkspaceMessage).mock.calls[0][0]).toBe("Add the sponsor deadline.")
    expect(saveWorkspaceArtifactRevision).toHaveBeenCalledTimes(1)
    expect(within(composerForm()).queryByText("Saving revision…")).toBeNull()
  })

  it("shows the refusal and gives the message back when the running deck save fails", async () => {
    const save = deferred<Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["saveWorkspaceArtifactRevision"]>>>>()
    const saveWorkspaceArtifactRevision = vi.fn(() => save.promise)
    const { api } = await openDeckOutput(saveWorkspaceArtifactRevision)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    sendAsk()
    expect(await within(composerForm()).findByText("Saving revision…")).toBeInTheDocument()

    await act(async () => {
      save.reject(new CandidateApiError("Refused", 409, "deck_html_invalid", null, { rule: "expected_text" }))
    })

    expect(
      await screen.findByText("The text you edited no longer matches the saved deck. Cancel the change, then edit it again."),
    ).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText("Ask the AI Assistant")).toHaveValue("Add the sponsor deadline."))
    expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled()
    expect(within(composerForm()).queryByText("Saving revision…")).toBeNull()
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
  })

  // A Load latest read can land after the pane that started it is gone. The pane's
  // own state is unmounted, but its parent callbacks still run: unguarded they put
  // the stale artifact into the live pane and clear the new file's dirty flag.
  const staleLoadLatestFixture = () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const notes = artifact("artifact-notes", "notes.txt", "active", "outputs/notes.txt")
    const conflictRevision = {
      ...output.latest_revision!,
      revision_id: "artifact-output-revision-4",
      parent_revision_id: output.latest_revision_id,
      revision_number: 4,
      content: "Server truth for kickoff",
      content_hash: "hash-4",
    }
    const latestRead = deferred<CandidateWorkspaceArtifact>()
    let deferKickoffRead = false
    const getWorkspaceArtifact = vi.fn().mockImplementation(async (artifactId: string) => {
      if (artifactId === "artifact-notes") return notes
      return deferKickoffRead ? latestRead.promise : output
    })
    const api = workspaceApi({
      getWorkspaceArtifact,
      getWorkspaceConversation: vi.fn().mockResolvedValue({ active_turn: null, items: [] }),
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output, notes] }),
      saveWorkspaceArtifactRevision: vi.fn().mockRejectedValue(
        new CandidateApiError("stale_base_revision", 409, "stale_base_revision", conflictRevision),
      ),
    })
    return {
      api,
      staleArtifact: {
        ...output,
        latest_revision_id: conflictRevision.revision_id,
        latest_revision: conflictRevision,
      } satisfies CandidateWorkspaceArtifact,
      armStaleRead: () => { deferKickoffRead = true },
      resolveStaleRead: async (value: CandidateWorkspaceArtifact) => {
        await act(async () => {
          latestRead.resolve(value)
          await new Promise((resolve) => setTimeout(resolve, 0))
        })
      },
    }
  }

  const conflictOnKickoffSave = async () => {
    fireEvent.click(await screen.findByRole("button", { name: "Open kickoff.txt" }))
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My unsaved draft" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    expect(await screen.findByRole("textbox", { name: "Conflicting draft" })).toBeInTheDocument()
  }

  const dirtyNotesDraft = async () => {
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for notes.txt" }), {
      target: { value: "Notes draft" },
    })
  }

  const expectNotesPaneUntouched = async () => {
    expect(screen.getByRole("textbox", { name: "Work for notes.txt" })).toHaveValue("Notes draft")
    expect(screen.queryByRole("textbox", { name: "Work for kickoff.txt" })).toBeNull()
    // The stale completion must not clear the open file's unsaved-draft guard.
    fireEvent.click(screen.getByRole("button", { name: "Open kickoff.txt" }))
    expect(await screen.findByText("Discard unsaved changes?")).toBeInTheDocument()
  }

  it("ignores a Load latest that resolves after another file is opened", async () => {
    const { api, staleArtifact, armStaleRead, resolveStaleRead } = staleLoadLatestFixture()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    await conflictOnKickoffSave()
    armStaleRead()
    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))

    fireEvent.click(screen.getByRole("button", { name: "Open notes.txt" }))
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes and open file" }))
    await dirtyNotesDraft()

    await resolveStaleRead(staleArtifact)

    await expectNotesPaneUntouched()
  })

  it("ignores a Load latest that resolves after the file is closed", async () => {
    const { api, staleArtifact, armStaleRead, resolveStaleRead } = staleLoadLatestFixture()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    await conflictOnKickoffSave()
    armStaleRead()
    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))

    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes and close" }))
    fireEvent.click(await screen.findByRole("button", { name: "Open notes.txt" }))
    await dirtyNotesDraft()

    await resolveStaleRead(staleArtifact)

    await expectNotesPaneUntouched()
  })

  it.each([
    ["apply_failed", "Couldn’t update · no files changed"],
  ] as const)("renders the durable %s receipt", async (state, copy) => {
    const api = workspaceApi({ getWorkspaceConversation: vi.fn().mockResolvedValue(conversation(state)) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
    expect(await screen.findByText(copy)).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeEnabled()
  })

})

describe("Cowork Workspace — files and activity rail", () => {
  it("flattens the implicit source root while keeping real subfolders and unknown statuses", async () => {
    const artifacts = [
      artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt", "cs-1"),
      artifact("artifact-evidence", "chart.png", "generated_evidence", "outputs/chart.png"),
      artifact("artifact-source", "routing.md", "source", "sources/ops/routing.md"),
      artifact("artifact-read-only", "policy.md", "read_only", "sources/policy.md"),
      artifact("artifact-generated", "legacy.txt", "generated", "legacy.txt"),
      artifact("artifact-unknown", "mystery.bin", "archived", "mystery.bin"),
    ]
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: artifacts }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({
        steps: [],
        time_remaining_minutes: null,
        timebox_deadline_at: null,
        deliverables: buildCoworkSnapshot("empty").task.deliverables.map((deliverable, index) => ({
          key: deliverable.key,
          label: deliverable.label,
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: index === 0 ? ["artifact-evidence"] : [],
          linked_elsewhere: [],
        })),
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    expect(screen.getByTestId("resizable-panel-task")).toHaveAttribute("data-default-size", "18%")
    expect(screen.getByTestId("resizable-panel-conversation")).toHaveAttribute("data-default-size", "60%")
    expect(screen.getByTestId("resizable-panel-files")).toHaveAttribute("data-default-size", "22%")
    expect(screen.getByLabelText("Resize task and conversation")).toBeInTheDocument()
    expect(screen.getByLabelText("Resize conversation and files")).toBeInTheDocument()
    const rail = screen.getByRole("complementary", { name: "Files & activity" })
    expect(await within(rail).findByText("kickoff.txt")).toBeInTheDocument()
    expect(within(rail).getByText("Outputs")).toBeInTheDocument()
    expect(within(rail).getByText("Sources")).toBeInTheDocument()
    expect(within(rail).getByText("Unclassified files")).toBeInTheDocument()
    expect(within(rail).queryByText("AI-assisted")).toBeNull()
    expect(within(rail).getAllByText("Revision 3").length).toBeGreaterThan(0)
    const outputs = within(rail).getByText("Outputs").closest("section") as HTMLElement
    const sources = within(rail).getByText("Sources").closest("section") as HTMLElement
    const unclassified = within(rail).getByText("Unclassified files").closest("section") as HTMLElement
    expect(within(outputs).getByRole("button", { name: /open kickoff\.txt/i })).toBeInTheDocument()
    expect(within(outputs).getByRole("button", { name: /open chart\.png/i })).toBeInTheDocument()
    expect(within(outputs).queryByRole("button", { name: /outputs folder/i })).toBeNull()
    expect(within(outputs).queryByRole("checkbox", {
      name: /select chart\.png for ranked ad-set table/i,
    })).toBeNull()
    expect(within(outputs).queryByRole("button", { name: /open legacy\.txt/i })).toBeNull()
    expect(within(sources).getByRole("button", { name: /open policy\.md/i })).toBeInTheDocument()
    expect(within(sources).queryByRole("button", { name: /sources folder/i })).toBeNull()
    expect(within(sources).getAllByText("Source · read only").length).toBeGreaterThan(0)
    expect(within(sources).queryByText(/Revision \d+/)).toBeNull()
    // Any clock time, so the check holds in every local time zone.
    expect(within(sources).queryByText(/\d:\d{2}\s[AP]M/)).toBeNull()
    expect(within(sources).getByRole("button", { name: /open routing\.md/i })).toBeInTheDocument()
    fireEvent.click(within(sources).getByRole("button", { name: /ops folder/i }))
    expect(within(sources).queryByRole("button", { name: /open routing\.md/i })).toBeNull()
    fireEvent.click(within(sources).getByRole("button", { name: /ops folder/i }))
    expect(within(sources).getByRole("button", { name: /open routing\.md/i })).toBeInTheDocument()
    expect(within(unclassified).getByRole("button", { name: /open legacy\.txt/i })).toBeInTheDocument()
    expect(within(unclassified).getByRole("button", { name: /open mystery\.bin/i })).toBeInTheDocument()
  })

  it("opens a changed file from the AI change card in the sidebar viewer", async () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt", "cs-1")
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(output)
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
      getWorkspaceConversation: vi.fn().mockResolvedValue(conversation("applied")),
      getWorkspaceArtifact,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const card = await screen.findByRole("article", { name: "Changes" })
    const chip = await within(card).findByRole("button", { name: "Open kickoff.txt" })
    fireEvent.click(chip)

    expect(await screen.findByRole("heading", { name: "kickoff.txt" })).toBeInTheDocument()
    expect(screen.getByLabelText("Resize file navigator and active file")).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(getWorkspaceArtifact).toHaveBeenCalledWith("artifact-output")
    expect(panelControl.resize).toHaveBeenCalledWith("13%")

    panelControl.resize.mockClear()
    fireEvent.doubleClick(screen.getByLabelText("Resize task and conversation"))
    fireEvent.doubleClick(screen.getByLabelText("Resize conversation and files"))
    fireEvent.doubleClick(screen.getByLabelText("Resize file navigator and active file"))
    expect(panelControl.resize.mock.calls).toEqual([["16%"], ["13%"], ["13%"], ["38%"]])

    chip.focus()
    fireEvent.click(chip)
    const close = screen.getByRole("button", { name: "Close file" })
    await waitFor(() => expect(close).toHaveFocus())
    // Opening the file that is already open is a real open: the server reads
    // and records it as the candidate's, and the pane stays mounted.
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(2)
    expect(getWorkspaceArtifact).toHaveBeenLastCalledWith("artifact-output", { openTrigger: "candidate" })
    fireEvent.keyDown(close, { key: "Escape" })
    // Closing returns focus to the file's row in the still-open files panel.
    const rail = screen.getByRole("complementary", { name: "Files & activity" })
    await waitFor(() => expect(within(rail).getByRole("button", { name: "Open kickoff.txt" })).toHaveFocus())
  })

  // Focuses the Files row first, as a keyboard or pointer press would, so the
  // focus move to the open file's Close button is observable.
  const clickKickoffRow = async () => {
    const rail = await screen.findByRole("complementary", { name: "Files & activity" })
    const row = await within(rail).findByRole("button", { name: "Open kickoff.txt" })
    row.focus()
    fireEvent.click(row)
  }

  it("shows a newer revision that re-opening the open file returns, in place", async () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const newer: CandidateWorkspaceArtifact = {
      ...output,
      latest_revision_id: "artifact-output-revision-4",
      latest_revision: {
        ...output.latest_revision!,
        revision_id: "artifact-output-revision-4",
        revision_number: 4,
        content: "Deadline: August 12",
        content_hash: "hash-4",
      },
    }
    const getWorkspaceArtifact = vi.fn().mockImplementation(
      async (_id: string, options?: { openTrigger?: string }) => (options?.openTrigger === "candidate" ? newer : output),
    )
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
      getWorkspaceArtifact,
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} directEditEnabled />,
    )
    await clickKickoffRow()
    expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
    const pane = screen.getByTestId("cowork-file-viewer")

    await clickKickoffRow()

    expect(await screen.findByText("Saved · revision 4")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Deadline: August 12")
    expect(screen.getByTestId("cowork-file-viewer")).toBe(pane)
  })

  it("keeps a dirty draft and reads nothing when the open file is opened again", async () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(output)
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
      getWorkspaceArtifact,
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} directEditEnabled />,
    )
    await clickKickoffRow()
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My unsaved draft" },
    })

    await clickKickoffRow()

    await waitFor(() => expect(screen.getByRole("button", { name: "Close file" })).toHaveFocus())
    expect(screen.queryByRole("alertdialog", { name: "Discard unsaved changes?" })).toBeNull()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("My unsaved draft")
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)
  })

  // first.txt at revision 3 with an older revision 2 in History.
  const firstWithHistory = (overrides: Partial<CoworkWorkspaceApi> = {}) => {
    const file = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    const older = { ...file.latest_revision!, revision_id: "artifact-first-old", revision_number: 2, content: "Older", content_hash: "hash-old" }
    return workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [file] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(file),
      listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [older, file.latest_revision!] }),
      ...overrides,
    })
  }

  it("records each view the candidate switches to with the revision it shows, and none on open", async () => {
    const recordWorkspaceArtifactView = vi.fn().mockResolvedValue(undefined)
    const api = firstWithHistory({ recordWorkspaceArtifactView })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.click(await screen.findByRole("tab", { name: "History" }))
    expect(recordWorkspaceArtifactView).not.toHaveBeenCalled()

    // History records the revision the candidate expands.
    fireEvent.click(screen.getByText("View revision"))
    expect(recordWorkspaceArtifactView).toHaveBeenLastCalledWith("artifact-first", {
      view_mode: "history",
      revision_id: "artifact-first-old",
    })

    fireEvent.click(screen.getByRole("tab", { name: "Preview" }))
    expect(recordWorkspaceArtifactView).toHaveBeenLastCalledWith("artifact-first", {
      view_mode: "preview",
      revision_id: "artifact-first-revision",
    })
    expect(recordWorkspaceArtifactView).toHaveBeenCalledTimes(2)
  })

  it("retries a failed view record once, then shows the error strip without blocking the pane", async () => {
    const recordWorkspaceArtifactView = vi.fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(undefined)
      .mockRejectedValue(new TypeError("Failed to fetch"))
    const api = firstWithHistory({ recordWorkspaceArtifactView })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.click(await screen.findByRole("tab", { name: "History" }))

    // A retry that lands shows nothing.
    fireEvent.click(screen.getByText("View revision"))
    await waitFor(() => expect(recordWorkspaceArtifactView).toHaveBeenCalledTimes(2))
    expect(recordWorkspaceArtifactView.mock.calls[1]).toEqual(recordWorkspaceArtifactView.mock.calls[0])
    expect(screen.queryByText("The view could not be recorded.")).toBeNull()

    // A retry that fails shows the strip; the switch itself already happened.
    fireEvent.click(screen.getByRole("tab", { name: "Preview" }))
    expect(screen.getByRole("tab", { name: "Preview" })).toHaveAttribute("data-active")
    expect(await screen.findByText("The view could not be recorded.")).toHaveAttribute("role", "alert")
    expect(recordWorkspaceArtifactView).toHaveBeenCalledTimes(4)
  })

  it("keeps legacy sessions without the frozen direct-edit capability read only", async () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(output),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Open kickoff.txt" }))

    expect(await screen.findByRole("heading", { name: "kickoff.txt" })).toBeInTheDocument()
    expect(screen.queryByRole("tab", { name: "Source" })).toBeNull()
    expect(screen.getByText("Source · read only")).toBeInTheDocument()
  })

  it("opens the sidebar viewer, preserves conversation scroll, and restores focus with Close and Escape", async () => {
    const baseSource = artifact("artifact-source", "routing.md", "source", "references/routing.md")
    const source = {
      ...baseSource,
      latest_revision: {
        ...baseSource.latest_revision!,
        metadata: { ...baseSource.latest_revision!.metadata, content_mode: "summary" },
      },
    }
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(source),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const fileButton = await screen.findByRole("button", { name: /open routing\.md/i })
    const firstThread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    firstThread.scrollTop = 91
    panelControl.resize.mockImplementationOnce(() => {
      firstThread.scrollTop = 73
    })
    fireEvent.click(fileButton)
    expect(await screen.findByRole("heading", { name: "routing.md" })).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")).toBe(firstThread)
    await waitFor(() => expect(firstThread.scrollTop).toBe(91))
    // The viewer header shows only the basename — no duplicated path subtitle.
    expect(screen.queryByText("references/routing.md")).toBeNull()
    expect(screen.getByText("Summary only — not the full file.")).toBeInTheDocument()

    // Close button: the preview closes but the files panel stays open on its file
    // list, and focus returns to the file's row (not the top-bar panel toggle).
    const close = screen.getByRole("button", { name: "Close file" })
    await waitFor(() => expect(close).toHaveFocus())
    fireEvent.click(close)
    expect(await screen.findByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(screen.queryByTestId("cowork-file-viewer")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Hide Files" })).toBeInTheDocument()
    const fileRow = screen.getByRole("button", { name: /open routing\.md/i })
    await waitFor(() => expect(fileRow).toHaveFocus())
    expect(document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")).toBe(firstThread)
    expect(firstThread.scrollTop).toBe(91)

    // Escape from a reopened preview also closes only the preview.
    firstThread.scrollTop = 37
    fireEvent.click(fileRow)
    const secondClose = await screen.findByRole("button", { name: "Close file" })
    fireEvent.keyDown(secondClose, { key: "Escape" })
    expect(await screen.findByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(screen.queryByTestId("cowork-file-viewer")).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole("button", { name: /open routing\.md/i })).toHaveFocus())
    expect(document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")).toBe(firstThread)
    expect(firstThread.scrollTop).toBe(37)
  })

  it("lets browser anchoring preserve the visible conversation when resetting the files split", async () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(output),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Open kickoff.txt" }))
    expect(await screen.findByRole("heading", { name: "kickoff.txt" })).toBeInTheDocument()
    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    thread.scrollTop = 91
    panelControl.resize.mockClear()
    panelControl.resize.mockImplementationOnce(() => {
      thread.scrollTop = 73
    })

    fireEvent.doubleClick(screen.getByLabelText("Resize conversation and files"))
    await act(async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 0))
    })

    expect(panelControl.resize).toHaveBeenCalledWith("13%")
    expect(thread.scrollTop).toBe(73)
  })

  it("requires an explicit discard before opening another file from dirty Work", async () => {
    const first = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    const second = artifact("artifact-second", "second.md", "active", "outputs/second.md")
    const getWorkspaceArtifact = vi.fn().mockImplementation((artifactId: string) =>
      Promise.resolve(artifactId === first.artifact_id ? first : second),
    )
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [first, second] }),
      getWorkspaceArtifact,
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for first.txt" }), {
      target: { value: "Unsaved first-file draft" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Open second.md" }))

    expect(screen.getByRole("alertdialog", { name: "Discard unsaved changes?" })).toBeInTheDocument()
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("first.txt")
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole("button", { name: "Discard changes and open file" }))

    expect(await screen.findByRole("heading", { name: "second.md" })).toBeInTheDocument()
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(2)
  })

  it("keeps the newest file selection when preview requests finish out of order", async () => {
    const first = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    const second = artifact("artifact-second", "second.md", "active", "outputs/second.md")
    const firstRequest = deferred<CandidateWorkspaceArtifact>()
    const secondRequest = deferred<CandidateWorkspaceArtifact>()
    const getWorkspaceArtifact = vi.fn().mockImplementation((artifactId: string) =>
      artifactId === first.artifact_id ? firstRequest.promise : secondRequest.promise,
    )
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [first, second] }),
      getWorkspaceArtifact,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.click(await screen.findByRole("button", { name: "Open second.md" }))
    await act(async () => {
      secondRequest.resolve(second)
    })
    expect(await screen.findByRole("heading", { name: "second.md" })).toBeInTheDocument()

    await act(async () => {
      firstRequest.resolve(first)
    })
    expect(screen.getByRole("heading", { name: "second.md" })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: "first.txt" })).toBeNull()
  })

  it("uses the persistent Files control in both rail-toggle states", async () => {
    const api = workspaceApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Hide Files" }))
    expect(screen.queryByRole("complementary", { name: "Files & activity" })).toBeNull()
    expect(screen.getByRole("button", { name: "Files" })).toBeInTheDocument()
  })

  it("restores an older revision of the open file without direct edit and re-reads the files", async () => {
    const file = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    const older = {
      ...file.latest_revision!,
      revision_id: "artifact-first-old",
      revision_number: 2,
      content: "Older contents",
      content_hash: "hash-old",
    }
    const restored = {
      ...file,
      latest_revision_id: "artifact-first-restored",
      latest_revision: {
        ...older,
        revision_id: "artifact-first-restored",
        revision_number: 4,
        creation_reason: "candidate_restore" as const,
      },
    }
    const restoreWorkspaceArtifactRevision = vi.fn().mockResolvedValue({ artifact: restored })
    const listWorkspaceArtifacts = vi.fn().mockImplementation(async () => ({
      items: [restoreWorkspaceArtifactRevision.mock.calls.length > 0 ? restored : file],
    }))
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(file)
    const api = workspaceApi({
      listWorkspaceArtifacts,
      getWorkspaceArtifact,
      listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [older, file.latest_revision!] }),
      restoreWorkspaceArtifactRevision,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.click(await screen.findByRole("tab", { name: "History" }))
    const fileReadsBefore = listWorkspaceArtifacts.mock.calls.length
    fireEvent.click(screen.getByRole("button", { name: "Restore this version" }))

    await waitFor(() => expect(restoreWorkspaceArtifactRevision).toHaveBeenCalledWith(
      "artifact-first",
      "artifact-first-old",
      expect.objectContaining({ base_revision_id: "artifact-first-revision", base_content_hash: "hash" }),
    ))
    expect(await within(screen.getByTestId("cowork-file-viewer")).findByText("Revision 4")).toBeInTheDocument()
    await waitFor(() => expect(listWorkspaceArtifacts.mock.calls.length).toBeGreaterThan(fileReadsBefore))
    // The re-read file list carries the restored revision, which the restore
    // response already showed: it is not read again as an assistant update.
    expect(getWorkspaceArtifact.mock.calls.filter(([, options]) => options?.openTrigger)).toEqual([])
  })

  it("keeps an assistant-made email read only and formatted once the session has ended, with direct edit on", async () => {
    const base = artifact("artifact-email", "kickoff_email", "active", "outputs/kickoff_email")
    const email = {
      ...base,
      artifact_type: "email",
      latest_revision: { ...base.latest_revision!, content: "**Subject:** Kickoff" },
    }
    const saveWorkspaceArtifactRevision = vi.fn()
    const recordWorkspaceArtifactView = vi.fn()
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [email] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(email),
      saveWorkspaceArtifactRevision,
      recordWorkspaceArtifactView,
    })
    const ended = buildCoworkSnapshot("empty")
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={{ ...ended, task: { ...ended.task, status: "in_review" } }}
        sessionId="session-1"
        api={api}
        directEditEnabled
        onSubmit={vi.fn()}
      />,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Open kickoff_email" }))

    expect((await screen.findByText("Subject:")).tagName).toBe("STRONG")
    expect(screen.getByText("Submitted · read only")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Source" })).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull()
    expect(screen.queryByRole("textbox", { name: "Work for kickoff_email" })).toBeNull()
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
    // An ended session records no views; the server would not count them.
    fireEvent.click(screen.getByRole("button", { name: "Source" }))
    expect(recordWorkspaceArtifactView).not.toHaveBeenCalled()
  })

  it("offers no restore in History once the session has ended, even with a restore API", async () => {
    const file = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    const older = { ...file.latest_revision!, revision_id: "artifact-first-old", revision_number: 2, content: "Older", content_hash: "hash-old" }
    const restoreWorkspaceArtifactRevision = vi.fn()
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [file] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(file),
      listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [older, file.latest_revision!] }),
      restoreWorkspaceArtifactRevision,
    })
    const ended = buildCoworkSnapshot("empty")
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={{ ...ended, task: { ...ended.task, status: "in_review" } }}
        sessionId="session-1"
        api={api}
        onSubmit={vi.fn()}
      />,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.click(await screen.findByRole("tab", { name: "History" }))

    expect(await screen.findByText("Revision 2")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Restore this version" })).toBeNull()
    expect(restoreWorkspaceArtifactRevision).not.toHaveBeenCalled()
  })
})

describe("Cowork Workspace — attempt deadline routes decisions/saves forward (WS19 P-2/P-3)", () => {
  const emptyDeliverableRows = () =>
    buildCoworkSnapshot("empty").task.deliverables.map((deliverable) => ({
      key: deliverable.key,
      label: deliverable.label,
      selected_artifact_id: null,
      selected_artifact_title: null,
      eligible_artifact_ids: [],
      linked_elsewhere: [],
    }))

  const progressUntilExpired = (isExpired: () => boolean) =>
    vi.fn().mockImplementation(async () => ({
      steps: [],
      time_remaining_minutes: isExpired() ? 0 : 28,
      timebox_deadline_at: null,
      deliverables: emptyDeliverableRows(),
    }))

  function timeExpiredError() {
    return new CandidateApiError(
      "The workspace request could not be completed.",
      409,
      "candidate_session_time_expired",
    )
  }

  it("swallows a direct-edit save that hits the deadline — no file-save error, routes forward", async () => {
    const file = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    let expired = false
    const saveWorkspaceArtifactRevision = vi.fn().mockImplementation(async () => {
      expired = true
      throw timeExpiredError()
    })
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [file] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(file),
      saveWorkspaceArtifactRevision,
      getWorkspaceProgress: progressUntilExpired(() => expired),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
        onSubmit={vi.fn()}
      />,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for first.txt" }), {
      target: { value: "a late edit past the deadline" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^save/i }))

    // The 409 is handled (no alert) and the surface routes forward to the submitted
    // footer.
    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-1/feedback",
    )
    expect(saveWorkspaceArtifactRevision).toHaveBeenCalled()
    expect(screen.queryByRole("alert")).toBeNull()
  })

  it("settles a direct-edit save and flips forward even when the follow-up re-read fails", async () => {
    const file = artifact("artifact-first", "first.txt", "active", "outputs/first.txt")
    let expired = false
    const saveWorkspaceArtifactRevision = vi.fn().mockImplementation(async () => {
      expired = true
      throw timeExpiredError()
    })
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [file] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue(file),
      saveWorkspaceArtifactRevision,
      getWorkspaceProgress: vi.fn().mockImplementation(async () => {
        if (expired) throw new Error("progress re-read failed")
        return { steps: [], time_remaining_minutes: 28, timebox_deadline_at: null, deliverables: emptyDeliverableRows() }
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
        onSubmit={vi.fn()}
      />,
    )

    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    fireEvent.change(await screen.findByRole("textbox", { name: "Work for first.txt" }), {
      target: { value: "a late edit past the deadline" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^save/i }))

    // The save promise settles (no hang), no alert, and the surface flips to the
    // submitted footer rather than the blocked screen.
    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-1/feedback",
    )
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
  })
})

describe("Cowork Workspace — conversation auto-scroll", () => {
  it("lands a reloaded session at the newest messages, not the top of history", async () => {
    // jsdom has no layout; a real reload has a tall history. The seed snapshot
    // carries the full history on first render (as it does on reload).
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(1200)
    const api = workspaceApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("active")} sessionId="session-1" api={api} />)

    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    await waitFor(() => expect(thread.scrollTop).toBe(1200))
  })

  it("scrolls to the newest content and shows the running turn's block when the candidate sends", async () => {
    const turn = deferred<{ kind: "assistant_message"; message: CandidateWorkspaceMessage }>()
    const api = workspaceApi({ assistantTurn: vi.fn().mockReturnValue(turn.promise) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const input = await screen.findByLabelText("Ask the AI Assistant")
    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    Object.defineProperty(thread, "scrollHeight", { configurable: true, value: 640 })

    fireEvent.change(input, { target: { value: "please analyze the export" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // Own send pins the thread to the bottom; the running turn's block is visible.
    await waitFor(() => expect(thread.scrollTop).toBe(640))
    expect(screen.getByText("Thinking")).toBeInTheDocument()
  })

  async function sendThenLandReply(scrollTopWhileResponding: number) {
    const candidate = persistedMessage("analyze the Q2 export")
    const reply: CandidateWorkspaceMessage = {
      ...persistedMessage("here is the ranked analysis"),
      message_id: "msg-assistant",
      role: "assistant",
      created_by_actor: "ai_assistant",
      seq: 2,
      // request_message_id settles the turn (no failure card).
      metadata: { request_message_id: "msg-request", assistant_turn_id: "turn-1" },
    }
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const turn = deferred<{ kind: "assistant_message"; message: CandidateWorkspaceMessage }>()
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      postWorkspaceMessage: vi.fn().mockResolvedValue({ ...candidate, message_id: "msg-request" }),
      assistantTurn: vi.fn().mockImplementation(async () => {
        durable = {
          active_turn: null,
          items: [
            { kind: "message", stream_position: 1, occurred_at: candidate.created_at, message: { ...candidate, message_id: "msg-request" } },
            { kind: "assistant_turn", stream_position: 2, assistant_turn_id: "turn-1", request_message_id: "msg-request", started_at: candidate.created_at, ended_at: reply.created_at, outcome: "completed", steps: [] },
            { kind: "message", stream_position: 3, occurred_at: reply.created_at, message: reply },
          ],
        }
        return turn.promise
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    const input = await screen.findByLabelText("Ask the AI Assistant")
    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    Object.defineProperty(thread, "clientHeight", { configurable: true, value: 100 })
    Object.defineProperty(thread, "scrollHeight", { configurable: true, value: 1000 })

    fireEvent.change(input, { target: { value: "analyze the Q2 export" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // Own send pins to the bottom, then the candidate moves the viewport while the
    // turn runs.
    await waitFor(() => expect(thread.scrollTop).toBe(1000))
    await waitFor(() => expect(api.assistantTurn).toHaveBeenCalled())
    thread.scrollTop = scrollTopWhileResponding

    await act(async () => turn.resolve({ kind: "assistant_message", message: reply }))
    await screen.findByText("here is the ranked analysis")
    return thread
  }

  it("does not yank a candidate who scrolled up while the assistant reply lands", async () => {
    const thread = await sendThenLandReply(0)
    // 0 + 100 = 100 < 1000 - 100 → stays where the candidate left it.
    expect(thread.scrollTop).toBe(0)
  })

  it("follows the reply to the bottom when the candidate stayed near the bottom", async () => {
    const thread = await sendThenLandReply(940)
    // 940 + 100 = 1040 >= 1000 - 100 → follows to the new bottom.
    expect(thread.scrollTop).toBe(1000)
  })
})

describe("Cowork Workspace — the live turn after a retry or a refresh", () => {
  type TurnResponse = Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>
  const at = (seconds: number) => new Date(Date.parse("2026-08-25T00:00:00Z") + seconds * 1000).toISOString()
  const ask = { kind: "message" as const, stream_position: 1, occurred_at: at(0), message: persistedMessage("sent") }
  const advance = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }
  async function renderAt150s(read: () => Promise<CandidateWorkspaceConversationResponse>, turn: Promise<TurnResponse>) {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(at(150)))
    const api = workspaceApi({ getWorkspaceConversation: vi.fn(read), assistantTurn: vi.fn().mockReturnValue(turn) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
    await advance(10)
  }

  it("keeps a retry's clock on its click when the server starts the turn later", async () => {
    const failed = [ask, {
      kind: "assistant_failure" as const, stream_position: 2, occurred_at: at(1), request_message_id: "msg-request",
      assistant_turn_id: "turn-1", error_code: "assistant_turn_provider_unavailable", can_retry: true,
    }]
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: failed }
    await renderAt150s(async () => durable, deferred<TurnResponse>().promise)

    // The failed attempt began 150 s ago; the retry is an attempt of its own.
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    expect(screen.getByText("· 0s")).toBeInTheDocument()
    durable = {
      active_turn: {
        request_message_id: "msg-request", assistant_turn_id: "turn-2", started_at: at(153),
        retry_of_assistant_turn_id: "turn-1", progress: { steps: [] },
      },
      items: failed,
    }
    await advance(3700)
    expect(screen.getByText("· 3s")).toBeInTheDocument()

    // The poll names the turn, started 3 s after the click: the clock keeps the click, not 1s.
    await advance(1800)
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.getByText("· 4s")).toBeInTheDocument()
  })

  it("keeps the refreshed turn when an older poll answers after the refresh", async () => {
    const reply = {
      kind: "message" as const, stream_position: 3, occurred_at: at(160),
      message: {
        ...persistedMessage("Grounded answer."), message_id: "msg-reply", role: "assistant" as const,
        created_by_actor: "ai_assistant" as const, metadata: { request_message_id: "msg-request" },
      },
    }
    const ended: CandidateWorkspaceConversationResponse = {
      active_turn: null,
      items: [ask, {
        kind: "assistant_turn", stream_position: 2, assistant_turn_id: "turn-1", request_message_id: "msg-request",
        started_at: at(150), ended_at: at(160), outcome: "completed", steps: [],
      }, reply],
    }
    const stalePoll = deferred<CandidateWorkspaceConversationResponse>()
    const turn = deferred<TurnResponse>()
    let read = async (): Promise<CandidateWorkspaceConversationResponse> => ({ active_turn: null, items: [] })
    await renderAt150s(() => read(), turn.promise)
    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "sent" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // A poll leaves while the turn runs and answers only after the turn's refresh.
    read = () => stalePoll.promise
    await advance(5000)
    read = async () => ended
    turn.resolve({ kind: "assistant_message", message: reply.message, outcome: "completed" })
    await advance(10)
    stalePoll.resolve({
      active_turn: { request_message_id: "msg-request", assistant_turn_id: "turn-1", started_at: at(150), progress: { steps: [] } },
      items: [ask],
    })
    await advance(10)

    expect(screen.getByText("Grounded answer.")).toBeInTheDocument()
    expect(screen.getByText("Worked for 10s")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
  })
})

describe("Cowork Workspace — reload while a turn is in flight", () => {
  // The conversation payload's authoritative in-flight signal (frozen contract):
  // active_turn is the unique started-but-not-terminal assistant turn, or null.
  type ActiveTurn = Omit<NonNullable<CandidateWorkspaceConversationResponse["active_turn"]>, "progress">
  const conversation = (
    items: CandidateWorkspaceConversationResponse["items"],
    active_turn: ActiveTurn | null,
  ): CandidateWorkspaceConversationResponse =>
    ({ items, active_turn: active_turn && { ...active_turn, progress: { steps: [] } } })

  it("restores the job-running state from active_turn on reload, then clears when the turn goes terminal", async () => {
    vi.useFakeTimers()
    const startedAt = "2026-08-25T00:00:00.000Z"
    vi.setSystemTime(new Date(Date.parse(startedAt) + 40_000)) // 40s into the turn

    const requestItem = {
      kind: "message" as const,
      stream_position: 1,
      occurred_at: startedAt,
      message: { ...persistedMessage("analyze the export"), message_id: "req-1", created_at: startedAt },
    }
    const replyItem = {
      kind: "message" as const,
      stream_position: 2,
      occurred_at: "2026-08-25T00:00:58.000Z",
      message: {
        ...persistedMessage("here is the analysis"),
        message_id: "ans-1",
        role: "assistant" as const,
        created_by_actor: "ai_assistant" as const,
        metadata: { request_message_id: "req-1" },
        seq: 2,
        created_at: "2026-08-25T00:00:58.000Z",
      },
    }

    // A running retry: the newest durable item is the old failure card, but
    // active_turn is set — the busy state must come from active_turn, not the feed
    // tail. The claimed failure's retry is the running turn, so the projection
    // marks it can_retry: false (no Retry action on the claimed card).
    const failureItem = {
      kind: "assistant_failure" as const,
      stream_position: 2,
      occurred_at: "2026-08-25T00:00:20.000Z",
      request_message_id: "req-1",
      assistant_turn_id: "turn-1",
      error_code: "assistant_turn_provider_unavailable",
      can_retry: false,
    }

    let durable = conversation([requestItem, failureItem], {
      request_message_id: "req-1",
      assistant_turn_id: "turn-2",
      started_at: startedAt,
      retry_of_assistant_turn_id: "turn-1",
    })
    const api = workspaceApi({ getWorkspaceConversation: vi.fn().mockImplementation(async () => durable) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    // Flush the initial durable load (reload rehydration).
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    // The server turn is still running: job-running state restored, composer
    // still editable behind a Stop control, clock counting from
    // active_turn.started_at (≈40s), not 0.
    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.getByText("· 40s")).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).not.toBeDisabled()
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument()
    // The claimed prior failure carries no Retry action (its retry is running).
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()
    expect(screen.getByText("Retry requested.")).toBeInTheDocument()

    // The reply lands and active_turn clears via the poll → indicator clears,
    // composer re-enables.
    durable = conversation([requestItem, replyItem], null)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.getByLabelText("Ask the AI Assistant")).not.toBeDisabled()
    expect(screen.getByText("here is the analysis")).toBeInTheDocument()

    vi.useRealTimers()
  })

  it("updates the open file when a turn restored after reload ends by poll", async () => {
    vi.useFakeTimers()
    const startedAt = "2026-08-25T00:00:00.000Z"
    vi.setSystemTime(new Date(Date.parse(startedAt) + 10_000))
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const updatedOutput: CandidateWorkspaceArtifact = {
      ...output,
      latest_revision_id: "artifact-output-revision-4",
      latest_revision: {
        ...output.latest_revision!,
        revision_id: "artifact-output-revision-4",
        revision_number: 4,
        content: "Deadline: August 12",
        content_hash: "hash-4",
        created_by_actor: "ai_assistant",
        created_from_changeset_id: "cs-1",
        creation_reason: "changeset_apply",
      },
    }
    const requestItem = {
      kind: "message" as const,
      stream_position: 1,
      occurred_at: startedAt,
      message: { ...persistedMessage("add the deadline"), message_id: "req-1", created_at: startedAt },
    }
    const changeSetItem = {
      kind: "change_set" as const,
      stream_position: 2,
      occurred_at: "2026-08-25T00:00:20.000Z",
      request_message_id: "req-1",
      display_state: "applied" as const,
      chat_opened_at: null,
      changeset: changeSet("applied"),
      changed_artifacts: [{ artifact_id: "artifact-output", path: "outputs/kickoff.txt", created: false }],
    }
    let durable = conversation([requestItem], {
      request_message_id: "req-1",
      assistant_turn_id: "turn-1",
      started_at: startedAt,
    })
    let listed = output
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async () => listed),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    fireEvent.click(within(screen.getByRole("complementary", { name: "Files & activity" })).getByRole("button", { name: "Open kickoff.txt" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()

    // No client promise owns this turn: only the poll sees it end with the write.
    durable = conversation([requestItem, changeSetItem], null)
    listed = updatedOutput
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(screen.getByText("Saved · revision 4")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Deadline: August 12")
    expect(api.getWorkspaceArtifact).toHaveBeenLastCalledWith("artifact-output", { openTrigger: "assistant_update" })
    vi.useRealTimers()
  })

  it("shows a revision that only a poll sees once its assistant-update read returns it", async () => {
    vi.useFakeTimers()
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    // Not an AI change: a save from another tab or a restore elsewhere.
    const newer: CandidateWorkspaceArtifact = {
      ...output,
      latest_revision_id: "artifact-output-revision-4",
      latest_revision: {
        ...output.latest_revision!,
        revision_id: "artifact-output-revision-4",
        revision_number: 4,
        content: "Saved elsewhere",
        content_hash: "hash-4",
      },
    }
    const reread = deferred<CandidateWorkspaceArtifact>()
    let listed = output
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) =>
        options?.openTrigger === "assistant_update" ? reread.promise : output,
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} directEditEnabled />,
    )
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    fireEvent.click(within(screen.getByRole("complementary", { name: "Files & activity" })).getByRole("button", { name: "Open kickoff.txt" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    listed = newer
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    // The polled list alone never puts a revision on screen.
    expect(api.getWorkspaceArtifact).toHaveBeenLastCalledWith("artifact-output", { openTrigger: "assistant_update" })
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Contents of kickoff.txt")

    await act(async () => {
      reread.resolve(newer)
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(screen.getByText("Saved · revision 4")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Saved elsewhere")
    vi.useRealTimers()
  })

  // A reloaded session whose open file gets an AI revision that only the poll sees.
  const pollOnlyAiChange = (overrides: Partial<CoworkWorkspaceApi> = {}) => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const aiRevision = (number: number, content: string) => ({
      ...output.latest_revision!,
      revision_id: `artifact-output-revision-${number}`,
      parent_revision_id: `artifact-output-revision-${number - 1}`,
      revision_number: number,
      content,
      content_hash: `hash-${number}`,
      created_by_actor: "ai_assistant" as const,
      created_from_changeset_id: "cs-1",
      creation_reason: "changeset_apply" as const,
    })
    const intermediate = aiRevision(4, "Deadline: TBD")
    const latest = aiRevision(5, "Deadline: August 12")
    const updatedOutput: CandidateWorkspaceArtifact = {
      ...output,
      latest_revision_id: latest.revision_id,
      latest_revision: latest,
    }
    let listed = output
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async () => listed),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () => ({
        items: listed === output ? [output.latest_revision!] : [output.latest_revision!, intermediate, latest],
      })),
      saveWorkspaceArtifactRevision: vi.fn(),
      ...overrides,
    })
    const aiWritesTheFile = () => { listed = updatedOutput }
    return { api, aiWritesTheFile }
  }

  const renderAndOpenKickoff = async (api: CoworkWorkspaceApi) => {
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshot("empty")}
        sessionId="session-1"
        api={api}
        directEditEnabled
      />,
    )
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    fireEvent.click(within(screen.getByRole("complementary", { name: "Files & activity" })).getByRole("button", { name: "Open kickoff.txt" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()
  }

  const advancePolls = async (count: number) => {
    for (let poll = 0; poll < count; poll += 1) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000)
      })
    }
  }

  it("floats the assistant-updated notice when a poll brings an AI change under a dirty draft", async () => {
    vi.useFakeTimers()
    const { api, aiWritesTheFile } = pollOnlyAiChange()
    await renderAndOpenKickoff(api)
    fireEvent.change(screen.getByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My own edit" },
    })

    aiWritesTheFile()
    await advancePolls(1)

    expect(screen.getByText("The assistant updated this file")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("My own edit")
    vi.useRealTimers()
  })

  it("re-reads a clean open file once per AI revision that a poll sees, with the full History", async () => {
    vi.useFakeTimers()
    const { api, aiWritesTheFile } = pollOnlyAiChange()
    await renderAndOpenKickoff(api)

    aiWritesTheFile()
    await advancePolls(3)

    const assistantUpdateReads = vi.mocked(api.getWorkspaceArtifact!).mock.calls.filter(
      ([, options]) => options?.openTrigger === "assistant_update",
    )
    expect(assistantUpdateReads).toEqual([["artifact-output", { openTrigger: "assistant_update" }]])
    expect(screen.getByText("Saved · revision 5")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(screen.getByText("Revision 4")).toBeInTheDocument()
    vi.useRealTimers()
  })

  it("keeps the open file and offers Retry when the re-read after an AI change fails", async () => {
    vi.useFakeTimers()
    const { api, aiWritesTheFile } = pollOnlyAiChange()
    const readOnOpen = api.getWorkspaceArtifact!
    let failReread = true
    api.getWorkspaceArtifact = vi.fn().mockImplementation(async (id: string, options?: { openTrigger?: string }) => {
      if (options?.openTrigger === "assistant_update" && failReread) throw new TypeError("Failed to fetch")
      return readOnOpen(id, options as never)
    })
    await renderAndOpenKickoff(api)

    aiWritesTheFile()
    await advancePolls(1)

    const pane = screen.getByTestId("cowork-file-viewer")
    expect(within(pane).getByRole("alert")).toHaveTextContent("The file couldn’t refresh.")
    // The failed read put nothing on screen: the pane keeps the revision it has.
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Contents of kickoff.txt")

    failReread = false
    fireEvent.click(within(pane).getByRole("button", { name: "Retry" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(within(pane).queryByText("The file couldn’t refresh.")).toBeNull()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Deadline: August 12")
    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(screen.getByText("Revision 4")).toBeInTheDocument()
    vi.useRealTimers()
  })

  // kickoff.txt at revision 3, with AI revisions 4..6 the test lists and serves on demand.
  const kickoffRevisions = () => {
    const output = artifact("artifact-output", "kickoff.txt", "active", "outputs/kickoff.txt")
    const revision = (number: number) => number === 3 ? output.latest_revision! : ({
      ...output.latest_revision!,
      revision_id: `artifact-output-revision-${number}`,
      parent_revision_id: `artifact-output-revision-${number - 1}`,
      revision_number: number,
      content: `AI draft ${number}`,
      content_hash: `hash-${number}`,
      created_by_actor: "ai_assistant" as const,
      created_from_changeset_id: `cs-${number}`,
      creation_reason: "changeset_apply" as const,
    })
    const at = (number: number): CandidateWorkspaceArtifact => ({
      ...output,
      latest_revision_id: revision(number).revision_id,
      latest_revision: revision(number),
    })
    const historyTo = (number: number) => ({
      items: Array.from({ length: number - 2 }, (_, index) => revision(index + 3)),
    })
    return { at, historyTo }
  }

  const assistantUpdateReadCount = (api: CoworkWorkspaceApi) =>
    vi.mocked(api.getWorkspaceArtifact!).mock.calls.filter(
      ([, options]) => options?.openTrigger === "assistant_update",
    ).length

  it("reads a revision that waited behind a draft as soon as Cancel discards it, keeping the base when the read fails", async () => {
    vi.useFakeTimers()
    const { api, aiWritesTheFile } = pollOnlyAiChange()
    const readOnOpen = api.getWorkspaceArtifact!
    api.getWorkspaceArtifact = vi.fn().mockImplementation(async (id: string, options?: { openTrigger?: string }) => {
      if (options?.openTrigger === "assistant_update") throw new TypeError("Failed to fetch")
      return readOnOpen(id, options as never)
    })
    await renderAndOpenKickoff(api)
    const editor = screen.getByRole("textbox", { name: "Work for kickoff.txt" })
    fireEvent.change(editor, { target: { value: "My own edit" } })
    aiWritesTheFile()
    await advancePolls(1)
    expect(screen.getByText("The assistant updated this file")).toBeInTheDocument()
    expect(assistantUpdateReadCount(api)).toBe(0)

    discardDraft()
    // Far short of the next poll.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(assistantUpdateReadCount(api)).toBe(1)
    const pane = screen.getByTestId("cowork-file-viewer")
    expect(within(pane).getByRole("alert")).toHaveTextContent("The file couldn’t refresh.")
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("Contents of kickoff.txt")
    vi.useRealTimers()
  })

  it("lets Cancel retry a waiting revision whose earlier refresh failed", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    let refreshFails = true
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) => {
        if (!options?.openTrigger) return at(3)
        if (refreshFails) throw new TypeError("Failed to fetch")
        return listed
      }),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        historyTo(listed.latest_revision!.revision_number),
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)

    listed = at(4)
    await advancePolls(1)
    const pane = screen.getByTestId("cowork-file-viewer")
    expect(within(pane).getByRole("alert")).toHaveTextContent("The file couldn’t refresh.")
    expect(assistantUpdateReadCount(api)).toBe(1)

    fireEvent.change(screen.getByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My own edit" },
    })
    refreshFails = false
    discardDraft()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(assistantUpdateReadCount(api)).toBe(2)
    expect(within(pane).queryByText("The file couldn’t refresh.")).toBeNull()
    expect(screen.getByText("Saved · revision 4")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("AI draft 4")
    vi.useRealTimers()
  })

  it("keeps the newer revision a refresh showed when a restore answers with an older one", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    const older = { ...at(3).latest_revision!, revision_id: "artifact-output-old", revision_number: 2, content: "Older", content_hash: "hash-old" }
    // The restore writes revision 4; the AI writes revision 5 before the
    // restore's own re-read of the file list.
    const restored: CandidateWorkspaceArtifact = {
      ...at(3),
      latest_revision_id: "artifact-output-revision-4",
      latest_revision: { ...older, revision_id: "artifact-output-revision-4", revision_number: 4, creation_reason: "candidate_restore" },
    }
    const restoreWorkspaceArtifactRevision = vi.fn().mockResolvedValue({ artifact: restored })
    const restoredYet = () => restoreWorkspaceArtifactRevision.mock.calls.length > 0
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [restoredYet() ? at(5) : at(3)] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) =>
        options?.openTrigger ? at(5) : at(3),
      ),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        restoredYet() ? { items: [older, ...historyTo(5).items] } : { items: [older, at(3).latest_revision!] },
      ),
      restoreWorkspaceArtifactRevision,
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)

    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    fireEvent.click(within(screen.getByText("Revision 2").closest("li")!).getByRole("button", { name: "Restore this version" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(screen.getByText("Saved · revision 5")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("tab", { name: "Work" }))
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("AI draft 5")
    // Revision 5 counts as shown: later polls read it no more.
    await advancePolls(2)
    expect(assistantUpdateReadCount(api)).toBe(1)
    expect(screen.getByText("Saved · revision 5")).toBeInTheDocument()
    vi.useRealTimers()
  })

  it.each(["succeeds", "fails"] as const)(
    "drops an older refresh that %s after a newer one has landed",
    async (lateOutcome) => {
      vi.useFakeTimers()
      const { at, historyTo } = kickoffRevisions()
      let listed = at(3)
      const lateDetail = deferred<CandidateWorkspaceArtifact>()
      const lateHistory = deferred<ReturnType<typeof historyTo>>()
      let refreshes = 0
      const api = workspaceApi({
        listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
        getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) => {
          if (!options?.openTrigger) return listed
          refreshes += 1
          return refreshes === 1 ? lateDetail.promise : at(6)
        }),
        listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
          refreshes === 0 ? historyTo(3) : refreshes === 1 ? lateHistory.promise : historyTo(6),
        ),
        saveWorkspaceArtifactRevision: vi.fn(),
      })
      await renderAndOpenKickoff(api)

      listed = at(4)
      await advancePolls(1)
      listed = at(6)
      await advancePolls(1)
      expect(screen.getByText("Saved · revision 6")).toBeInTheDocument()

      await act(async () => {
        if (lateOutcome === "succeeds") {
          lateDetail.resolve(at(4))
          lateHistory.resolve(historyTo(4))
        } else {
          lateDetail.reject(new TypeError("Failed to fetch"))
          lateHistory.reject(new TypeError("Failed to fetch"))
        }
        await vi.advanceTimersByTimeAsync(10)
      })

      const pane = screen.getByTestId("cowork-file-viewer")
      expect(within(pane).queryByText("The file couldn’t refresh.")).toBeNull()
      expect(screen.getByText("Saved · revision 6")).toBeInTheDocument()
      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      expect(screen.getByText("Revision 5")).toBeInTheDocument()
      vi.useRealTimers()
    },
  )

  it("never puts an older revision from a poll's re-read over a newer one from the click", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    const clickRead = deferred<CandidateWorkspaceArtifact>()
    const pollRead = deferred<CandidateWorkspaceArtifact>()
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation((_id: string, options?: { openTrigger?: string }) =>
        options?.openTrigger ? pollRead.promise : clickRead.promise,
      ),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        historyTo(listed.latest_revision!.revision_number),
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    // The click shows revision 3 from the poll and leaves its own read open.
    await renderAndOpenKickoff(api)
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()

    // A poll sees revision 4 and starts its own re-read.
    listed = at(4)
    await advancePolls(1)

    // The click's read lands first, with revision 5.
    await act(async () => {
      clickRead.resolve(at(5))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Saved · revision 5")).toBeInTheDocument()

    // The poll's re-read lands last, with revision 4: the screen keeps 5.
    await act(async () => {
      pollRead.resolve(at(4))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Saved · revision 5")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("AI draft 5")
    vi.useRealTimers()
  })

  it("reloads the full History after Load latest clears a dirty draft", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async () => listed),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        historyTo(listed.latest_revision!.revision_number),
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)
    fireEvent.change(screen.getByRole("textbox", { name: "Work for kickoff.txt" }), {
      target: { value: "My own edit" },
    })

    listed = at(5)
    await advancePolls(1)
    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByRole("textbox", { name: "Work for kickoff.txt" })).toHaveValue("AI draft 5")

    await advancePolls(1)

    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(screen.getByText("Revision 4")).toBeInTheDocument()
    vi.useRealTimers()
  })

  it("counts the revision a refresh returned, so a newer read is not repeated", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      // The detail read is newer than the poll that started it.
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) =>
        options?.openTrigger ? at(5) : listed,
      ),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        listed.latest_revision!.revision_number === 3 ? historyTo(3) : historyTo(5),
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)

    listed = at(4)
    await advancePolls(1)
    listed = at(5)
    await advancePolls(3)

    expect(assistantUpdateReadCount(api)).toBe(1)
    vi.useRealTimers()
  })

  it("counts History only from the History read when the detail read is newer", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    let historyReads = 0
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) =>
        options?.openTrigger ? at(6) : listed,
      ),
      // The History read ran before the AI wrote revisions 5 and 6.
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () => {
        historyReads += 1
        return historyReads === 1 ? historyTo(3) : historyReads === 2 ? historyTo(4) : historyTo(6)
      }),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)

    listed = at(4)
    await advancePolls(1)
    listed = at(6)
    await advancePolls(2)

    expect(assistantUpdateReadCount(api)).toBe(1)
    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(screen.getByText("Revision 5")).toBeInTheDocument()
    vi.useRealTimers()
  })

  it("shows the refresh as retrying when a newer revision starts recovery after a failure", async () => {
    vi.useFakeTimers()
    const { at, historyTo } = kickoffRevisions()
    let listed = at(3)
    const recovery = deferred<CandidateWorkspaceArtifact>()
    let refreshes = 0
    const api = workspaceApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [listed] })),
      getWorkspaceArtifact: vi.fn().mockImplementation(async (_id: string, options?: { openTrigger?: string }) => {
        if (!options?.openTrigger) return listed
        refreshes += 1
        if (refreshes === 1) throw new TypeError("Failed to fetch")
        return recovery.promise
      }),
      listWorkspaceArtifactRevisions: vi.fn().mockImplementation(async () =>
        historyTo(listed.latest_revision!.revision_number),
      ),
      saveWorkspaceArtifactRevision: vi.fn(),
    })
    await renderAndOpenKickoff(api)

    listed = at(4)
    await advancePolls(1)
    const pane = screen.getByTestId("cowork-file-viewer")
    expect(within(pane).getByRole("button", { name: "Retry" })).toBeEnabled()

    listed = at(5)
    await advancePolls(1)

    expect(within(pane).queryByRole("button", { name: "Retry" })).toBeNull()
    expect(within(pane).getByRole("button", { name: "Retrying…" })).toBeDisabled()

    await act(async () => {
      recovery.resolve(at(5))
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(within(pane).queryByText("The file couldn’t refresh.")).toBeNull()
    vi.useRealTimers()
  })

  it("stays idle when a candidate message never started a turn (active_turn null), composer enabled", async () => {
    // Reload between message-persist and turn-start: the newest item is a candidate
    // message but active_turn is null, so the surface must not be stuck busy.
    const durable = conversation(
      [
        {
          kind: "message",
          stream_position: 1,
          occurred_at: "2026-08-25T00:00:00Z",
          message: { ...persistedMessage("queued ask"), message_id: "req-1" },
        },
      ],
      null,
    )
    const api = workspaceApi({ getWorkspaceConversation: vi.fn().mockResolvedValue(durable) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    expect(await screen.findByText("queued ask")).toBeInTheDocument()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.getByLabelText("Ask the AI Assistant")).not.toBeDisabled()
  })

  it.each([
    ["missing fields", { request_message_id: "req-1" }],
    ["wrong type request_message_id", { request_message_id: 1, assistant_turn_id: "turn-1", started_at: "2026-08-25T00:00:00Z" }],
    ["empty request_message_id", { request_message_id: "", assistant_turn_id: "turn-1", started_at: "2026-08-25T00:00:00Z" }],
    ["numeric-like started_at \"0\"", { request_message_id: "req-1", assistant_turn_id: "turn-1", started_at: "0" }],
    ["null retry_of_assistant_turn_id", { request_message_id: "req-1", assistant_turn_id: "turn-1", started_at: "2026-08-25T00:00:00Z", retry_of_assistant_turn_id: null }],
  ])("blocks workspace load on a malformed active_turn (%s), never rendering busy or idle", async (_label, active_turn) => {
    const durable = {
      items: [
        {
          kind: "message",
          stream_position: 1,
          occurred_at: "2026-08-25T00:00:00Z",
          message: { ...persistedMessage("queued ask"), message_id: "req-1" },
        },
      ],
      active_turn,
    } as unknown as CandidateWorkspaceConversationResponse
    const api = workspaceApi({ getWorkspaceConversation: vi.fn().mockResolvedValue(durable) })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    expect(await screen.findByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
  })
})

// A turn can outlive its POST: the ALB idle timeout (300 s) answers 504 while
// the server keeps working and later commits the outcome. The poll's
// active_turn, not the failed request, says whether the turn still runs.
describe("Cowork Workspace — a turn that outlives its request", () => {
  type TurnResponse = Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>
  type ConversationItems = CandidateWorkspaceConversationResponse["items"]

  const startedAt = "2026-09-02T17:00:00.000Z"
  const failureCopy = "The AI Assistant couldn’t respond."

  const advance = async (ms: number) => {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }

  // Sends one ask whose turn POST fails with a gateway 504 after 300 s while the
  // server still reports the turn as active. `earlier` is the history before it.
  async function sendAndOutliveRequest(earlier: ConversationItems = []) {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(startedAt))
    const ask = {
      kind: "message" as const,
      stream_position: earlier.length + 1,
      occurred_at: startedAt,
      message: { ...persistedMessage("Summarise the export", {}), message_id: "msg-request", created_at: startedAt },
    }
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: earlier }
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi
      .fn()
      .mockResolvedValue({ kind: "assistant_message", message: ask.message, outcome: "completed" })
      .mockImplementationOnce(() => {
        durable = {
          active_turn: {
            request_message_id: "msg-request", assistant_turn_id: "turn-1",
            started_at: startedAt, progress: { steps: [] },
          },
          items: [...earlier, ask],
        }
        return turn.promise
      })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      postWorkspaceMessage: vi.fn().mockResolvedValue(ask.message),
      assistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)
    await advance(10)

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Summarise the export" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await advance(10)
    expect(assistantTurn).toHaveBeenCalledWith("msg-request")

    vi.setSystemTime(new Date(Date.parse(startedAt) + 300_000))
    await act(async () => {
      turn.reject(new CandidateApiError("Request failed (504)", 504, "unknown_error"))
      await vi.advanceTimersByTimeAsync(10)
    })
    // One clock tick past the jump, so the block shows the new time.
    await advance(1000)

    const settle = async (next: ConversationItems) => {
      durable = { active_turn: null, items: [...earlier, ask, ...next] }
      await advance(5000)
    }
    return { assistantTurn, settle, nextPosition: ask.stream_position + 1 }
  }

  it("keeps the running state and offers no Retry while the server still runs the turn, then shows the reply", async () => {
    const { assistantTurn, settle, nextPosition } = await sendAndOutliveRequest()

    expect(screen.getByText("Thinking")).toBeInTheDocument()
    expect(screen.queryByText(failureCopy)).toBeNull()
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()

    await settle([
      {
        kind: "message",
        stream_position: nextPosition,
        occurred_at: "2026-09-02T17:05:10.000Z",
        message: {
          ...persistedMessage("Here is the export summary."),
          message_id: "msg-reply",
          role: "assistant",
          created_by_actor: "ai_assistant",
          metadata: { request_message_id: "msg-request" },
          seq: 2,
        },
      },
    ])

    expect(screen.getByText("Here is the export summary.")).toBeInTheDocument()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.queryByText(failureCopy)).toBeNull()
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull()
    expect(assistantTurn).toHaveBeenCalledTimes(1)
  })

  it("shows the failure card with Retry when the turn ends with no outcome for the request", async () => {
    const { assistantTurn, settle } = await sendAndOutliveRequest()

    await settle([])

    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.getByText(failureCopy)).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(10)
    expect(assistantTurn).toHaveBeenCalledTimes(2)
    expect(assistantTurn).toHaveBeenLastCalledWith("msg-request")
  })

  it("shows the recorded failure when the turn ends with an assistant_failure", async () => {
    const { assistantTurn, settle, nextPosition } = await sendAndOutliveRequest()

    await settle([
      {
        kind: "assistant_failure",
        stream_position: nextPosition,
        occurred_at: "2026-09-02T17:05:10.000Z",
        request_message_id: "msg-request",
        assistant_turn_id: "turn-1",
        error_code: "assistant_turn_provider_unavailable",
        can_retry: true,
      },
    ])

    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.getAllByText(failureCopy)).toHaveLength(1)
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(10)
    expect(assistantTurn).toHaveBeenLastCalledWith("msg-request", "turn-1")
  })

  it("does not retry an earlier failure while the server still runs a later turn", async () => {
    const { assistantTurn } = await sendAndOutliveRequest([
      {
        kind: "message",
        stream_position: 1,
        occurred_at: "2026-09-02T16:50:00.000Z",
        message: { ...persistedMessage("Check the totals", {}), message_id: "msg-earlier" },
      },
      {
        kind: "assistant_failure",
        stream_position: 2,
        occurred_at: "2026-09-02T16:50:05.000Z",
        request_message_id: "msg-earlier",
        assistant_turn_id: "turn-earlier",
        error_code: "assistant_turn_provider_unavailable",
        can_retry: true,
      },
    ])

    expect(screen.getByText("Thinking")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await advance(10)
    expect(assistantTurn).toHaveBeenCalledTimes(1)
  })
})

describe("Cowork Workspace — stop control and queued draft", () => {
  type TurnResponse = Awaited<ReturnType<NonNullable<CoworkWorkspaceApi["assistantTurn"]>>>

  const askItem = (
    body: string,
    messageId = "msg-request",
  ): CandidateWorkspaceConversationResponse["items"][number] => ({
    kind: "message",
    stream_position: 1,
    occurred_at: "2026-09-02T17:00:00Z",
    message: { ...persistedMessage(body, {}), message_id: messageId },
  })

  // Frozen backend contract: a cancelled turn leaves a stopped turn item.
  const stoppedItems = (requestMessageId = "msg-request"): CandidateWorkspaceConversationResponse["items"] => [
    { kind: "assistant_turn", stream_position: 2, request_message_id: requestMessageId, assistant_turn_id: "turn-1", started_at: "2026-09-02T17:00:00Z", ended_at: "2026-09-02T17:00:05Z", outcome: "stopped", steps: [] },
  ]

  const restoredTurn = (requestMessageId: string, startedAt: string) =>
    ({
      request_message_id: requestMessageId, assistant_turn_id: "turn-1",
      started_at: startedAt, progress: { steps: [] },
    }) as unknown as CandidateWorkspaceConversationResponse["active_turn"]

  const send = (body: string) => {
    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: body } })
    fireEvent.keyDown(input, { key: "Enter" })
    return input
  }

  it("stops the in-flight turn and marks the ask stopped with no reply", async () => {
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi.fn().mockReturnValue(turn.promise)
    const cancelAssistantTurn = vi.fn().mockResolvedValue({ turn_id: "turn-1", status: "cancelled" })
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      assistantTurn,
      cancelAssistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("summarise the export")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await waitFor(() => expect(cancelAssistantTurn).toHaveBeenCalledWith("msg-request"))

    durable = { active_turn: null, items: [askItem("summarise the export"), ...stoppedItems()] }
    await act(async () =>
      turn.resolve({ kind: "cancelled", outcome: "cancelled", turn_id: "turn-1" }),
    )

    expect(await screen.findByText("Stopped")).toBeInTheDocument()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.queryByText("The AI Assistant couldn’t respond.")).toBeNull()
    expect(screen.getByRole("button", { name: "Send message" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull()
  })

  it("names the retried turn when stopping an in-flight retry", async () => {
    const retryTurn = deferred<TurnResponse>()
    const assistantTurn = vi.fn().mockReturnValue(retryTurn.promise)
    const cancelAssistantTurn = vi
      .fn()
      .mockResolvedValue({ turn_id: "turn-retry", status: "cancelled" })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockResolvedValue({
        active_turn: null,
        items: [
          askItem("what evidence should I check"),
          {
            kind: "assistant_failure",
            stream_position: 2,
            occurred_at: "2026-09-02T17:00:01Z",
            request_message_id: "msg-request",
            assistant_turn_id: "turn-failed",
            error_code: "assistant_turn_provider_unavailable",
            can_retry: true,
          },
        ],
      }),
      assistantTurn,
      cancelAssistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }))
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request", "turn-failed"))

    // Stop pressed before the retry's start lands: only the retried turn id lets
    // the server target the retry instead of the turn it replaces.
    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await waitFor(() =>
      expect(cancelAssistantTurn).toHaveBeenCalledWith("msg-request", "turn-failed"),
    )

    await act(async () =>
      retryTurn.resolve({ kind: "cancelled", outcome: "cancelled", turn_id: "turn-retry" }),
    )
  })

  it("sends the queued draft exactly once after the turn completes", async () => {
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi
      .fn()
      .mockReturnValueOnce(turn.promise)
      .mockResolvedValue({ kind: "assistant_message", message: persistedMessage("done", {}) })
    const postWorkspaceMessage = vi.fn().mockResolvedValue(persistedMessage("sent"))
    const api = workspaceApi({ assistantTurn, postWorkspaceMessage })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("first ask")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))

    send("queued ask")
    expect(postWorkspaceMessage).toHaveBeenCalledTimes(1)
    expect(screen.getByText("Queued")).toBeInTheDocument()

    await act(async () =>
      turn.resolve({ kind: "assistant_message", message: persistedMessage("first reply", {}), outcome: "completed" }),
    )

    await waitFor(() => expect(postWorkspaceMessage).toHaveBeenCalledTimes(2))
    expect(postWorkspaceMessage).toHaveBeenLastCalledWith("queued ask")
    expect(assistantTurn).toHaveBeenCalledTimes(2)
    expect(screen.queryByText("Queued")).toBeNull()
  })

  it("sends the queued draft after the turn is stopped", async () => {
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi
      .fn()
      .mockReturnValueOnce(turn.promise)
      .mockResolvedValue({ kind: "assistant_message", message: persistedMessage("done", {}) })
    const postWorkspaceMessage = vi.fn().mockResolvedValue(persistedMessage("sent"))
    const cancelAssistantTurn = vi.fn().mockResolvedValue({ turn_id: "turn-1", status: "cancelled" })
    const api = workspaceApi({ assistantTurn, postWorkspaceMessage, cancelAssistantTurn })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("first ask")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))
    send("queued ask")

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await waitFor(() => expect(cancelAssistantTurn).toHaveBeenCalledWith("msg-request"))
    await act(async () =>
      turn.resolve({ kind: "cancelled", outcome: "cancelled", turn_id: "turn-1" }),
    )

    await waitFor(() => expect(postWorkspaceMessage).toHaveBeenCalledTimes(2))
    expect(postWorkspaceMessage).toHaveBeenLastCalledWith("queued ask")
    expect(screen.queryByText("Queued")).toBeNull()
  })

  it("surfaces a failed stop instead of swallowing it", async () => {
    const turn = deferred<TurnResponse>()
    const cancel = deferred<{ turn_id: string; status: "cancelled" | "already_finished" }>()
    const assistantTurn = vi.fn().mockReturnValue(turn.promise)
    const cancelAssistantTurn = vi.fn().mockReturnValue(cancel.promise)
    const api = workspaceApi({ assistantTurn, cancelAssistantTurn })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("summarise the export")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))

    const stop = screen.getByRole("button", { name: "Stop" })
    fireEvent.click(stop)

    expect(stop).toBeDisabled()
    expect(stop).toHaveAttribute("aria-busy", "true")

    await act(async () => {
      cancel.reject(
        new CandidateApiError("No active assistant turn to stop.", 409, "assistant_turn_not_active"),
      )
      await cancel.promise.catch(() => {})
    })

    expect(screen.getByText("No active assistant turn to stop.")).toBeInTheDocument()
    // The control comes back so the candidate can try again.
    const restored = screen.getByRole("button", { name: "Stop" })
    expect(restored).not.toBeDisabled()
    expect(restored).toHaveAttribute("aria-busy", "false")

    await act(async () =>
      turn.resolve({ kind: "assistant_message", message: persistedMessage("reply", {}), outcome: "completed" }),
    )
  })

  it("shows the stop as running and blocks a repeat click until it settles", async () => {
    const turn = deferred<TurnResponse>()
    const cancel = deferred<{ turn_id: string; status: "cancelled" | "already_finished" }>()
    const assistantTurn = vi.fn().mockReturnValue(turn.promise)
    const cancelAssistantTurn = vi.fn().mockReturnValue(cancel.promise)
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      assistantTurn,
      cancelAssistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("summarise the export")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))

    const stop = screen.getByRole("button", { name: "Stop" })
    fireEvent.click(stop)

    expect(stop).toBeDisabled()
    expect(stop).toHaveAttribute("aria-busy", "true")
    fireEvent.click(stop)
    expect(cancelAssistantTurn).toHaveBeenCalledTimes(1)

    durable = { active_turn: null, items: [askItem("summarise the export"), ...stoppedItems()] }
    await act(async () => cancel.resolve({ turn_id: "turn-1", status: "cancelled" }))

    // The cancel's own refetch lands the durable stop; no poll wait needed.
    expect(await screen.findByText("Stopped")).toBeInTheDocument()

    await act(async () =>
      turn.resolve({ kind: "cancelled", outcome: "cancelled", turn_id: "turn-1" }),
    )
  })

  it("stops a turn restored from active_turn and renders the durable Stopped line", async () => {
    vi.useFakeTimers()
    const startedAt = "2026-09-02T00:00:00.000Z"
    vi.setSystemTime(new Date(Date.parse(startedAt) + 10_000))
    let durable = {
      items: [askItem("restored ask", "req-1")],
      active_turn: restoredTurn("req-1", startedAt),
    } as CandidateWorkspaceConversationResponse
    const cancelAssistantTurn = vi.fn().mockImplementation(async () => {
      durable = {
        items: [askItem("restored ask", "req-1"), ...stoppedItems("req-1")],
        active_turn: null,
      } as CandidateWorkspaceConversationResponse
      return { turn_id: "turn-1", status: "cancelled" as const }
    })
    const assistantTurn = vi.fn()
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      assistantTurn,
      cancelAssistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Thinking")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    // No local turn promise exists for a restored turn: the durable item is the
    // only thing that can render Stopped.
    expect(cancelAssistantTurn).toHaveBeenCalledWith("req-1")
    expect(assistantTurn).not.toHaveBeenCalled()
    expect(screen.getByText("Stopped")).toBeInTheDocument()
    expect(screen.queryByText("Thinking")).toBeNull()
    expect(screen.queryByText("The AI Assistant couldn’t respond.")).toBeNull()

    vi.useRealTimers()
  })

  it("names the retried turn when stopping a retry restored from active_turn", async () => {
    vi.useFakeTimers()
    const startedAt = "2026-09-02T00:00:00.000Z"
    vi.setSystemTime(new Date(Date.parse(startedAt) + 10_000))
    let durable = {
      items: [askItem("restored ask", "req-1")],
      active_turn: {
        request_message_id: "req-1", assistant_turn_id: "turn-retry",
        started_at: startedAt, progress: { steps: [] }, retry_of_assistant_turn_id: "turn-failed",
      },
    } as unknown as CandidateWorkspaceConversationResponse
    const cancelAssistantTurn = vi.fn().mockImplementation(async () => {
      durable = {
        items: [askItem("restored ask", "req-1"), ...stoppedItems("req-1")],
        active_turn: null,
      } as CandidateWorkspaceConversationResponse
      return { turn_id: "turn-retry", status: "cancelled" as const }
    })
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      assistantTurn: vi.fn(),
      cancelAssistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    expect(screen.getByText("Thinking")).toBeInTheDocument()

    // A reload leaves no client in-flight state, so the retried turn id can only
    // come from active_turn.
    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })

    expect(cancelAssistantTurn).toHaveBeenCalledWith("req-1", "turn-failed")
    expect(screen.getByText("Stopped")).toBeInTheDocument()

    vi.useRealTimers()
  })

  it("drains the queued draft when a turn restored from active_turn goes idle", async () => {
    vi.useFakeTimers()
    const startedAt = "2026-09-02T00:00:00.000Z"
    vi.setSystemTime(new Date(Date.parse(startedAt) + 10_000))
    let durable = {
      items: [askItem("restored ask", "req-1")],
      active_turn: restoredTurn("req-1", startedAt),
    } as CandidateWorkspaceConversationResponse
    const postWorkspaceMessage = vi.fn().mockResolvedValue(persistedMessage("sent"))
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10)
    })
    send("queued ask")
    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(postWorkspaceMessage).not.toHaveBeenCalled()

    // The poll clears active_turn — there is no local promise to drain the queue.
    durable = {
      items: [askItem("restored ask", "req-1")],
      active_turn: null,
    } as CandidateWorkspaceConversationResponse
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })

    expect(postWorkspaceMessage).toHaveBeenCalledTimes(1)
    expect(postWorkspaceMessage).toHaveBeenCalledWith("queued ask")
    expect(screen.queryByText("Queued")).toBeNull()

    vi.useRealTimers()
  })

  it("sends the queued draft with the message state that is current at flush time", async () => {
    const turn = deferred<TurnResponse>()
    const assistantTurn = vi
      .fn()
      .mockReturnValueOnce(turn.promise)
      .mockResolvedValue({ kind: "assistant_message", message: persistedMessage("done", {}) })
    const postWorkspaceMessage = vi
      .fn()
      .mockResolvedValueOnce(persistedMessage("sent"))
      .mockResolvedValue({ ...persistedMessage("sent"), message_id: "msg-queued", seq: 3 })
    const question = assistantQuestionMessage()
    let durable: CandidateWorkspaceConversationResponse = { active_turn: null, items: [] }
    const api = workspaceApi({
      getWorkspaceConversation: vi.fn().mockImplementation(async () => durable),
      assistantTurn,
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />)

    send("first ask")
    await waitFor(() => expect(assistantTurn).toHaveBeenCalledWith("msg-request"))

    // Queued before the turn ends, so nothing about the answer state is knowable
    // yet — the payload has to be built from what the candidate sees at flush.
    send("queued ask")
    expect(screen.getByText("Queued")).toBeInTheDocument()

    durable = {
      active_turn: null,
      items: [
        askItem("first ask"),
        {
          kind: "message",
          stream_position: 2,
          occurred_at: question.created_at,
          message: question,
        },
      ],
    }
    await act(async () =>
      turn.resolve({ kind: "assistant_message", message: persistedMessage("first reply", {}), outcome: "completed" }),
    )

    // The turn ended by asking a free-text question, so the drained draft is
    // that question's answer — a closure frozen at the keystroke could not know.
    await waitFor(() => expect(postWorkspaceMessage).toHaveBeenCalledTimes(2))
    expect(postWorkspaceMessage).toHaveBeenLastCalledWith("queued ask", {
      interaction_type: "question_answer",
      question_message_id: "msg-question",
      selected_option_id: null,
      free_text: "queued ask",
    })
    // The drain is visible, not just a mock call: the pill clears and the
    // queued body joins the thread as the candidate's own message.
    expect(screen.queryByText("Queued")).toBeNull()
    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")
    expect(thread).not.toBeNull()
    expect(within(thread!).getByText("queued ask")).toBeInTheDocument()
  })
})
