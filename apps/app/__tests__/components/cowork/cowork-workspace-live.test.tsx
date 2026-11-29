/**
 * Live PRO Intake behaviors on the Cowork Workspace surface (WS2 finding 2/3/4
 * frontend half): the AI Assistant turn round-trip through the workspace endpoint,
 * its deterministic job-running state, and the deliverable Submit
 * control with its job-running state. The dev-preview fixture surface (no
 * `onSubmit`, no `assistantTurn`) is exercised by cowork-workspace.test.tsx and
 * is intentionally left untouched by these props.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { served } from "@/__tests__/factories/cowork-workspace"
import { backendApi, deferred, liveSession } from "@/__tests__/factories/cowork-workspace-live"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { COMPOSER_STEP_TEXT } from "@/components/candidate/cowork/cowork-tour"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import { buildCoworkSnapshotFromSession } from "@/lib/aiw/cowork-session"
import type {
  CandidateSession,
  CandidateWorkspaceArtifact,
  CandidateWorkspaceChangeSet,
  CandidateWorkspaceMessage,
} from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})


function readyBackendApi(overrides: Partial<CoworkWorkspaceApi> = {}): CoworkWorkspaceApi {
  return backendApi({
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: "art-summary",
          selected_artifact_title: "proposal_summary.json",
          eligible_artifact_ids: ["art-summary"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: "art-email",
          selected_artifact_title: "kickoff_email.md",
          eligible_artifact_ids: ["art-email"],
          linked_elsewhere: [],
        },
      ],
    }),
    ...overrides,
  })
}

function noDeliverableRowsBackendApi(overrides: Partial<CoworkWorkspaceApi> = {}): CoworkWorkspaceApi {
  return backendApi({
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [],
    }),
    ...overrides,
  })
}

function sessionMissingBrief(): CandidateSession {
  const session = liveSession()
  const policy = { ...(session.policy as Record<string, unknown>) }
  delete policy.cowork_brief
  return { ...session, policy: policy as CandidateSession["policy"] }
}

describe("Cowork Workspace — brief presence blocks the surface (WS10 B1)", () => {
  it("shows whole minutes remaining instead of an In progress badge", async () => {
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi()}
      />,
    )

    expect(await screen.findByText("28 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByText("In progress")).toBeNull()
  })

  it("blocks with an accessible error when the frozen brief is missing — not right-rail-only", async () => {
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(sessionMissingBrief())}
        sessionId="session-live"
        api={backendApi()}
      />,
    )
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Reload the page; if it keeps happening, contact your administrator.",
    )
    // The whole surface is blocked: no composer and no right rail behind the error.
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(screen.queryByText("Progress")).toBeNull()
  })

  it("blocks with an accessible error when the initial workspace load fails", async () => {
    const api = backendApi({
      listWorkspaceArtifacts: vi
        .fn()
        .mockRejectedValueOnce(new Error("network down"))
        .mockResolvedValue({ items: [] }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
      />,
    )
    // A non-CandidateApiError load failure collapses to the generic fallback
    // rather than leaking the raw error text into the blocked view.
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Workspace backend unavailable.",
    )
    // The full-surface blocking state carries its own marker — distinct from the
    // right rail's transient action-error alert (WS10 B4 review 1c).
    expect(await screen.findByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()

    fireEvent.click(screen.getByRole("button", { name: "Retry" }))

    expect(await screen.findByLabelText("Ask the AI Assistant")).toBeInTheDocument()
  })

  it("blocks with an accessible error when a workspace response is malformed (partial 200)", async () => {
    // A 200 whose body omits the rendered `items` field is a partial success; the
    // surface must block, not render an empty workspace (rule 6).
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({}),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
      />,
    )
    expect(await screen.findByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(await screen.findByRole("alert")).toBeInTheDocument()
    // The whole surface is blocked: no composer behind the error.
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
  })

  it("shows an explicit loading state while the workspace backend is loading", async () => {
    const api = backendApi({
      // Never resolves → the initial load stays pending (isLoading) so the
      // explicit status renders alongside the already-available brief.
      listWorkspaceArtifacts: vi.fn().mockReturnValue(new Promise(() => {})),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
      />,
    )
    expect(await screen.findByRole("status")).toHaveTextContent("Loading your workspace…")
    // Loading is non-blocking: the real brief and composer remain available.
    expect(screen.getByRole("heading", { name: /PRO Intake & Kickoff Email/ })).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
  })
})

describe("Cowork Workspace — live AI Assistant reply", () => {
  const snapshot = () => buildCoworkSnapshotFromSession(liveSession())

  it("persists the candidate turn and renders the assistant reply from the session endpoint", async () => {
    const api = backendApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "Who owns the kickoff?" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // The candidate turn is echoed and persisted to the WS8a thread.
    expect(screen.getByText("Who owns the kickoff?")).toBeInTheDocument()
    expect(api.postWorkspaceMessage).toHaveBeenCalledWith("Who owns the kickoff?")

    // The durable assistant turn starts only after the candidate message has an id.
    await waitFor(() => expect(api.assistantTurn).toHaveBeenCalledWith("msg-1"))
    expect(
      await screen.findByText(/the kickoff owner is the routing lead/),
    ).toBeInTheDocument()
  })

  it("removes an optimistic candidate turn when the message write fails", async () => {
    const getWorkspaceConversation = vi.fn().mockResolvedValue({ active_turn: null, items: [] })
    const assistantTurn = vi.fn()
    const api = backendApi({
      getWorkspaceConversation,
      postWorkspaceMessage: vi.fn().mockRejectedValue(new Error("Message could not be saved.")),
      assistantTurn,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "This message never reached the server" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // The optimistic bubble lives in the conversation thread; the failed text is
    // also returned to the composer, so bubble checks are scoped to the thread (a
    // controlled textarea renders its value as text content otherwise).
    const conversation = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    expect(within(conversation).getByText("This message never reached the server")).toBeInTheDocument()
    // A non-CandidateApiError write failure surfaces the candidate-safe strip,
    // never the raw thrown message.
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your message wasn't sent. Check your connection and try again.",
    )
    expect(screen.queryByText("Message could not be saved.")).toBeNull()
    await waitFor(() => {
      expect(within(conversation).queryByText("This message never reached the server")).toBeNull()
    })
    // The unsent text is recoverable in the composer.
    expect((screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement).value).toBe(
      "This message never reached the server",
    )
    expect(assistantTurn).not.toHaveBeenCalled()
  })

  it("shows a deterministic job-running state while the reply generates, never a spinner-only state", async () => {
    const assistantMessage: CandidateWorkspaceMessage = {
      message_id: "msg-assistant-pending",
      tenant_id: "tenant-a",
      session_id: "session-live",
      role: "assistant",
      body: "Here is the grounded summary draft.",
      metadata: { request_message_id: "msg-1" },
      seq: 2,
      created_by_actor: "ai_assistant",
      created_at: "2026-07-07T00:00:02Z",
    }
    const pending = deferred<{ kind: "assistant_message"; message: CandidateWorkspaceMessage }>()
    // The durable feed mirrors the backend: it starts empty, gains the candidate
    // request once postWorkspaceMessage persists it, and gains the reply once the
    // turn completes.
    const candidateMessage: CandidateWorkspaceMessage = {
      message_id: "msg-1",
      tenant_id: "tenant-a",
      session_id: "session-live",
      role: "candidate",
      body: "Draft the summary",
      metadata: {},
      seq: 1,
      created_by_actor: "candidate",
      created_at: "2026-07-07T00:00:01Z",
    }
    let candidatePublished = false
    let replyPublished = false
    const api = backendApi({
      assistantTurn: vi.fn().mockReturnValue(pending.promise),
      postWorkspaceMessage: vi.fn().mockImplementation(async () => {
        candidatePublished = true
        return candidateMessage
      }),
      getWorkspaceConversation: vi.fn().mockImplementation(async () => ({
        active_turn: null,
        items: [
          ...(candidatePublished
            ? [{ kind: "message", stream_position: 1, occurred_at: candidateMessage.created_at, message: candidateMessage }]
            : []),
          ...(replyPublished
            ? [{ kind: "message", stream_position: 2, occurred_at: assistantMessage.created_at, message: assistantMessage }]
            : []),
        ],
      })),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "Draft the summary" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // Deterministic label (DESIGN §8: no "AI is thinking…" animated dots).
    const respondingRow = await screen.findByText("Thinking")
    // Static indicator only — no animated pulse in the responding row (DESIGN.md §8).
    expect(respondingRow.querySelector(".cowork-step-pulse")).toBeNull()

    replyPublished = true
    pending.resolve({ kind: "assistant_message", message: assistantMessage })

    await waitFor(() => expect(screen.queryByText("Thinking")).toBeNull())
  })

  it("keeps candidate turns and assistant replies interleaved across two turns", async () => {
    const threadItems: CandidateWorkspaceMessage[] = []
    let seq = 0
    let replyCount = 0
    const persistedRow = (role: string, body: string, actor: string): CandidateWorkspaceMessage => {
      seq += 1
      return {
        message_id: `msg-${seq}`,
        tenant_id: "tenant-a",
        session_id: "session-live",
        role,
        body,
        metadata: {},
        seq,
        created_by_actor: actor,
        created_at: `2026-07-07T00:00:0${seq}Z`,
      }
    }
    const api = backendApi({
      listWorkspaceMessages: vi.fn().mockImplementation(async () => ({ items: [...threadItems] })),
      postWorkspaceMessage: vi.fn().mockImplementation(async (body: string) => {
        const message = persistedRow("candidate", body, "candidate")
        threadItems.push(message)
        return message
      }),
      assistantTurn: vi.fn().mockImplementation(async () => {
        replyCount += 1
        const message = persistedRow("assistant", `Reply ${replyCount === 1 ? "one" : "two"}.`, "ai_assistant")
        threadItems.push(message)
        return { kind: "assistant_message" as const, message }
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement

    fireEvent.change(input, { target: { value: "Question one" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await screen.findByText("Reply one.")

    fireEvent.change(input, { target: { value: "Question two" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await screen.findByText("Reply two.")

    const order = ["Question one", "Reply one.", "Question two", "Reply two."].map((text) =>
      screen.getByText(text),
    )
    // Each turn precedes the next in DOM order (Node.DOCUMENT_POSITION_FOLLOWING = 4).
    for (let i = 0; i < order.length - 1; i += 1) {
      expect(order[i].compareDocumentPosition(order[i + 1])).toBe(4)
    }
  })

  it("renders ONE reply once the poll returns the persisted assistant row (backend persists replies)", async () => {
    // The session assistant endpoint ALSO persists the reply into the WS8a
    // thread; the local echo must reconcile with the persisted row instead of
    // rendering the reply twice.
    const threadItems: CandidateWorkspaceMessage[] = []
    let seq = 0
    let replyCount = 0
    const persistedRow = (role: string, body: string, actor: string): CandidateWorkspaceMessage => {
      seq += 1
      return {
        message_id: `msg-${seq}`,
        tenant_id: "tenant-a",
        session_id: "session-live",
        role,
        body,
        metadata: {},
        seq,
        created_by_actor: actor,
        created_at: `2026-07-07T00:00:0${seq}Z`,
      }
    }
    const api = backendApi({
      listWorkspaceMessages: vi.fn().mockImplementation(async () => ({ items: [...threadItems] })),
      postWorkspaceMessage: vi.fn().mockImplementation(async (body: string) => {
        const row = persistedRow("candidate", body, "candidate")
        threadItems.push(row)
        return row
      }),
      assistantTurn: vi.fn().mockImplementation(async () => {
        // Backend persists the reply into the same thread before responding.
        replyCount += 1
        const body = `Persisted reply ${replyCount}.`
        const message = persistedRow("assistant", body, "ai_assistant")
        threadItems.push(message)
        return { kind: "assistant_message" as const, message }
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement

    fireEvent.change(input, { target: { value: "First question" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await screen.findByText("Persisted reply 1.")

    // A later candidate turn triggers a refresh whose poll now includes the
    // persisted assistant row — each reply must still render exactly once.
    fireEvent.change(input, { target: { value: "Second question" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await screen.findByText("Persisted reply 2.")
    await screen.findByText("Second question")

    expect(screen.getAllByText("Persisted reply 1.")).toHaveLength(1)
    expect(screen.getAllByText("Persisted reply 2.")).toHaveLength(1)
    expect(screen.getAllByText("First question")).toHaveLength(1)
    expect(screen.getAllByText("Second question")).toHaveLength(1)
  })
})

describe("Cowork Workspace — deliverable submit", () => {
  const snapshot = () => buildCoworkSnapshotFromSession(liveSession())

  it("links an eligible output to a deliverable slot through the dialog, then changes it", async () => {
    let selectedArtifactId: string | null = null
    const selectedTitle = () =>
      selectedArtifactId === "art-summary"
        ? "proposal_summary.json"
        : selectedArtifactId === "art-summary-2"
          ? "proposal_summary-revised.json"
          : null
    const getWorkspaceProgress = vi.fn().mockImplementation(async () => ({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: selectedArtifactId,
          selected_artifact_title: selectedTitle(),
          eligible_artifact_ids: ["art-summary", "art-summary-2"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: ["art-email"],
          linked_elsewhere: [],
        },
      ],
    }))
    const selectWorkspaceDeliverable = vi.fn().mockImplementation(async (
      _deliverableKey: string,
      artifactId: string | null,
    ) => {
      selectedArtifactId = artifactId
      return (await getWorkspaceProgress()).deliverables[0]
    })
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(proposalArtifact("2026-07-07T18:00:00Z"))
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [
          proposalArtifact("2026-07-07T18:00:00Z"),
          {
            ...proposalArtifact("2026-07-07T18:01:00Z"),
            artifact_id: "art-summary-2",
            title: "proposal_summary-revised.json",
          },
        ],
      }),
      getWorkspaceArtifact,
      getWorkspaceProgress,
      selectWorkspaceDeliverable,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    // The live payload settles first (eligible ids + outputs both arrive on it).
    await screen.findByText("28 minutes remaining")

    // Open the slot's linking dialog — it lists only the eligible outputs.
    fireEvent.click(screen.getByRole("button", { name: "Link an artifact to Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    expect(await within(dialog).findByRole("radio", { name: "proposal_summary.json" })).toBeInTheDocument()
    expect(within(dialog).getByRole("radio", { name: "proposal_summary-revised.json" })).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))

    await waitFor(() => expect(selectWorkspaceDeliverable).toHaveBeenCalledWith("proposal_summary", "art-summary"))
    // The slot reflects the link (and no preview was opened).
    expect(
      await screen.findByRole("button", { name: "Change the artifact for Proposal summary" }),
    ).toBeInTheDocument()
    expect(getWorkspaceArtifact).not.toHaveBeenCalled()

    // Re-opening pre-selects the current link and lets the candidate change it.
    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Proposal summary" }))
    const reopened = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    expect(await within(reopened).findByRole("radio", { name: "proposal_summary.json" })).toBeChecked()
    fireEvent.click(within(reopened).getByRole("radio", { name: "proposal_summary-revised.json" }))
    fireEvent.click(within(reopened).getByRole("button", { name: "Link" }))

    await waitFor(() =>
      expect(selectWorkspaceDeliverable).toHaveBeenLastCalledWith("proposal_summary", "art-summary-2"),
    )
    expect(getWorkspaceArtifact).not.toHaveBeenCalled()
  })

  it("lists only the eligible outputs in the linking dialog, not source files", async () => {
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [
          proposalArtifact("2026-07-07T18:00:00Z"),
          {
            ...proposalArtifact("2026-07-07T18:00:00Z"),
            artifact_id: "art-brief",
            artifact_type: "pdf",
            title: "brief.pdf",
            status: "source",
          },
        ],
      }),
      selectWorkspaceDeliverable: vi.fn(),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    await screen.findByText("28 minutes remaining")
    fireEvent.click(screen.getByRole("button", { name: "Link an artifact to Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })

    expect(await within(dialog).findByRole("radio", { name: "proposal_summary.json" })).toBeInTheDocument()
    expect(within(dialog).getAllByRole("radio")).toHaveLength(1)
    expect(within(dialog).queryByRole("radio", { name: "brief.pdf" })).toBeNull()
  })

  it("keeps the prior selection unchanged and announces a failed selection save", async () => {
    const pending = deferred<never>()
    const selectWorkspaceDeliverable = vi.fn().mockReturnValue(pending.promise)
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [proposalArtifact("2026-07-07T18:00:00Z")],
      }),
      selectWorkspaceDeliverable,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    await screen.findByText("28 minutes remaining")
    fireEvent.click(screen.getByRole("button", { name: "Link an artifact to Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))

    expect(await screen.findByText("Saving deliverable…")).toBeInTheDocument()
    await act(async () => pending.reject(new Error("Selection could not be saved.")))
    // A non-CandidateApiError selection failure maps to the generic fallback,
    // never the raw thrown message.
    expect(await screen.findByRole("alert")).toHaveTextContent("Workspace backend is unavailable.")
    expect(screen.queryByText("Selection could not be saved.")).toBeNull()
    // The slot stays unlinked.
    expect(screen.getByRole("button", { name: "Link an artifact to Proposal summary" })).toBeInTheDocument()
  })

  const summaryAndEmailOutputs = () => [
    proposalArtifact("2026-07-07T18:00:00Z"),
    {
      ...proposalArtifact("2026-07-07T18:01:00Z"),
      artifact_id: "art-summary-2",
      title: "proposal_summary-revised.json",
    },
    {
      ...proposalArtifact("2026-07-07T18:02:00Z"),
      artifact_id: "art-email",
      artifact_type: "md",
      title: "outputs/kickoff_email.md",
    },
  ]

  it("lists a file another deliverable holds as a disabled row that names the slot", async () => {
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: summaryAndEmailOutputs() }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({
        steps: [],
        time_remaining_minutes: 28,
        timebox_deadline_at: null,
        deliverables: [
          {
            key: "proposal_summary",
            label: "Proposal summary",
            selected_artifact_id: "art-summary",
            selected_artifact_title: "proposal_summary.json",
            eligible_artifact_ids: ["art-summary", "art-summary-2"],
            linked_elsewhere: [{ artifact_id: "art-email", deliverable_key: "kickoff_email" }],
          },
          {
            key: "kickoff_email",
            label: "Kickoff email",
            selected_artifact_id: "art-email",
            selected_artifact_title: "outputs/kickoff_email.md",
            eligible_artifact_ids: ["art-email"],
            linked_elsewhere: [],
          },
        ],
      }),
      selectWorkspaceDeliverable: vi.fn(),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    await screen.findByText("28 minutes remaining")
    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })

    const held = await within(dialog).findByRole("radio", { name: /kickoff_email\.md/ })
    expect(held).toHaveAttribute("data-disabled")
    expect(within(dialog).getByText("Linked to Kickoff email")).toBeInTheDocument()
    expect(within(dialog).getByRole("radio", { name: "proposal_summary-revised.json" })).not.toHaveAttribute("data-disabled")
  })

  it("explains a refused link and re-reads the deliverables", async () => {
    const selectWorkspaceDeliverable = vi.fn().mockRejectedValue(
      new CandidateApiError(
        "The workspace request could not be completed.",
        409,
        "candidate_workspace_deliverable_artifact_ineligible",
      ),
    )
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [proposalArtifact("2026-07-07T18:00:00Z")],
      }),
      selectWorkspaceDeliverable,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    await screen.findByText("28 minutes remaining")
    const progressReadsBefore = vi.mocked(api.getWorkspaceProgress).mock.calls.length
    fireEvent.click(screen.getByRole("button", { name: "Link an artifact to Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This file is already linked to another deliverable.",
    )
    expect(screen.queryByText("The workspace request could not be completed.")).toBeNull()
    await waitFor(() =>
      expect(vi.mocked(api.getWorkspaceProgress).mock.calls.length).toBeGreaterThan(progressReadsBefore),
    )
  })

  it("shows the newly linked file in the Proposal summary slot after a relink", async () => {
    let selectedArtifactId = "art-summary"
    const getWorkspaceProgress = vi.fn().mockImplementation(async () => ({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: selectedArtifactId,
          selected_artifact_title: selectedArtifactId === "art-summary"
            ? "proposal_summary.json"
            : "proposal_summary-revised.json",
          eligible_artifact_ids: ["art-summary", "art-summary-2"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: ["art-email"],
          linked_elsewhere: [],
        },
      ],
    }))
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: summaryAndEmailOutputs() }),
      getWorkspaceProgress,
      selectWorkspaceDeliverable: vi.fn().mockImplementation(async (_key: string, artifactId: string) => {
        selectedArtifactId = artifactId
        return (await getWorkspaceProgress()).deliverables[0]
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    const slot = () => screen.getByRole("button", { name: "Change the artifact for Proposal summary" })
    await waitFor(() => expect(within(slot()).getByText("proposal_summary.json")).toBeInTheDocument())

    fireEvent.click(slot())
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary-revised.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))

    await waitFor(() => expect(within(slot()).getByText("proposal_summary-revised.json")).toBeInTheDocument())
    expect(within(slot()).queryByText("proposal_summary.json")).toBeNull()
  })

  // Submit with an unlinked deliverable opens the SAME linking dialog on the
  // first unlinked slot; confirming there links it and submits (owner design B).
  it("links both unlinked slots from Submit and sends one submit only after the last link", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    const firstLink = deferred<void>()
    const selected: Record<string, string | null> = { proposal_summary: null, kickoff_email: null }
    const api = linkingBackendApi(selected, {
      selectWorkspaceDeliverable: vi.fn().mockImplementation(async (key: string, artifactId: string | null) => {
        if (key === "proposal_summary") await firstLink.promise
        selected[key] = artifactId
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)

    const first = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    expect(screen.queryByRole("alertdialog")).toBeNull()
    fireEvent.click(await within(first).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(first).getByRole("button", { name: "Link" }))

    // In flight, a link step keeps its label: it does not submit.
    expect(within(first).getByRole("button", { name: /Link$/ })).toBeDisabled()
    expect(within(first).queryByText("Submitting…")).toBeNull()
    await act(async () => {
      firstLink.resolve()
    })

    const second = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Kickoff email",
    })
    expect(api.selectWorkspaceDeliverable).toHaveBeenCalledWith("proposal_summary", "art-summary")
    expect(onSubmit).not.toHaveBeenCalled()
    fireEvent.click(await within(second).findByRole("radio", { name: "kickoff_email.md" }))
    fireEvent.click(within(second).getByRole("button", { name: "Submit" }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(api.selectWorkspaceDeliverable).toHaveBeenLastCalledWith("kickoff_email", "art-email")
    expect(await screen.findByText("Submitted")).toBeInTheDocument()
  })

  // One shared selection lock: while a link (direct slot OR fallback) is in
  // flight, every slot and Submit are inert, so a slow link cannot race a second
  // link-and-submit chain against stale deliverable state.
  it("locks every slot and Submit while a deliverable link is in flight", async () => {
    const linkPending = deferred<never>()
    const onSubmit = vi.fn()
    const selectWorkspaceDeliverable = vi.fn().mockReturnValue(linkPending.promise)
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [
          proposalArtifact("2026-07-07T18:00:00Z"),
          {
            ...proposalArtifact("2026-07-07T18:00:00Z"),
            artifact_id: "art-email",
            artifact_type: "md",
            title: "kickoff_email.md",
          },
        ],
      }),
      selectWorkspaceDeliverable,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    await screen.findByText("28 minutes remaining")
    // Link the first slot; its request never resolves, so the lock stays held.
    fireEvent.click(screen.getByRole("button", { name: "Link an artifact to Proposal summary" }))
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))
    await waitFor(() => expect(selectWorkspaceDeliverable).toHaveBeenCalledTimes(1))

    // Both slots and Submit are inert until the in-flight link settles.
    await waitFor(() => expect(screen.getByRole("button", { name: /^submit$/i })).toBeDisabled())
    expect(screen.getByRole("button", { name: "Link an artifact to Proposal summary" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Link an artifact to Kickoff email" })).toBeDisabled()

    // The slot's dialog stays mounted for its exit transition (one animation
    // frame), so let it go before checking that Submit opens none.
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Select the artifact to submit as your Proposal summary" }),
      ).toBeNull(),
    )

    // A Submit click while locked opens no fallback dialog and never submits.
    fireEvent.click(screen.getByRole("button", { name: /^submit$/i }))
    expect(
      screen.queryByRole("dialog", { name: "Select the artifact to submit as your Proposal summary" }),
    ).toBeNull()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it("shows the workspace error, not the old slot, when the re-read after a link fails", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    const api = linkingBackendApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))

    // The link lands; the re-read fails in transit and the query retries it twice.
    vi.mocked(api.getWorkspaceProgress).mockRejectedValue(new TypeError("Failed to fetch"))
    vi.useFakeTimers()
    try {
      fireEvent.click(within(dialog).getByRole("button", { name: "Link" }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(9_000)
      })
    } finally {
      vi.useRealTimers()
    }

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Workspace backend is unavailable.")
    expect(document.body).not.toHaveTextContent("Failed to fetch")
    expect(api.selectWorkspaceDeliverable).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it("keeps a running Submit button while the final submit is pending after the last link", async () => {
    const pending = deferred<{ ok: boolean }>()
    const onSubmit = vi.fn().mockReturnValue(pending.promise)
    const api = linkingBackendApi({ proposal_summary: null, kickoff_email: "art-email" })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Submit" }))

    // Every slot is linked, so the linking dialog goes while the submit runs.
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    const running = screen.getByRole("button", { name: "Submitting…" })
    expect(running).toBeDisabled()
    expect(running).toHaveAttribute("aria-busy", "true")

    await act(async () => {
      pending.resolve({ ok: true })
    })
    expect(await screen.findByText("Submitted")).toBeInTheDocument()
  })

  it("cancels or escapes the Submit fallback without submitting, before or after a link", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    const api = linkingBackendApi()
    const selectWorkspaceDeliverable = vi.mocked(api.selectWorkspaceDeliverable!)
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())

    // Cancel closes the fallback dialog.
    fireEvent.click(submit)
    const cancelDialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(within(cancelDialog).getByRole("button", { name: "Cancel" }))
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Select the artifact to submit as your Proposal summary" }),
      ).toBeNull(),
    )

    // Re-open, then Escape closes it.
    fireEvent.click(submit)
    await screen.findByRole("dialog", { name: "Select the artifact to submit as your Proposal summary" })
    fireEvent.keyDown(document, { key: "Escape" })
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Select the artifact to submit as your Proposal summary" }),
      ).toBeNull(),
    )

    // Neither path linked nor submitted.
    expect(selectWorkspaceDeliverable).not.toHaveBeenCalled()
    expect(onSubmit).not.toHaveBeenCalled()

    // Cancel on the next slot's dialog after a link submits nothing.
    fireEvent.click(submit)
    const first = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(first).findByRole("radio", { name: "proposal_summary.json" }))
    fireEvent.click(within(first).getByRole("button", { name: "Link" }))
    const second = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Kickoff email",
    })
    fireEvent.click(within(second).getByRole("button", { name: "Cancel" }))
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Select the artifact to submit as your Kickoff email" }),
      ).toBeNull(),
    )
    expect(selectWorkspaceDeliverable).toHaveBeenCalledTimes(1)
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it("ignores a rapid second fallback confirm while the link is in flight (one link, one submit)", async () => {
    const linkPending = deferred<void>()
    const selected: Record<string, string | null> = { proposal_summary: null, kickoff_email: "art-email" }
    const selectWorkspaceDeliverable = vi.fn().mockImplementation(async (key: string, artifactId: string | null) => {
      await linkPending.promise
      selected[key] = artifactId
    })
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    const api = linkingBackendApi(selected, { selectWorkspaceDeliverable })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const dialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(dialog).findByRole("radio", { name: "proposal_summary.json" }))
    const confirm = within(dialog).getByRole("button", { name: "Submit" })
    fireEvent.click(confirm)
    fireEvent.click(confirm) // rapid double-confirm

    // Exactly one link fired; submit waits for the in-flight link.
    await waitFor(() => expect(selectWorkspaceDeliverable).toHaveBeenCalledTimes(1))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(within(dialog).getByText("Submitting…")).toBeInTheDocument()

    // Resolving the link runs exactly one submit.
    await act(async () => {
      linkPending.resolve()
    })
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(selectWorkspaceDeliverable).toHaveBeenCalledTimes(1)
  })

  it("shows the request-failed sentence, never the raw code, when a file changes during the submit", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: false, error: "workspace_revision_changed_during_submit" })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={readyBackendApi()} onSubmit={onSubmit} />,
    )

    const submit = screen.getByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const confirm = screen.getByRole("alertdialog", { name: "Submit your deliverables?" })
    fireEvent.click(within(confirm).getByRole("button", { name: "Submit now" }))

    expect(await within(confirm).findByRole("alert")).toHaveTextContent("The workspace request could not be completed.")
    expect(document.body).not.toHaveTextContent("workspace_revision_changed_during_submit")
    // A second click submits again.
    fireEvent.click(within(confirm).getByRole("button", { name: "Submit now" }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2))
  })

  it("reopens the linking dialog with no raw error when the server finds an unlinked slot", async () => {
    const selected: Record<string, string | null> = { proposal_summary: "art-summary", kickoff_email: "art-email" }
    const onSubmit = vi.fn().mockImplementation(async () => {
      // The server's slots changed before this submit arrived.
      selected.kickoff_email = null
      return { ok: false, error: "candidate_workspace_deliverable_unlinked" }
    })
    const api = linkingBackendApi(selected)
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))

    await screen.findByRole("dialog", { name: "Select the artifact to submit as your Kickoff email" })
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole("alert")).toBeNull()
    expect(document.body).not.toHaveTextContent("candidate_workspace_deliverable_unlinked")
  })

  it("shows the refused-link sentence and re-reads the slots when the server finds two slots on one file", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: false, error: "candidate_workspace_deliverable_duplicate" })
    const api = linkingBackendApi({ proposal_summary: "art-summary", kickoff_email: "art-email" })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const progressReadsBefore = vi.mocked(api.getWorkspaceProgress).mock.calls.length
    fireEvent.click(screen.getByRole("button", { name: "Submit now" }))

    const confirm = screen.getByRole("alertdialog", { name: "Submit your deliverables?" })
    expect(await within(confirm).findByRole("alert")).toHaveTextContent(
      "This file is already linked to another deliverable.",
    )
    expect(document.body).not.toHaveTextContent("candidate_workspace_deliverable_duplicate")
    expect(vi.mocked(api.getWorkspaceProgress).mock.calls.length).toBeGreaterThan(progressReadsBefore)
  })

  it("shows the workspace error in the confirmation when the re-read after a refusal fails", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: false, error: "candidate_workspace_deliverable_unlinked" })
    const api = linkingBackendApi({ proposal_summary: "art-summary", kickoff_email: "art-email" })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    const confirm = screen.getByRole("alertdialog", { name: "Submit your deliverables?" })

    // The re-read fails in transit; the query retries it twice at the poll cadence.
    vi.mocked(api.getWorkspaceProgress).mockRejectedValue(new TypeError("Failed to fetch"))
    vi.useFakeTimers()
    try {
      fireEvent.click(within(confirm).getByRole("button", { name: "Submit now" }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(9_000)
      })
    } finally {
      vi.useRealTimers()
    }

    expect(await within(confirm).findByRole("alert")).toHaveTextContent("Workspace backend is unavailable.")
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(document.body).not.toHaveTextContent("candidate_workspace_deliverable_unlinked")
  })

  it("clears a stale submit rejection after the candidate relinks a deliverable", async () => {
    let selectedSummaryId = "art-summary"
    const getWorkspaceProgress = vi.fn().mockImplementation(async () => ({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: selectedSummaryId,
          selected_artifact_title:
            selectedSummaryId === "art-summary" ? "proposal_summary.json" : "proposal_summary-revised.json",
          eligible_artifact_ids: ["art-summary", "art-summary-2"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: "art-email",
          selected_artifact_title: "kickoff_email.md",
          eligible_artifact_ids: ["art-email"],
          linked_elsewhere: [],
        },
      ],
    }))
    const selectWorkspaceDeliverable = vi.fn().mockImplementation(async (
      _key: string,
      artifactId: string | null,
    ) => {
      selectedSummaryId = artifactId ?? ""
      return (await getWorkspaceProgress()).deliverables[0]
    })
    const onSubmit = vi.fn().mockResolvedValue({
      ok: false,
      error: "Submission conflict.",
    })
    const api = readyBackendApi({
      getWorkspaceProgress,
      selectWorkspaceDeliverable,
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [
          proposalArtifact("2026-07-07T18:00:00Z"),
          {
            ...proposalArtifact("2026-07-07T18:01:00Z"),
            artifact_id: "art-summary-2",
            title: "proposal_summary-revised.json",
          },
          {
            ...proposalArtifact("2026-07-07T18:02:00Z"),
            artifact_id: "art-email",
            title: "kickoff_email.md",
          },
        ],
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} onSubmit={onSubmit} />)

    await screen.findByRole("button", { name: "Change the artifact for Proposal summary" })
    const submit = screen.getByRole("button", { name: /^submit$/i })
    fireEvent.click(submit)
    fireEvent.click(screen.getByRole("button", { name: "Submit now" }))
    expect(await screen.findByText("Submission conflict.")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Keep working" }))

    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Proposal summary" }))
    const linkDialog = await screen.findByRole("dialog", {
      name: "Select the artifact to submit as your Proposal summary",
    })
    fireEvent.click(await within(linkDialog).findByRole("radio", { name: "proposal_summary-revised.json" }))
    fireEvent.click(within(linkDialog).getByRole("button", { name: "Link" }))
    await waitFor(() =>
      expect(selectWorkspaceDeliverable).toHaveBeenCalledWith("proposal_summary", "art-summary-2"),
    )

    fireEvent.click(screen.getByRole("button", { name: /^submit$/i }))
    const reopened = await screen.findByRole("alertdialog", { name: "Submit your deliverables?" })
    expect(within(reopened).queryByText("Submission conflict.")).toBeNull()
  })

  it("blocks a progress projection that omits the frozen deliverable rows", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={snapshot()}
        sessionId="session-live"
        api={noDeliverableRowsBackendApi()}
        onSubmit={onSubmit}
      />,
    )

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Workspace deliverables do not match the task brief.",
    )
    expect(screen.queryByRole("button", { name: /^submit$/i })).toBeNull()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it("submits deliverables through onSubmit and shows a job-running state", async () => {
    const pending = deferred<{ ok: boolean; error?: string; redirectUrl?: string }>()
    const onSubmit = vi.fn().mockReturnValue(pending.promise)
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={readyBackendApi()} onSubmit={onSubmit} />,
    )

    const submit = screen.getByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)

    expect(screen.getByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
    const cancel = screen.getByRole("button", { name: "Keep working" })
    await waitFor(() => expect(cancel).toHaveFocus())
    fireEvent.click(screen.getByRole("button", { name: "Submit now" }))

    expect(onSubmit).toHaveBeenCalledTimes(1)
    const confirm = screen.getByRole("alertdialog", { name: "Submit your deliverables?" })
    expect(await within(confirm).findByText("Submitting…")).toBeInTheDocument()
    expect(cancel).toBeDisabled()
    fireEvent.keyDown(document, { key: "Escape" })
    expect(screen.getByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()

    pending.resolve({ ok: true })
    expect(await screen.findByText("Submitted")).toBeInTheDocument()
  })

  it("states the consequence of submitting once, not twice", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={readyBackendApi()} onSubmit={onSubmit} />,
    )

    const submit = screen.getByRole("button", { name: /^submit$/i })
    // D88 wording: the trigger reads "Submit", not "Submit deliverables".
    expect(submit).toHaveAccessibleName("Submit")
    expect(screen.queryByText("Submit deliverables")).toBeNull()
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)

    const dialog = screen.getByRole("alertdialog", { name: "Submit your deliverables?" })
    expect(dialog).toHaveTextContent("This sends your current deliverables for scoring.")
    expect(dialog).toHaveTextContent("Proposal summary")
    expect(dialog).toHaveTextContent("proposal_summary.json")
    expect(dialog).toHaveTextContent("Kickoff email")
    expect(dialog).toHaveTextContent("kickoff_email.md")
    expect(dialog).not.toHaveTextContent(/won.t be able to change/i)
  })

  it("cancels submission and restores focus to the trigger", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: true })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={readyBackendApi()} onSubmit={onSubmit} />,
    )

    const submit = screen.getByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    submit.focus()
    fireEvent.click(submit)
    const cancel = screen.getByRole("button", { name: "Keep working" })
    await waitFor(() => expect(cancel).toHaveFocus())
    fireEvent.click(cancel)

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(submit).toHaveFocus()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it("surfaces a submit failure instead of silently succeeding", async () => {
    const onSubmit = vi.fn().mockResolvedValue({ ok: false, error: "Submit failed (500)" })
    render(
      <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={readyBackendApi()} onSubmit={onSubmit} />,
    )

    const submit = screen.getByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    fireEvent.click(screen.getByRole("button", { name: "Submit now" }))
    expect(await screen.findByText("Submit failed (500)")).toBeInTheDocument()
    expect(screen.getByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Submit now" })).toBeEnabled()
  })
})

function pendingChangeSet(): CandidateWorkspaceChangeSet {
  return {
    changeset_id: "cs-pending-1",
    tenant_id: "tenant-a",
    session_id: "session-live",
    status: "pending",
    summary: "Add the sponsor deadline to proposal_summary.json",
    rationale: "The solicitation deadline is authoritative over the intake note.",
    operations: [
      {
        operation_type: "update_artifact",
        target_artifact_id: "art-summary",
        target_artifact_type: "json",
        base_revision_id: "rev-1",
        operation_payload: {},
        before_preview: '{"sponsor": "NSF"}',
        after_preview: '{"sponsor": "NSF", "deadline": "2026-09-01"}',
        summary: "Add the sponsor deadline to proposal_summary.json",
      },
    ],
    created_by_actor: "ai_assistant",
    supersedes_changeset_id: null,
    apply_error_code: null,
    created_at: "2026-07-07T18:05:00Z",
    decided_at: null,
    applied_at: null,
  }
}

function proposalArtifact(updatedAt: string): CandidateWorkspaceArtifact {
  return {
    artifact_id: "art-summary",
    tenant_id: "tenant-a",
    session_id: "session-live",
    artifact_type: "json",
    title: "proposal_summary.json",
    status: "active",
    latest_revision_id: "rev-1",
    latest_revision: null,
    created_by_actor: "ai_assistant",
    created_at: "2026-07-07T18:00:00Z",
    updated_at: updatedAt,
  } as CandidateWorkspaceArtifact
}

// Two-slot progress that follows each link, so one Submit can walk both slots.
function linkingBackendApi(
  selected: Record<string, string | null> = { proposal_summary: null, kickoff_email: null },
  overrides: Partial<CoworkWorkspaceApi> = {},
): CoworkWorkspaceApi {
  const titles: Record<string, string> = {
    "art-summary": "proposal_summary.json",
    "art-email": "kickoff_email.md",
  }
  const slot = (key: string, label: string, eligibleId: string) => {
    const selectedId = selected[key] ?? null
    return {
      key,
      label,
      selected_artifact_id: selectedId,
      selected_artifact_title: selectedId ? titles[selectedId] : null,
      eligible_artifact_ids: [eligibleId],
      linked_elsewhere: [],
    }
  }
  return backendApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({
      items: [
        proposalArtifact("2026-07-07T18:00:00Z"),
        {
          ...proposalArtifact("2026-07-07T18:00:00Z"),
          artifact_id: "art-email",
          artifact_type: "md",
          title: "kickoff_email.md",
        },
      ],
    }),
    getWorkspaceProgress: vi.fn().mockImplementation(async () => ({
      steps: [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        slot("proposal_summary", "Proposal summary", "art-summary"),
        slot("kickoff_email", "Kickoff email", "art-email"),
      ],
    })),
    selectWorkspaceDeliverable: vi.fn().mockImplementation(async (key: string, artifactId: string | null) => {
      selected[key] = artifactId
    }),
    ...overrides,
  })
}

const timeLabel = (iso: string) =>
  new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(iso))

describe("Cowork Workspace — AI changes (WS2 finding 3)", () => {
  const snapshot = () => buildCoworkSnapshotFromSession(liveSession())

  it("renders one generic Retry without exposing an assistant preparation code", async () => {
    const api = backendApi({
      assistantTurn: vi.fn().mockRejectedValue(
        new CandidateApiError(
          "assistant_changeset_json_required",
          409,
          "assistant_changeset_json_required",
        ),
      ),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-error-copy" api={api} />)

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Tighten the recommendation" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(await screen.findByText("The AI Assistant couldn’t respond.")).toBeInTheDocument()
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
    expect(screen.queryByText("assistant_changeset_json_required")).toBeNull()
  })

  it("refreshes artifacts and progress when a turn writes an edit, with no Apply step (S3)", async () => {
    let active: CandidateWorkspaceChangeSet | null = null
    let updatedAt = "2026-07-07T18:00:00Z"
    let applied = false
    const getWorkspaceProgress = vi.fn().mockImplementation(async () => ({
      steps: applied
        ? [
            {
              key: "cs-pending-1",
              label: pendingChangeSet().summary,
              state: "done",
              detail: null,
            },
          ]
        : [],
      time_remaining_minutes: 28,
      timebox_deadline_at: null,
      deliverables: [
        {
          key: "proposal_summary",
          label: "Proposal summary",
          selected_artifact_id: "art-summary",
          selected_artifact_title: "proposal_summary.json",
          eligible_artifact_ids: ["art-summary"],
          linked_elsewhere: [],
        },
        {
          key: "kickoff_email",
          label: "Kickoff email",
          selected_artifact_id: null,
          selected_artifact_title: null,
          eligible_artifact_ids: [],
          linked_elsewhere: [],
        },
      ],
    }))
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({
        items: [proposalArtifact(updatedAt)],
      })),
      getActiveChangeSet: vi.fn().mockImplementation(async () => ({ changeset: active })),
      getWorkspaceProgress,
      assistantTurn: vi.fn().mockImplementation(async () => {
        updatedAt = "2026-07-07T21:00:00Z"
        applied = true
        active = { ...pendingChangeSet(), status: "applied", applied_at: updatedAt }
        return { kind: "change_set" as const, changeset: active }
      }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot()} sessionId="session-live" api={api} />)

    expect(await screen.findByText(timeLabel("2026-07-07T18:00:00Z"))).toBeInTheDocument()
    expect(screen.queryByText("Progress")).toBeNull()

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Add the sponsor deadline to the summary" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(await screen.findByText(timeLabel("2026-07-07T21:00:00Z"))).toBeInTheDocument()
    expect(api.assistantTurn).toHaveBeenCalledWith("msg-1")
    expect(screen.queryByText(timeLabel("2026-07-07T18:00:00Z"))).toBeNull()
    expect(screen.getByText("Progress")).toBeInTheDocument()
    expect(screen.getByText("1 / 1")).toBeInTheDocument()
    expect(screen.getAllByText(pendingChangeSet().summary).length).toBeGreaterThan(0)
    expect(screen.queryByRole("button", { name: /^apply$/i })).toBeNull()
  })

})

describe("Cowork Workspace — attempt deadline (WS19 P-2/P-3)", () => {
  function timeExpiredError() {
    return new CandidateApiError(
      "The workspace request could not be completed.",
      409,
      "candidate_session_time_expired",
    )
  }

  const readyRows = [
    {
      key: "proposal_summary",
      label: "Proposal summary",
      selected_artifact_id: "art-summary",
      selected_artifact_title: "proposal_summary.json",
      eligible_artifact_ids: ["art-summary"],
      linked_elsewhere: [],
    },
    {
      key: "kickoff_email",
      label: "Kickoff email",
      selected_artifact_id: "art-email",
      selected_artifact_title: "kickoff_email.md",
      eligible_artifact_ids: ["art-email"],
      linked_elsewhere: [],
    },
  ]

  it("re-reads forward to the submitted footer (not a raw error) when a send hits the deadline", async () => {
    // Polls report time left (composer live) until the send crosses the deadline;
    // the re-read after the failed send reports the frozen session (time_remaining
    // 0), flipping to the footer.
    let expired = false
    const api = readyBackendApi({
      getWorkspaceProgress: vi.fn().mockImplementation(async () => ({
        steps: [],
        time_remaining_minutes: expired ? 0 : 28,
        timebox_deadline_at: null,
        deliverables: readyRows,
      })),
      postWorkspaceMessage: vi.fn().mockImplementation(async () => {
        expired = true
        throw timeExpiredError()
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={vi.fn()}
      />,
    )

    const input = await screen.findByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "One more question" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // The candidate lands on the submitted footer's feedback link, with no raw
    // error toast and the optimistic (never-persisted) message dropped.
    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-live/feedback",
    )
    expect(screen.queryByRole("alert")).toBeNull()
    await waitFor(() => expect(screen.queryByText("One more question")).toBeNull())
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
  })

  it("transitions to the submitted footer when the poll finds the attempt over", async () => {
    const api = readyBackendApi({
      getWorkspaceProgress: vi.fn().mockResolvedValue({
        steps: [],
        time_remaining_minutes: 0,
        timebox_deadline_at: null,
        deliverables: readyRows,
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={vi.fn()}
      />,
    )

    // The over-deadline poll flips the surface read-only: the submitted footer's
    // feedback link replaces the composer and Submit control.
    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-live/feedback",
    )
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(screen.queryByRole("button", { name: /^submit$/i })).toBeNull()
  })

  it("flips forward on a deadline send even when the follow-up re-read fails", async () => {
    // The terminal flag, not the re-read, drives the flip: the re-read rejects but
    // the surface still becomes the read-only submitted footer (never the blocked
    // load-error screen), with no raw error.
    let expired = false
    const api = readyBackendApi({
      getWorkspaceProgress: vi.fn().mockImplementation(async () => {
        if (expired) throw new Error("progress re-read failed")
        return { steps: [], time_remaining_minutes: 28, timebox_deadline_at: null, deliverables: readyRows }
      }),
      postWorkspaceMessage: vi.fn().mockImplementation(async () => {
        expired = true
        throw timeExpiredError()
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={vi.fn()}
      />,
    )

    const input = await screen.findByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "One more question" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-live/feedback",
    )
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
  })

  it("flips forward on a deadline submit even when the follow-up re-read fails", async () => {
    let expired = false
    const onSubmit = vi.fn().mockImplementation(async () => {
      expired = true
      return { ok: false, error: "candidate_session_time_expired" }
    })
    const api = readyBackendApi({
      getWorkspaceProgress: vi.fn().mockImplementation(async () => {
        if (expired) throw new Error("progress re-read failed")
        return { steps: [], time_remaining_minutes: 28, timebox_deadline_at: null, deliverables: readyRows }
      }),
    })
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={onSubmit}
      />,
    )

    const submit = await screen.findByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))

    expect(await screen.findByRole("link", { name: "View your feedback" })).toHaveAttribute(
      "href",
      "/session/session-live/feedback",
    )
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
  })
})

describe("Cowork Workspace — attempt-1 tour defers to the Files pane", () => {
  const TOUR_SEEN_KEY = "aiw:cowork-tour-seen:session-live"

  // A source, and the output the two do-it steps demonstrate.
  function tourArtifacts() {
    const source = served({
      ...proposalArtifact("2026-07-07T18:00:00Z"),
      artifact_id: "art-source",
      artifact_type: "markdown",
      title: "source.md",
      status: "source",
      created_by_actor: "system",
      latest_revision: {
        revision_id: "rev-source",
        tenant_id: "tenant-a",
        session_id: "session-live",
        artifact_id: "art-source",
        parent_revision_id: null,
        revision_number: 1,
        content: "Source QA body",
        content_hash: "source-hash",
        metadata: {},
        created_by_actor: "system",
        created_from_changeset_id: null,
        created_at: "2026-07-07T18:00:00Z",
      },
    })
    const output = {
      ...source,
      artifact_id: "art-summary",
      title: "proposal.md",
      status: "active",
      latest_revision: { ...source.latest_revision!, artifact_id: "art-summary", content: "Output QA body" },
    }
    return { source, output }
  }

  function renderTourWorkspace(overrides: Partial<CoworkWorkspaceApi> = {}) {
    window.localStorage.clear()
    const { source, output } = tourArtifacts()
    const saveWorkspaceArtifactRevision = vi.fn()
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(source)
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, output] }),
      getWorkspaceArtifact,
      saveWorkspaceArtifactRevision,
      ...overrides,
    })
    const onTerminate = vi.fn()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        directEditEnabled
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={onTerminate}
      />,
    )
    return { saveWorkspaceArtifactRevision, getWorkspaceArtifact, onTerminate }
  }

  const tourPopup = () => screen.getByRole("dialog", { name: "Workspace tour" })

  // Walks to the edit step: two pointer steps, then the candidate's own click on
  // the spotlighted output row, which is the open step's only way forward, and
  // the Next that step shows once the file is open.
  async function reachEditStep() {
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click proposal.md to open it.")
    fireEvent.click(screen.getByRole("button", { name: "Open proposal.md" }))
    fireEvent.click(await within(tourPopup()).findByRole("button", { name: "Next" }))
    await screen.findByText("You can make changes manually too! Try typing something.")
    return screen.getByRole("textbox", { name: "Work for proposal.md" })
  }

  it("demonstrates the first output that is not a deck, even with a deck listed first", async () => {
    const { source, output } = tourArtifacts()
    const deck: CandidateWorkspaceArtifact = {
      ...output,
      artifact_id: "art-deck",
      artifact_type: "html",
      title: "plan.html",
      latest_revision: {
        ...output.latest_revision!,
        artifact_id: "art-deck",
        metadata: { path: "outputs/plan.html", content_mode: "deck_html_v1" },
      },
    }
    renderTourWorkspace({ listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, deck, output] }) })

    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))

    expect(await screen.findByText("Click proposal.md to open it.")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Open plan.html" })).toBeInTheDocument()
  })

  it("keeps the edit step's draft on the client and discards it on the way out", async () => {
    const { saveWorkspaceArtifactRevision } = renderTourWorkspace()
    const editor = await reachEditStep()
    expect(editor).toHaveFocus()
    // A Markdown Output shows its editor at once on this step, with no Edit switch.
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull()

    // The step holds Next until the candidate has actually typed in the output.
    expect(within(tourPopup()).getByRole("button", { name: "Next" })).toBeDisabled()
    fireEvent.change(editor, { target: { value: "Output QA body, and a line of my own" } })
    expect(within(tourPopup()).getByRole("button", { name: "Next" })).toBeEnabled()

    // No revision can come out of a demonstration draft, by button or shortcut.
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")
    fireEvent.keyDown(editor, { key: "s", ctrlKey: true })
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()

    // Leaving the step puts the saved content back, formatted, with nothing sent.
    fireEvent.click(within(tourPopup()).getByRole("button", { name: "Next" }))
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Output QA body")
    expect(screen.getByTestId("cowork-file-viewer")).not.toHaveTextContent("a line of my own")
    // The next step's dim keeps the pane out of the accessibility tree.
    expect(screen.getByRole("button", { name: "Edit", hidden: true })).toBeInTheDocument()
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
  })

  it("saves nothing typed in the file the open step opened, and throws it away if the tour ends there", async () => {
    const { saveWorkspaceArtifactRevision } = renderTourWorkspace()
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click proposal.md to open it.")
    fireEvent.click(screen.getByRole("button", { name: "Open proposal.md" }))
    await within(tourPopup()).findByRole("button", { name: "Next" })

    // The popup holds no focus trap on this step, so the keyboard can reach the
    // opened output before Next. What it types there cannot be saved.
    const editor = screen.getByRole("textbox", { name: "Work for proposal.md" })
    fireEvent.change(editor, { target: { value: "Output QA body, and a line of my own" } })
    fireEvent.keyDown(editor, { key: "s", ctrlKey: true })
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()

    fireEvent.click(within(tourPopup()).getByRole("button", { name: "Skip tour" }))
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Output QA body")
    expect(screen.getByTestId("cowork-file-viewer")).not.toHaveTextContent("a line of my own")
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
  })

  it("puts the keyboard on the file row when that step opens", async () => {
    renderTourWorkspace()
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click proposal.md to open it.")

    // The step carries no control of its own until the file is open, so without
    // this the keyboard is left on Skip tour — one press from ending the tour by
    // accident. The tour moves focus one animation frame after the step renders.
    await waitFor(() => expect(screen.getByRole("button", { name: "Open proposal.md" })).toHaveFocus())
  })

  it("points the open step at the output linked to the email deliverable, and waits on Next", async () => {
    const { source, output } = tourArtifacts()
    const email: CandidateWorkspaceArtifact = {
      ...output,
      artifact_id: "art-email",
      artifact_type: "email",
      title: "Follow-up email to Dana",
      latest_revision: { ...output.latest_revision!, artifact_id: "art-email", content: "**Subject:** Kickoff" },
    }
    const linked = (key: string, label: string, artifactId: string, title: string) => ({
      key,
      label,
      selected_artifact_id: artifactId,
      selected_artifact_title: title,
      eligible_artifact_ids: [artifactId],
      linked_elsewhere: [],
    })
    const { getWorkspaceArtifact } = renderTourWorkspace({
      // Listed after proposal.md, so the first output is not the one picked.
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, output, email] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({
        steps: [],
        time_remaining_minutes: 28,
        timebox_deadline_at: null,
        deliverables: [
          linked("proposal_summary", "Proposal summary", "art-summary", "proposal.md"),
          linked("kickoff_email", "Kickoff email", "art-email", "Follow-up email to Dana"),
        ],
      }),
    })
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click Follow-up email to Dana to open it.")
    expect(within(tourPopup()).queryByRole("button", { name: "Next" })).toBeNull()

    // The other output's row does nothing on this step.
    fireEvent.click(screen.getByRole("button", { name: "Open proposal.md" }))
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()

    fireEvent.click(screen.getByRole("button", { name: "Open Follow-up email to Dana" }))
    expect(await screen.findByTestId("cowork-file-viewer")).toHaveTextContent("Kickoff")
    // Open, the step stays put on the file and offers Next.
    expect(within(tourPopup()).getByRole("button", { name: "Next" })).toBeInTheDocument()
    expect(screen.getByText("Click Follow-up email to Dana to open it.")).toBeInTheDocument()

    // The edit step types in the same file, still open from the step before.
    fireEvent.click(within(tourPopup()).getByRole("button", { name: "Next" }))
    await screen.findByText("You can make changes manually too! Try typing something.")
    expect(screen.getByRole("heading", { name: "Follow-up email to Dana" })).toBeInTheDocument()
    expect(getWorkspaceArtifact).not.toHaveBeenCalled()
  })

  it("runs seven steps with no email step and rings the + on the composer step", async () => {
    // The tour workspace has no email source.
    renderTourWorkspace()
    const editor = await reachEditStep()
    expect(within(tourPopup()).getByText("4 of 7")).toBeInTheDocument()
    fireEvent.change(editor, { target: { value: "Output QA body, and a line of my own" } })
    screen.getByRole("button", { name: "Attach sources", hidden: true }).getBoundingClientRect = () =>
      ({ x: 270, y: 640, width: 36, height: 36, top: 640, left: 270, right: 306, bottom: 676, toJSON: () => ({}) }) as DOMRect
    fireEvent.click(within(tourPopup()).getByRole("button", { name: "Next" }))

    expect(await screen.findByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()
    expect(within(tourPopup()).getByText("5 of 7")).toBeInTheDocument()
    // 2 px off the + on each side; the list stays closed.
    const { left, top, width, height } = document.querySelector<HTMLElement>("[data-cowork-tour-control-ring]")!.style
    expect({ left, top, width, height }).toEqual({ left: "268px", top: "638px", width: "40px", height: "40px" })
    expect(screen.queryByRole("listbox", { hidden: true })).toBeNull()
  })

  it("gives each tour anchor exactly one element in the rendered workspace", async () => {
    renderTourWorkspace()
    await screen.findByRole("dialog", { name: "Workspace tour" })

    // A second element with the same id takes over getElementById, and the step
    // then spotlights a box that is not the one its copy describes.
    expect(document.querySelectorAll("#cowork-tour-files")).toHaveLength(1)
    expect(document.querySelectorAll("#cowork-tour-deliverables")).toHaveLength(1)
  })

  it("leaves every other file row inert while a do-it step is up", async () => {
    const { getWorkspaceArtifact, saveWorkspaceArtifactRevision } = renderTourWorkspace()
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click proposal.md to open it.")

    // The shields keep the pointer off the other rows, but the tour no longer
    // traps focus, so the keyboard can still reach one. Activating it does
    // nothing: no open, no evidence, no pane.
    const other = screen.getByRole("button", { name: "Open source.md" })
    other.focus()
    fireEvent.click(other)

    expect(getWorkspaceArtifact).not.toHaveBeenCalled()
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    expect(screen.getByText("Click proposal.md to open it.")).toBeInTheDocument()
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
  })

  it("leaves the preview's close control inert on the edit step", async () => {
    renderTourWorkspace()
    const editor = await reachEditStep()
    fireEvent.change(editor, { target: { value: "Output QA body, and a line of my own" } })

    // Closing would pull the step's own anchor out from under it, so the
    // control does nothing — not even raise the dirty-close prompt.
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))

    expect(screen.queryByRole("alertdialog")).toBeNull()
    expect(screen.queryByText("Discard unsaved changes?")).toBeNull()
    expect(screen.getByTestId("cowork-file-viewer")).toBeInTheDocument()
    expect(editor).toHaveValue("Output QA body, and a line of my own")
  })

  it("ends the tour on Escape inside the editor without closing the file", async () => {
    const { onTerminate, saveWorkspaceArtifactRevision } = renderTourWorkspace()
    const editor = await reachEditStep()
    // The candidate's own typing is what releases the step's Next.
    fireEvent.change(editor, { target: { value: "Output QA body, and a line of my own" } })
    expect(within(tourPopup()).getByRole("button", { name: "Next" })).toBeInTheDocument()

    fireEvent.keyDown(editor, { key: "Escape" })

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull())
    expect(onTerminate).toHaveBeenCalledWith("escaped")
    // The editor leaves with the step, so the keyboard lands on the file's close button.
    expect(screen.getByRole("button", { name: "Close file" })).toHaveFocus()
    // The pane stays open on the saved content, with no revision written.
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Output QA body")
    expect(screen.getByTestId("cowork-file-viewer")).not.toHaveTextContent("a line of my own")
    expect(saveWorkspaceArtifactRevision).not.toHaveBeenCalled()
  })

  it("uses loaded artifacts for tour demonstrations without recording candidate opens", async () => {
    window.localStorage.clear()
    const source = served({
      ...proposalArtifact("2026-07-07T18:00:00Z"),
      artifact_id: "art-source",
      artifact_type: "markdown",
      title: "source.md",
      status: "source",
      created_by_actor: "system",
      latest_revision: {
        revision_id: "rev-source",
        tenant_id: "tenant-a",
        session_id: "session-live",
        artifact_id: "art-source",
        parent_revision_id: null,
        revision_number: 1,
        content: "Source QA body",
        content_hash: "source-hash",
        metadata: {},
        created_by_actor: "system",
        created_from_changeset_id: null,
        created_at: "2026-07-07T18:00:00Z",
      },
    })
    const output = {
      ...source,
      artifact_id: "art-summary",
      title: "proposal.md",
      status: "active",
      latest_revision: { ...source.latest_revision!, artifact_id: "art-summary", content: "Output QA body" },
    }
    const getWorkspaceArtifact = vi.fn().mockResolvedValue(output)
    const api = backendApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, output] }),
      getWorkspaceArtifact,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshotFromSession(liveSession())} sessionId="session-live" api={api} directEditEnabled attemptOneTourSeenKey={TOUR_SEEN_KEY} />)

    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    await screen.findByText("Click proposal.md to open it.")

    // The candidate's own click on the spotlighted row opens the file through
    // the tour's loaded copy, and so does the edit step that keeps it open, so
    // the detail endpoint records no candidate open.
    fireEvent.click(screen.getByRole("button", { name: "Open proposal.md" }))
    fireEvent.click(await within(screen.getByRole("dialog", { name: "Workspace tour" })).findByRole("button", { name: "Next" }))
    await screen.findByText("You can make changes manually too! Try typing something.")
    expect(getWorkspaceArtifact).not.toHaveBeenCalled()

    // Once the tour is gone the same row is an ordinary candidate open again.
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(screen.getByRole("button", { name: "Open proposal.md" }))
    await waitFor(() => expect(getWorkspaceArtifact).toHaveBeenCalledExactlyOnceWith("art-summary"))
  })

  it("holds the tour until a collapsed Files pane reopens, then records it seen", async () => {
    window.localStorage.clear()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi()}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
      />,
    )

    // Collapse Files before the fresh-session payload resolves tour eligibility.
    // The file-list step relies on the Files-pane anchor.
    fireEvent.click(screen.getByRole("button", { name: "Hide Files" }))

    // The payload lands and the session is fresh, but with Files collapsed the
    // tour stays unmounted and records nothing.
    expect(await screen.findByText("28 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(TOUR_SEEN_KEY)).toBeNull()

    // Reopening Files mounts the tour and writes the seen flag.
    fireEvent.click(screen.getByRole("button", { name: "Files" }))

    expect(
      await screen.findByRole("dialog", { name: "Workspace tour" }),
    ).toBeInTheDocument()
    expect(screen.getByText("Read the task and objective here.")).toBeInTheDocument()
    expect(window.localStorage.getItem(TOUR_SEEN_KEY)).toBe("1")
  })

  it("syncs a separator-collapsed Files pane so the tour still waits for its anchors", async () => {
    window.localStorage.clear()
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi()}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
      />,
    )

    // Collapse the Files pane via its own resize callback (a separator drag /
    // keyboard resize below minSize), NOT the TopBar toggle, before the payload
    // resolves tour eligibility. The panel is collapsible, so this leaves the
    // pane at 0% while panelOpen would otherwise stay true.
    fireEvent.click(screen.getByTestId("resizable-panel-files-resize"))

    // The collapse must mirror into panelOpen — the deterministic signal is the
    // TopBar toggle flipping to "Files". Without the sync it would still read
    // "Hide Files" and the tour gate would pass over hidden anchors.
    expect(
      await screen.findByRole("button", { name: "Files" }),
    ).toBeInTheDocument()

    // With panelOpen synced false, the fresh-session payload lands with the tour
    // deferred — no dialog, nothing recorded.
    expect(await screen.findByText("28 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(TOUR_SEEN_KEY)).toBeNull()

    // Re-expanding through the same non-TopBar path re-syncs panelOpen and mounts
    // the tour, with the seen flag written only now.
    fireEvent.click(screen.getByTestId("resizable-panel-files-resize"))

    expect(
      await screen.findByRole("dialog", { name: "Workspace tour" }),
    ).toBeInTheDocument()
    expect(screen.getByText("Read the task and objective here.")).toBeInTheDocument()
    expect(window.localStorage.getItem(TOUR_SEEN_KEY)).toBe("1")
  })
})
