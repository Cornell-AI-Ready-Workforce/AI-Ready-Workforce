/**
 * Attach sources in the live workspace (L346, L531, L591): the + list holds `source`
 * files only, every composer send (a typed question answer too) and Try it carry
 * the tray and clear it, an answer option leaves it, a file picked again during a send
 * stays, a refused attachment keeps the tray and the draft, sent messages show
 * their files, a Files source row drags onto the composer, and picking or
 * closing the list sends nothing: the files go only with the message.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { SOURCE_DRAG_TYPE } from "@/components/candidate/cowork/attach-sources"
import {
  CoworkWorkspace,
  STARTING_PROMPT_SUGGESTION,
  type CoworkWorkspaceApi,
} from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceMessage } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

const REFUSED = "That file can’t be attached. Attach a file from Sources and send again."

function artifact(artifactId: string, title: string, status: string) {
  return {
    artifact_id: artifactId,
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_type: title.endsWith(".csv") ? "csv" : "markdown",
    title,
    status,
    latest_revision_id: `rev-${artifactId}`,
    latest_revision: null,
    created_by_actor: "system",
    created_at: "2026-07-09T14:00:00Z",
    updated_at: "2026-07-09T14:05:00Z",
  }
}

const ARTIFACTS = [
  artifact("artifact-plan", "sources/plan.md", "source"),
  artifact("artifact-memo", "outputs/memo.md", "active"),
  artifact("artifact-brief", "sources/brief.csv", "source"),
  artifact("artifact-policy", "sources/policy.md", "read_only"),
]

function userMessage(body: string, attachedArtifactIds: string[]): CandidateWorkspaceMessage {
  return {
    message_id: "msg-earlier",
    tenant_id: "tenant-a",
    session_id: "session-1",
    role: "candidate",
    body,
    metadata: {},
    attached_artifact_ids: attachedArtifactIds,
    seq: 1,
    created_by_actor: "candidate",
    created_at: "2026-07-09T14:10:00Z",
  }
}

function questionMessage(): CandidateWorkspaceMessage {
  return {
    ...userMessage("Which file should I start with?", []),
    message_id: "msg-question",
    role: "assistant",
    created_by_actor: "ai_assistant",
    metadata: {
      interaction_type: "question",
      assistant_turn_id: "turn-question",
      request_message_id: "msg-earlier",
      assistant_tool_invocation_id: "invocation-question",
      provider_tool_call_id: "provider-question",
      question: {
        prompt: "Which file should I start with?",
        options: [
          { id: "plan", label: "Start with the plan" },
          { id: "brief", label: "Start with the brief" },
        ],
        allow_free_text: true,
      },
    },
    attached_artifact_ids: [],
  }
}

async function renderWorkspace(overrides: Parameters<typeof buildCoworkApi>[0] = {}) {
  const api = buildCoworkApi({ listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: ARTIFACTS }), ...overrides })
  render(
    <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={buildCoworkSnapshot("empty")} sessionId="session-1" api={api} />,
  )
  await screen.findByRole("button", { name: "Open brief.csv" })
  return api as CoworkWorkspaceApi
}

const composer = () => screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
const thread = () => document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!

function openList() {
  fireEvent.click(screen.getByRole("button", { name: "Attach sources" }))
  return screen.getByRole("listbox", { name: "Sources" })
}

function closeList() {
  fireEvent.keyDown(screen.getByRole("listbox", { name: "Sources" }), { key: "Escape" })
}

function send(body: string) {
  fireEvent.change(composer(), { target: { value: body } })
  fireEvent.keyDown(composer(), { key: "Enter" })
}

describe("Cowork Workspace — attach sources", () => {
  it("lists `source` files only, by name: no output and no read_only file", async () => {
    await renderWorkspace()
    const rows = within(openList()).getAllByRole("option")
    expect(rows.map((row) => row.getAttribute("aria-label"))).toEqual(["brief.csv", "plan.md"])
  })

  it("sends the tray with the message, clears it, and shows the files on the sent message", async () => {
    const api = await renderWorkspace()
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    fireEvent.click(screen.getByRole("option", { name: "brief.csv" }))

    send("Compare the two")

    await waitFor(() =>
      expect(api.postWorkspaceMessage).toHaveBeenCalledWith("Compare the two", undefined, undefined, [
        "artifact-plan",
        "artifact-brief",
      ]),
    )
    await waitFor(() => expect(screen.queryByLabelText("Chat context")).toBeNull())
    const sent = within(thread()).getByRole("group", { name: "Attached sources" })
    expect(within(sent).getByText("plan.md")).toBeInTheDocument()
    expect(within(sent).getByText("brief.csv")).toBeInTheDocument()
    expect(within(sent).queryByRole("button")).toBeNull()
  })

  it("sends the tray with a typed answer to an Assistant question and clears it", async () => {
    const api = await renderWorkspace({ listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [questionMessage()] }) })
    await screen.findByRole("button", { name: /Start with the plan/ })
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))

    send("Use the plan")

    await waitFor(() =>
      expect(api.postWorkspaceMessage).toHaveBeenCalledWith(
        "Use the plan",
        { interaction_type: "question_answer", question_message_id: "msg-question", selected_option_id: null, free_text: "Use the plan" },
        undefined,
        ["artifact-plan"],
      ),
    )
    await waitFor(() => expect(screen.queryByLabelText("Chat context")).toBeNull())
  })

  it("leaves the tray pending when an answer option is chosen", async () => {
    const api = await renderWorkspace({ listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [questionMessage()] }) })
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    closeList()

    fireEvent.click(await screen.findByRole("button", { name: /Start with the plan/ }))

    await waitFor(() =>
      expect(api.postWorkspaceMessage).toHaveBeenCalledWith("Start with the plan", {
        interaction_type: "question_answer",
        question_message_id: "msg-question",
        selected_option_id: "plan",
        free_text: null,
      }),
    )
    expect(within(screen.getByLabelText("Chat context")).getByText("plan.md")).toBeInTheDocument()
  })

  it("sends the tray with Try it and clears it", async () => {
    vi.useFakeTimers()
    const api = buildCoworkApi({ listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: ARTIFACTS }) })
    // The hint shows only before the candidate's first prompt.
    const snapshot = { ...buildCoworkSnapshot("empty"), messages: [] }
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={snapshot} sessionId="session-1" api={api} />)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120_000)
    })
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    fireEvent.click(screen.getByRole("button", { name: "Try it" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })

    expect(api.postWorkspaceMessage).toHaveBeenCalledWith(
      STARTING_PROMPT_SUGGESTION,
      { interaction_type: "starting_suggestion" },
      undefined,
      ["artifact-plan"],
    )
    expect(screen.queryByLabelText("Chat context")).toBeNull()
  })

  it("keeps a file picked again while the send that took it is still saving", async () => {
    let persist!: (message: CandidateWorkspaceMessage) => void
    const api = await renderWorkspace({
      postWorkspaceMessage: vi.fn().mockImplementation(() => new Promise((resolve) => { persist = resolve })),
      assistantTurn: vi.fn().mockResolvedValue({ outcome: "completed" }),
    })
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    send("Read the plan")

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalled())
    expect(vi.mocked(api.postWorkspaceMessage).mock.calls[0][3]).toEqual(["artifact-plan"])
    // The sent file leaves the tray when the send starts.
    expect(screen.queryByLabelText("Chat context")).toBeNull()

    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    closeList()
    persist({ ...userMessage("Read the plan", ["artifact-plan"]), message_id: "msg-sent", seq: 2 })

    await waitFor(() => expect(api.assistantTurn).toHaveBeenCalled())
    expect(within(screen.getByLabelText("Chat context")).getByText("plan.md")).toBeInTheDocument()
  })

  it("calls no endpoint on a pick, an uncheck or a close, and sends the files once with the message", async () => {
    const api = await renderWorkspace()
    const calls = () => Object.values(api).map((method) => vi.mocked(method).mock.calls.length)
    const before = calls()

    fireEvent.click(within(openList()).getByRole("option", { name: "brief.csv" }))
    fireEvent.click(screen.getByRole("option", { name: "plan.md" }))
    fireEvent.click(screen.getByRole("option", { name: "brief.csv" }))
    fireEvent.click(screen.getByRole("option", { name: "brief.csv" }))
    closeList()
    fireEvent.click(screen.getByRole("button", { name: "Remove plan.md" }))
    fireEvent.click(within(openList()).getByRole("option", { name: "plan.md" }))
    closeList()
    expect(calls()).toEqual(before)

    send("Read both")
    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledTimes(1))
    // Pick order after the edits: brief, then plan.
    expect(api.postWorkspaceMessage).toHaveBeenCalledWith("Read both", undefined, undefined, ["artifact-brief", "artifact-plan"])
  })

  it("sends a message without attachments with its usual arguments", async () => {
    const api = await renderWorkspace()
    send("No files")
    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledWith("No files"))
  })

  it("shows a refused attachment and keeps the tray and the draft", async () => {
    await renderWorkspace({
      postWorkspaceMessage: vi
        .fn()
        .mockRejectedValue(new CandidateApiError(REFUSED, 422, "workspace_attachment_not_source")),
    })
    fireEvent.click(within(openList()).getByRole("option", { name: "brief.csv" }))
    send("Read this")

    expect(await screen.findByText(REFUSED)).toBeInTheDocument()
    await waitFor(() => expect(composer().value).toBe("Read this"))
    expect(within(screen.getByLabelText("Chat context")).getByText("brief.csv")).toBeInTheDocument()
  })

  it("shows the files of an earlier message as fixed chips", async () => {
    await renderWorkspace({
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [userMessage("Read the brief", ["artifact-brief", "artifact-gone"])] }),
    })
    const sent = await within(thread()).findByRole("group", { name: "Attached sources" })
    // A file the workspace no longer lists is skipped.
    expect(within(sent).getAllByText(/\.(csv|md)$/).map((chip) => chip.textContent)).toEqual(["brief.csv"])
    expect(within(sent).queryByRole("button")).toBeNull()
  })

  it("drags a Files source row onto the composer to attach it; an output or read_only row does not drag", async () => {
    await renderWorkspace()
    const row = screen.getByRole("button", { name: "Open brief.csv" })
    expect(row).toHaveAttribute("draggable", "true")
    expect(screen.getByRole("button", { name: "Open memo.md" })).toHaveAttribute("draggable", "false")
    expect(screen.getByRole("button", { name: "Open policy.md" })).toHaveAttribute("draggable", "false")

    const data = new Map<string, string>()
    const dataTransfer = {
      types: [SOURCE_DRAG_TYPE],
      setData: (type: string, value: string) => data.set(type, value),
      getData: (type: string) => data.get(type) ?? "",
      effectAllowed: "none",
      dropEffect: "none",
    }
    fireEvent.dragStart(row, { dataTransfer })
    expect(data.get(SOURCE_DRAG_TYPE)).toBe("artifact-brief")
    expect(dataTransfer.effectAllowed).toBe("copy")

    const form = composer().closest("form")!
    fireEvent.dragOver(form, { dataTransfer })
    fireEvent.drop(form, { dataTransfer })
    expect(within(screen.getByLabelText("Chat context")).getByText("brief.csv")).toBeInTheDocument()
  })
})
