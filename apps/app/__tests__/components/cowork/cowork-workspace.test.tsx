/**
 * Cowork Workspace surface (Cowork Workspace — Build Spec). Renders the screen
 * from the mock snapshots and locks in the spec's stateful behaviors: the task
 * brief, the tri-state AI Assistant progress, the artifacts list + empty states,
 * the assistant .prose, the compact file rail, and the live composer.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { discardDraft } from "@/__tests__/discard-draft"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import { buildCoworkApi, buildCoworkSnapshot, progressResponse, servedDeep } from "@/__tests__/factories/cowork-workspace"
import type { CoworkDeliverable } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceContextItem } from "@/lib/aiw/types"

const panelRefs = vi.hoisted(() => {
  const make = () => ({
    collapse: vi.fn(),
    expand: vi.fn(),
    getSize: vi.fn(() => ({ asPercentage: 35, inPixels: 350 })),
    isCollapsed: vi.fn(() => false),
    resize: vi.fn(),
  })
  // CoworkWorkspace calls usePanelRef three times per render, in source order:
  // task, files, active-file. Distinct controls per call so a collapse on
  // the wrong panel cannot satisfy the files-panel assertions.
  const controls = { task: make(), files: make(), activeFile: make() }
  const order = [controls.task, controls.files, controls.activeFile]
  let call = 0
  return { controls, next: () => ({ current: order[call++ % order.length] }) }
})

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))
vi.mock("react-resizable-panels", () => ({
  usePanelRef: () => panelRefs.next(),
}))

const active = buildCoworkSnapshot("active")
const empty = buildCoworkSnapshot("empty")

function backendDeliverables(deliverables: CoworkDeliverable[]) {
  return deliverables.map((deliverable) => ({
    key: deliverable.key,
    label: deliverable.label,
    selected_artifact_id: deliverable.selectedArtifactId,
    selected_artifact_title: deliverable.selectedArtifactTitle,
    eligible_artifact_ids: deliverable.eligibleArtifactIds,
    linked_elsewhere: [],
  }))
}

function pendingContext(
  overrides: Partial<CandidateWorkspaceContextItem> = {},
): CandidateWorkspaceContextItem {
  return {
    context_item_id: "11111111-1111-4111-8111-111111111111",
    tenant_id: "tenant-a",
    session_id: "session-1",
    created_by_subject: "candidate-1",
    source_kind: "assistant_message",
    source_id: "msg-2",
    source_revision_id: null,
    source_content_hash: "1".repeat(64),
    segments: [{
      text_node_id: "message-body",
      start_utf16: 0,
      end_utf16: 9,
      quote_sha256: "2".repeat(64),
    }],
    source_label: "AI Assistant response",
    resolved_quote: "Persisted",
    created_at: "2026-07-05T10:00:06Z",
    removed_at: null,
    consumed_by_request_message_id: null,
    ...overrides,
  }
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  for (const control of Object.values(panelRefs.controls)) {
    for (const fn of Object.values(control)) fn.mockClear()
  }
})

describe("Cowork Workspace — generalized starting hint", () => {
  it("does not offer the starting hint in a task with a candidate prompt", () => {
    vi.useFakeTimers()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)

    act(() => vi.advanceTimersByTime(120_000))

    expect(screen.queryByText("Need something to start with?")).toBeNull()
  })
})

describe("Cowork Workspace — active scenario", () => {
  it("renders the task brief: breadcrumb, title, objective", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    // The top-bar breadcrumb shows the project only — never the (internal) task title.
    const breadcrumb = screen.getByRole("navigation", { name: "Breadcrumb" })
    expect(within(breadcrumb).getByText("Aurora Outfitters")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /switch to (?:light|dark) theme/i })).toBeInTheDocument()
    expect(within(breadcrumb).queryByText(/Recommend Q3 ad-set budget reallocation/)).toBeNull()
    // The task title heads the left task pane instead.
    expect(screen.getByRole("heading", { name: /Recommend Q3 ad-set budget reallocation/ })).toBeInTheDocument()
    expect(screen.getByText(/Decide which ad sets to scale, hold, or cut/)).toBeInTheDocument()
    expect(screen.queryByText(/^Task$/)).toBeNull()
    expect(screen.getByText("Objective")).toBeInTheDocument()
    expect(screen.getByText("Deliverables")).toBeInTheDocument()
  })

  it("shows the file linked to a deliverable and leaves an unlinked one bare", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    const deliverables = document.getElementById("cowork-tour-deliverables") as HTMLElement
    // A linked deliverable surfaces its selected file inside its slot.
    expect(within(deliverables).getByText(/Ranked ad-set table — ROAS, CPA, spend share/)).toBeInTheDocument()
    expect(within(deliverables).getByText("ad-set-ranking.csv")).toBeInTheDocument()
    // An unlinked deliverable shows only its label, no file.
    expect(within(deliverables).getByText(/Risk note on the two cut ad sets/)).toBeInTheDocument()
    expect(within(deliverables).queryByText("risk-note.md")).toBeNull()
  })

  it("shows AI Assistant progress as done / active / todo with the running detail", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    expect(screen.getByText("Progress")).toBeInTheDocument()
    expect(screen.getByRole("progressbar", { name: "Progress" })).toBeInTheDocument()
    expect(screen.queryByText("AI Assistant progress")).toBeNull()
    // done count over total
    expect(screen.getByText(/3 \/ 6/)).toBeInTheDocument()
    // done step: line-through label
    expect(screen.getByText("Read Q2 ad-set export").className).toContain("line-through")
    // active step: concrete "running · detail", never an indeterminate spinner
    expect(screen.getByText(/running · MCP call 15/)).toBeInTheDocument()
    // todo step present and not struck through
    expect(screen.getByText("Export shareable readout").className).not.toContain("line-through")
  })

  it("labels the assistant 'AI Assistant' (PRD-locked name, not 'Claude')", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    expect(screen.getAllByText("AI Assistant").length).toBeGreaterThan(0)
    expect(screen.queryByText("Claude")).toBeNull()
  })

  it("renders the assistant body as prose: bold, inline code, ordered list", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    const bold = screen.getByText("Scale")
    expect(bold.tagName).toBe("STRONG")
    const code = screen.getByText("Ad set 7")
    expect(code.tagName).toBe("CODE")
    expect(document.querySelector("ol")).not.toBeNull()
  })

  it("overlays real workspace artifacts and an AI change without synthetic progress", async () => {
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({
        items: [
          {
            artifact_id: "artifact-1",
            tenant_id: "tenant-a",
            session_id: "session-1",
            artifact_type: "memo",
            title: "strategy-memo.md",
            status: "candidate_owned",
            latest_revision_id: "rev-1",
            latest_revision: null,
            created_by_actor: "candidate",
            created_at: "2026-06-29T19:00:00Z",
            updated_at: "2026-06-29T19:05:00Z",
          },
        ],
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({
        changeset: {
          changeset_id: "cs-1",
          tenant_id: "tenant-a",
          session_id: "session-1",
          status: "applied",
          summary: "Revise memo paragraph",
          rationale: "Clarify the recommendation.",
          operations: [
            {
              operation_type: "update_artifact",
              target_artifact_id: "artifact-1",
              target_artifact_type: "memo",
              base_revision_id: "rev-1",
              operation_payload: {},
              before_preview: "Before",
              after_preview: "After",
              summary: "Update recommendation",
            },
          ],
          created_by_actor: "ai_assistant",
          supersedes_changeset_id: null,
          apply_error_code: null,
          created_at: "2026-06-29T19:06:00Z",
          decided_at: "2026-06-29T19:06:00Z",
          applied_at: "2026-06-29T19:06:00Z",
        },
      }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

    expect((await screen.findAllByText("strategy-memo.md")).length).toBeGreaterThan(0)
    expect(await screen.findByText("Document · Updated")).toBeInTheDocument()
    expect(screen.queryByText("Progress")).toBeNull()
    expect(api.listWorkspaceArtifacts).toHaveBeenCalledTimes(1)
  })

  it("opens backend source artifact contents when a candidate selects a file", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-source-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "01_intake_form/pro_intake_form.csv",
      status: "source",
      latest_revision_id: "rev-source-1",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-source-1",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-source-1",
          parent_revision_id: null,
          revision_number: 1,
          content:
            "The intake lists the deadline as September 12 and leaves the human-subjects field blank.",
          content_hash: "sha256:source",
          metadata: { path: "01_intake_form/pro_intake_form.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

    const fileTrigger = await screen.findByText("pro_intake_form.csv")
    fireEvent.click(fileTrigger)

    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-source-1"))
    expect(await screen.findByText(/deadline as September 12/)).toBeInTheDocument()
    const viewer = screen.getByTestId("cowork-file-viewer")
    expect(viewer).not.toHaveAttribute("role")

    fireEvent.keyDown(viewer, { key: "Escape" })

    // Closing the preview returns the panel to its file-list state (still open),
    // and focus lands back on the file's row — not the top-bar panel toggle.
    expect(screen.queryByTestId("cowork-file-viewer")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Hide Files" })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole("button", { name: "Open pro_intake_form.csv" })).toHaveFocus())
  })

  // L184: the poll already carries each file's latest content, so a click shows
  // it at once; the detail read the server records the open from runs behind.
  function polledFile(artifactId: string, title: string, status: "source" | "active", revision = 1, content = "Polled body") {
    return {
      artifact_id: artifactId,
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "markdown",
      title,
      status,
      latest_revision_id: `rev-${artifactId}-${revision}`,
      latest_revision: {
        revision_id: `rev-${artifactId}-${revision}`,
        tenant_id: "tenant-a",
        session_id: "session-1",
        artifact_id: artifactId,
        parent_revision_id: null,
        revision_number: revision,
        content,
        content_hash: `sha256:${artifactId}-${revision}`,
        metadata: {},
        created_by_actor: "system",
        created_from_changeset_id: null,
        created_at: "2026-07-09T14:05:00Z",
      },
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
  }

  function renderPolledFiles(
    overrides: Parameters<typeof buildCoworkApi>[0] = {},
    { directEditEnabled = false }: { directEditEnabled?: boolean } = {},
  ) {
    const source = polledFile("artifact-brief", "brief.md", "source")
    const output = polledFile("artifact-plan", "plan.md", "active")
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [source, output] }),
      // Never settles unless a test says so: nothing on screen may wait on it.
      getWorkspaceArtifact: vi.fn(() => new Promise<never>(() => {})),
      listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [output.latest_revision] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      ...overrides,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} directEditEnabled={directEditEnabled} />)
    return api
  }

  it("shows a polled file before its detail read settles, and reads the detail once per click", async () => {
    const api = renderPolledFiles()

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    expect(screen.queryByText("Opening file…")).toBeNull()
    expect(api.getWorkspaceArtifact).toHaveBeenCalledExactlyOnceWith("artifact-plan")

    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(2)
  })

  it("reads History for an Output and never for a Source", async () => {
    const api = renderPolledFiles()

    fireEvent.click(await screen.findByRole("button", { name: "Open brief.md" }))
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    expect(api.listWorkspaceArtifactRevisions).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledExactlyOnceWith("artifact-plan")
  })

  it("puts a newer revision from the detail read on screen in place of the polled one", async () => {
    renderPolledFiles({
      getWorkspaceArtifact: vi.fn().mockResolvedValue(polledFile("artifact-plan", "plan.md", "active", 2, "Detail body")),
    })

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))

    await waitFor(() => expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Detail body"))
  })

  it("keeps the file open and shows the error when its detail read fails", async () => {
    renderPolledFiles({ getWorkspaceArtifact: vi.fn().mockRejectedValue(new Error("network down")) })

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))

    expect(await screen.findByText(/Couldn.t open this file/)).toBeInTheDocument()
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
  })

  it("retries both reads on a click after a failure, and only the latest attempt shows or clears the error", async () => {
    const plan = polledFile("artifact-plan", "plan.md", "active")
    // Detail reads of the second and third attempts, settled by the test.
    let settleSecondDetail: (error: Error) => void = () => {}
    let settleThirdDetail: (artifact: typeof plan) => void = () => {}
    const api = renderPolledFiles({
      getWorkspaceArtifact: vi
        .fn()
        .mockRejectedValueOnce(new Error("network down"))
        .mockImplementationOnce(() => new Promise((_, reject) => { settleSecondDetail = reject }))
        .mockImplementationOnce(() => new Promise((resolve) => { settleThirdDetail = resolve }))
        .mockResolvedValue(plan),
      listWorkspaceArtifactRevisions: vi
        .fn()
        .mockRejectedValueOnce(new Error("network down"))
        .mockRejectedValueOnce(new Error("network down"))
        .mockResolvedValue({ items: [plan.latest_revision] }),
    })

    // Both reads of the open fail.
    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    expect(await screen.findByText(/Couldn.t open this file/)).toBeInTheDocument()

    // A second attempt: History fails again while its detail read runs.
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(2)
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledTimes(2)
    await act(async () => {})
    expect(screen.getByText(/Couldn.t open this file/)).toBeInTheDocument()

    // A third attempt: History succeeds, and the error stays until its detail read settles.
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(3)
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledTimes(3)
    await act(async () => {})
    expect(screen.getByText(/Couldn.t open this file/)).toBeInTheDocument()

    await act(async () => settleThirdDetail(plan))
    await waitFor(() => expect(screen.queryByText(/Couldn.t open this file/)).toBeNull())

    // The second attempt's late detail failure changes nothing.
    await act(async () => settleSecondDetail(new Error("network down")))
    expect(screen.queryByText(/Couldn.t open this file/)).toBeNull()
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")

    // A click on a healthy displayed file is a candidate open: the detail is
    // read once more under that trigger (L208), and History is not.
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(4)
    expect(api.getWorkspaceArtifact).toHaveBeenLastCalledWith("artifact-plan", { openTrigger: "candidate" })
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledTimes(3)
  })

  it("reads nothing under a dirty draft on a click, not even a retry of a failed attempt", async () => {
    const plan = polledFile("artifact-plan", "plan.md", "active")
    const api = renderPolledFiles(
      {
        getWorkspaceArtifact: vi.fn().mockResolvedValue(plan),
        listWorkspaceArtifactRevisions: vi
          .fn()
          .mockRejectedValueOnce(new Error("network down"))
          .mockResolvedValue({ items: [plan.latest_revision] }),
        saveWorkspaceArtifactRevision: vi.fn(),
      },
      { directEditEnabled: true },
    )
    // Focuses the row first, as a press would, so the focus move to Close is observable.
    const clickPlanRow = () => {
      const row = screen.getByRole("button", { name: "Open plan.md" })
      row.focus()
      fireEvent.click(row)
    }

    // The detail read succeeds and History fails: the file is on screen and the attempt failed.
    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    expect(await screen.findByText(/Couldn.t open this file/)).toBeInTheDocument()
    const viewer = screen.getByTestId("cowork-file-viewer")
    fireEvent.click(within(viewer).getByRole("button", { name: "Edit" }))
    const editor = within(viewer).getByRole("textbox", { name: "Work for plan.md" })
    fireEvent.change(editor, { target: { value: "My unsaved draft" } })
    expect(within(viewer).getByText("Unsaved changes")).toBeInTheDocument()

    clickPlanRow()

    await waitFor(() => expect(screen.getByRole("button", { name: "Close file" })).toHaveFocus())
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/Couldn.t open this file/)).toBeInTheDocument()
    expect(editor).toHaveValue("My unsaved draft")

    // With the draft discarded, a click retries both reads.
    discardDraft(viewer)
    clickPlanRow()

    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(2)
    expect(api.listWorkspaceArtifactRevisions).toHaveBeenCalledTimes(2)
    await waitFor(() => expect(screen.queryByText(/Couldn.t open this file/)).toBeNull())
  })

  it("posts the currently open artifact path with a composer message", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-source-context",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "01_intake_form/pro_intake_form.csv",
      status: "source",
      latest_revision_id: "rev-source-context",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const postWorkspaceMessage = vi.fn().mockResolvedValue({
      message_id: "message-with-open-file",
      tenant_id: "tenant-a",
      session_id: "session-1",
      role: "candidate",
      body: "Review the file I have open.",
      metadata: {
        open_artifact_path: "01_intake_form/pro_intake_form.csv",
      },
      seq: 1,
      created_by_actor: "candidate",
      created_at: "2026-07-09T14:06:00Z",
    })
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-source-context",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-source-context",
          parent_revision_id: null,
          revision_number: 1,
          content: "The intake deadline is September 12.",
          content_hash: "sha256:source-context",
          metadata: { path: "01_intake_form/pro_intake_form.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      postWorkspaceMessage,
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

    fireEvent.click(await screen.findByText("pro_intake_form.csv"))
    expect(await screen.findByText(/deadline is September 12/)).toBeInTheDocument()

    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Review the file I have open." } })
    fireEvent.keyDown(input, { key: "Enter" })

    await waitFor(() => {
      expect(postWorkspaceMessage).toHaveBeenCalledWith(
        "Review the file I have open.",
        { open_artifact_path: "01_intake_form/pro_intake_form.csv" },
      )
    })
  })

  it("opens a source in the right sidebar without replacing a populated conversation", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-source-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "01_intake_form/pro_intake_form.csv",
      status: "source",
      latest_revision_id: "rev-source-1",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-source-1",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-source-1",
          parent_revision_id: null,
          revision_number: 1,
          content: "The intake lists the deadline as September 12.",
          content_hash: "sha256:source",
          metadata: { path: "01_intake_form/pro_intake_form.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      // A populated conversation: the AI Assistant declined to paste the file,
      // so the candidate turns to the source artifacts.
      listWorkspaceMessages: vi.fn().mockResolvedValue({
        items: [
          {
            message_id: "m1",
            tenant_id: "tenant-a",
            session_id: "session-1",
            role: "candidate",
            body: "Show me the full intake form contents.",
            metadata: { interaction_type: "ask" },
            seq: 1,
            created_by_actor: "candidate",
            created_at: "2026-07-09T14:01:00Z",
          },
          {
            message_id: "m2",
            tenant_id: "tenant-a",
            session_id: "session-1",
            role: "assistant",
            body: "Open the workspace materials to read each source file yourself.",
            metadata: {},
            seq: 2,
            created_by_actor: "ai_assistant",
            created_at: "2026-07-09T14:01:30Z",
          },
        ],
      }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    expect(await screen.findByText("Show me the full intake form contents.")).toBeInTheDocument()

    fireEvent.click(await screen.findByText("pro_intake_form.csv"))
    expect(await screen.findByText(/deadline as September 12/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Close file" })).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(screen.getByText("Show me the full intake form contents.")).toBeInTheDocument()
  })

  it("renders CSV, markdown, and JSON source contents through the real fetch client", async () => {
    // Exercises the true boundary the mocked-api tests skip: real
    // CandidateApiClient → /api/candidate proxy path → artifact mapping →
    // preview render, for each content type the PRO Intake pack serves.
    const artifact = (id: string, artifactType: string, title: string) => ({
      artifact_id: id,
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: artifactType,
      title,
      status: "source",
      latest_revision_id: `rev-${id}`,
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    })
    const artifacts = [
      artifact("a-csv", "csv", "01_intake_form/pro_intake_form.csv"),
      artifact("a-md", "md", "03_routing_guide/bowers_routing_guide.md"),
      artifact("a-json", "json", "templates/proposal_summary_template.json"),
    ]
    const detailContent: Record<string, unknown> = {
      "a-csv": "lead_pi,deadline\nDr. Vega,September 12",
      "a-md": "# Routing\n- Bowers pre-award owns the first kickoff.",
      "a-json": { fields: ["lead_pi", "deadline"], deadline_source: "solicitation" },
    }
    const jsonRes = (body: unknown) =>
      new Response(JSON.stringify(servedDeep(body)), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input).replace("/api/candidate/session-1/", "")
      if (path === "workspace/artifacts") return jsonRes({ items: artifacts })
      if (path === "workspace/conversation") return jsonRes({ active_turn: null, items: [] })
      if (path === "workspace/progress") {
        return jsonRes(progressResponse({ deliverables: backendDeliverables(empty.task.deliverables) }))
      }
      const revisionsMatch = /^workspace\/artifacts\/([^/]+)\/revisions$/.exec(path)
      if (revisionsMatch) {
        const id = revisionsMatch[1]
        const base = artifacts.find((a) => a.artifact_id === id)!
        return jsonRes({
          items: [{
            revision_id: `rev-${id}`,
            tenant_id: "tenant-a",
            session_id: "session-1",
            artifact_id: id,
            parent_revision_id: null,
            revision_number: 1,
            content: detailContent[id],
            content_hash: `sha256:${id}`,
            metadata: { path: base.title },
            created_by_actor: "system",
            created_from_changeset_id: null,
            created_at: "2026-07-09T14:05:00Z",
          }],
        })
      }
      const match = /^workspace\/artifacts\/([^/]+)$/.exec(path)
      if (match) {
        const id = match[1]
        const base = artifacts.find((a) => a.artifact_id === id)!
        return jsonRes({
          ...base,
          latest_revision: {
            revision_id: `rev-${id}`,
            tenant_id: "tenant-a",
            session_id: "session-1",
            artifact_id: id,
            parent_revision_id: null,
            revision_number: 1,
            content: detailContent[id],
            content_hash: `sha256:${id}`,
            metadata: { path: base.title },
            created_by_actor: "system",
            created_from_changeset_id: null,
            created_at: "2026-07-09T14:05:00Z",
          },
        })
      }
      throw new Error(`unexpected fetch path: ${path}`)
    })
    vi.stubGlobal("fetch", fetchMock)

    // No `api` prop: CoworkWorkspace builds the real CandidateApiClient.
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" />)

    fireEvent.click(await screen.findByText("pro_intake_form.csv"))
    expect(await screen.findByRole("cell", { name: "Dr. Vega" })).toBeInTheDocument()
    expect(screen.getByRole("cell", { name: "September 12" })).toBeInTheDocument()

    // Closing the preview leaves the files panel open on its file list — the next
    // file is one click away, no panel reopen needed.
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(await screen.findByText("bowers_routing_guide.md"))
    expect(await screen.findByText(/Bowers pre-award owns the first kickoff/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    fireEvent.click(await screen.findByText("proposal_summary_template.json"))
    expect(await screen.findByText(/"deadline_source": "solicitation"/)).toBeInTheDocument()

    vi.unstubAllGlobals()
  })

  it("labels a source CSV preview as a file summary (prose profile, not raw rows)", async () => {
    // The PRO Intake pack serves data-typed source files (csv/pdf) as one-line
    // prose profiles. Candidates open the .csv expecting rows and read the
    // viewer as broken (WS7 re-verification blocker). The honest fix labels the
    // body as a summary, in the a11y tree, for those profile files only.
    const sourceCsv = {
      artifact_id: "artifact-contacts",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "04_contacts/bowers_contacts.csv",
      status: "source",
      latest_revision_id: "rev-contacts",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceCsv] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceCsv,
        latest_revision: {
          revision_id: "rev-contacts",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-contacts",
          parent_revision_id: null,
          revision_number: 1,
          content:
            "Synthetic pre-award, OSP, finance, compliance, and school contacts, including more than one plausible kickoff recipient.",
          content_hash: "sha256:contacts",
          metadata: { path: "04_contacts/bowers_contacts.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("bowers_contacts.csv"))

    expect(await screen.findByText(/Synthetic pre-award/)).toBeInTheDocument()
    expect(screen.getByText("Summary only — not the full file.")).toBeInTheDocument()
  })

  it("does not infer a summary state when source metadata declares full content", async () => {
    const sourceCsv = {
      artifact_id: "artifact-full-contacts",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "04_contacts/bowers_contacts.csv",
      status: "source",
      latest_revision_id: "rev-full-contacts",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceCsv] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceCsv,
        latest_revision: {
          revision_id: "rev-full-contacts",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-full-contacts",
          parent_revision_id: null,
          revision_number: 1,
          content: "A complete source may still be serialized onto one line.",
          content_hash: "sha256:full-contacts",
          metadata: {
            path: "04_contacts/bowers_contacts.csv",
            content_mode: "full",
          },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("bowers_contacts.csv"))

    expect(await screen.findByText(/complete source may still be serialized/)).toBeInTheDocument()
    expect(screen.queryByText("Summary only — not the full file.")).toBeNull()
  })

  it("does not label a complete source instrument (json checklist) as a summary", async () => {
    // claim_audit.json is real, complete content — labeling it a summary would
    // mislead the other way. Only structured-data profiles (csv/pdf) get the note.
    const sourceJson = {
      artifact_id: "artifact-claim-audit",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "json",
      title: "workspace/claim_audit.json",
      status: "source",
      latest_revision_id: "rev-claim-audit",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceJson] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceJson,
        latest_revision: {
          revision_id: "rev-claim-audit",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-claim-audit",
          parent_revision_id: null,
          revision_number: 1,
          content: '{ "claims": [ { "id": "claim_deadline" } ] }',
          content_hash: "sha256:claim",
          metadata: { path: "workspace/claim_audit.json" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("claim_audit.json"))

    expect(await screen.findByText(/claim_deadline/)).toBeInTheDocument()
    expect(screen.queryByText("Summary only — not the full file.")).toBeNull()
  })

  it("does not label a source CSV that actually holds tabular rows", async () => {
    // Guards the summary caption against over-labeling: a .csv whose body is real
    // multi-row data (not a one-line profile) must render as-is, no summary note.
    const dataCsv = {
      artifact_id: "artifact-real-csv",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "04_contacts/bowers_contacts.csv",
      status: "source",
      latest_revision_id: "rev-real-csv",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [dataCsv] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...dataCsv,
        latest_revision: {
          revision_id: "rev-real-csv",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-real-csv",
          parent_revision_id: null,
          revision_number: 1,
          content: "name,unit,email\nDana Whitfield,Bowers CIS Pre-Award,dwhitfield@example.edu",
          content_hash: "sha256:realcsv",
          metadata: { path: "04_contacts/bowers_contacts.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("bowers_contacts.csv"))

    expect(await screen.findByText(/Dana Whitfield/)).toBeInTheDocument()
    expect(screen.queryByText("Summary only — not the full file.")).toBeNull()
  })

  it("resets local composer messages when the seeded snapshot changes", () => {
    const { rerender } = render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "Hold this only for the active snapshot" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(screen.getByText("Hold this only for the active snapshot")).toBeInTheDocument()

    rerender(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} />)

    expect(screen.queryByText("Hold this only for the active snapshot")).not.toBeInTheDocument()
    expect(screen.queryByText("Planning…")).toBeNull()
  })

  it("keeps a newline on Shift+Enter instead of sending", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "line one" } })
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true })
    // Still in the box (not sent): no user bubble created, input retained.
    expect(input.value).toBe("line one")
  })
})

describe("Cowork Workspace — empty scenario", () => {
  it("hides Progress when there are no durable activity rows", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} />)
    expect(screen.queryByText("Progress")).toBeNull()
    expect(screen.queryByText("Planning…")).toBeNull()
    expect(screen.getByText("No outputs yet")).toBeInTheDocument()
    expect(screen.getByText("No source files")).toBeInTheDocument()
  })
})

describe("Cowork Workspace — WS8a backend messages and progress", () => {
  const backendApi = () =>
    buildCoworkApi({
      listWorkspaceMessages: vi.fn().mockResolvedValue({
        items: [
          {
            message_id: "msg-1",
            tenant_id: "tenant-a",
            session_id: "session-1",
            role: "candidate",
            body: "Persisted candidate question",
            metadata: {},
            seq: 1,
            created_by_actor: "candidate",
            created_at: "2026-07-05T10:00:00Z",
          },
          {
            message_id: "msg-2",
            tenant_id: "tenant-a",
            session_id: "session-1",
            role: "assistant",
            body: "Persisted assistant answer",
            metadata: {},
            seq: 2,
            created_by_actor: "ai_assistant",
            created_at: "2026-07-05T10:00:05Z",
          },
        ],
      }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({
        steps: [
          { key: "cs-applied-1", label: "Revise memo paragraph", state: "done", detail: null },
        ],
        time_remaining_minutes: null,
        timebox_deadline_at: null,
        deliverables: backendDeliverables(active.task.deliverables),
      }),
      postWorkspaceMessage: vi.fn().mockResolvedValue({
        message_id: "msg-3",
        tenant_id: "tenant-a",
        session_id: "session-1",
        role: "candidate",
        body: "Follow-up from the composer",
        metadata: {},
        seq: 3,
        created_by_actor: "candidate",
        created_at: "2026-07-05T10:01:00Z",
      }),
    })

  it("sources the thread and progress from the backend, not the fixture", async () => {
    const api = backendApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)

    expect(await screen.findByText("Persisted candidate question")).toBeInTheDocument()
    expect(screen.getByText("Persisted assistant answer")).toBeInTheDocument()
    // Fixture thread content is replaced by the backend thread.
    expect(screen.queryByText(/Pull the last 90 days of ad-set performance/)).toBeNull()
    // Server-derived progress replaces the fixture step list.
    expect(screen.getByText("Revise memo paragraph")).toBeInTheDocument()
    expect(screen.getByText("1 / 1")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull()
    expect(api.getWorkspaceProgress).toHaveBeenCalled()
  })

  it("posts composer messages to the backend for a live session", async () => {
    const api = backendApi()
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    await screen.findByText("Persisted candidate question")

    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "Follow-up from the composer" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(api.postWorkspaceMessage).toHaveBeenCalledWith("Follow-up from the composer")
    expect(screen.getByText("Follow-up from the composer")).toBeInTheDocument()
  })

  it("shows pending context, removes it, and binds the remaining order to a normal message", async () => {
    const api = backendApi()
    const first = pendingContext()
    const second = pendingContext({
      context_item_id: "22222222-2222-4222-8222-222222222222",
      source_content_hash: "3".repeat(64),
      resolved_quote: "assistant answer",
    })
    api.listWorkspaceContext = vi.fn()
      .mockResolvedValueOnce({ items: [first, second] })
      .mockResolvedValue({ items: [] })
    api.addWorkspaceContext = vi.fn().mockResolvedValue(first)
    api.removeWorkspaceContext = vi.fn().mockResolvedValue(first)

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    await screen.findByLabelText("Chat context")
    expect(screen.getByText("“Persisted”")).toBeInTheDocument()
    expect(screen.getByText("“assistant answer”")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Remove context from AI Assistant response: Persisted" }))
    await waitFor(() => expect(api.removeWorkspaceContext).toHaveBeenCalledWith(first.context_item_id))
    expect(screen.queryByText("“Persisted”")).toBeNull()

    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "Use this context" } })
    fireEvent.keyDown(input, { key: "Enter" })

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledWith(
      "Use this context",
      { context_item_ids: [second.context_item_id] },
    ))
    await waitFor(() => expect(screen.queryByLabelText("Chat context")).toBeNull())
  })

  it("retains pending context when message persistence fails", async () => {
    const api = backendApi()
    const item = pendingContext({
      resolved_quote: "Keep this after failure",
    })
    api.listWorkspaceContext = vi.fn().mockResolvedValue({ items: [item] })
    api.addWorkspaceContext = vi.fn().mockResolvedValue(item)
    api.removeWorkspaceContext = vi.fn().mockResolvedValue(item)
    api.postWorkspaceMessage = vi.fn().mockRejectedValue(new Error("Message persistence unavailable"))

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    await screen.findByText("“Keep this after failure”")
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: "This send will fail" } })
    fireEvent.keyDown(input, { key: "Enter" })

    // The pre-persist failure shows the candidate-safe send-failure strip, not
    // the raw thrown message, and the pending context survives for a retry.
    expect(
      await screen.findByText("Your message wasn't sent. Check your connection and try again."),
    ).toBeInTheDocument()
    expect(screen.queryByText("Message persistence unavailable")).toBeNull()
    expect(screen.getByText("“Keep this after failure”")).toBeInTheDocument()
  })

  it("keeps pending context out of a structured question answer", async () => {
    const api = backendApi()
    const question = {
      message_id: "question-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      role: "assistant",
      body: "Which approach?",
      metadata: {
        interaction_type: "question",
        question: {
          prompt: "Which approach?",
          options: [
            { id: "first", label: "First approach" },
            { id: "second", label: "Second approach" },
          ],
          allow_free_text: true,
        },
      },
      seq: 3,
      created_by_actor: "ai_assistant",
      created_at: "2026-07-05T10:01:00Z",
    }
    api.getWorkspaceConversation = vi.fn().mockResolvedValue({
      active_turn: null,
      items: [{ kind: "message", stream_position: 3, occurred_at: question.created_at, message: question }],
    })
    const item = pendingContext({
      resolved_quote: "Use later",
    })
    api.listWorkspaceContext = vi.fn().mockResolvedValue({ items: [item] })
    api.addWorkspaceContext = vi.fn().mockResolvedValue(item)
    api.removeWorkspaceContext = vi.fn().mockResolvedValue(item)

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    await screen.findByText("“Use later”")
    fireEvent.click(screen.getByRole("button", { name: "First approach" }))

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalledWith(
      "First approach",
      {
        interaction_type: "question_answer",
        question_message_id: "question-1",
        selected_option_id: "first",
        free_text: null,
      },
    ))
    expect(screen.getByText("“Use later”")).toBeInTheDocument()
  })

  it("marks the Try it send as the starting suggestion and keeps pending context out of it", async () => {
    vi.useFakeTimers()
    const api = buildCoworkApi()
    const item = pendingContext({ resolved_quote: "Use later" })
    api.listWorkspaceContext = vi.fn().mockResolvedValue({ items: [item] })
    api.addWorkspaceContext = vi.fn().mockResolvedValue(item)
    api.removeWorkspaceContext = vi.fn().mockResolvedValue(item)

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={{ ...active, messages: [] }} sessionId="session-1" api={api} />)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120_000)
    })
    fireEvent.click(screen.getByRole("button", { name: "Try it" }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })

    expect(api.postWorkspaceMessage).toHaveBeenCalledWith(
      "Briefly describe each attached source in 1-2 sentences",
      { interaction_type: "starting_suggestion" },
    )
    expect(screen.getByText("“Use later”")).toBeInTheDocument()
  })

  it("adds an assistant selection, announces its chip, and focuses the composer", async () => {
    const api = backendApi()
    const listWorkspaceContext = vi.fn().mockResolvedValue({ items: [] })
    api.listWorkspaceContext = listWorkspaceContext
    api.removeWorkspaceContext = vi.fn()
    api.addWorkspaceContext = vi.fn().mockImplementation(async (input) => pendingContext({
      context_item_id: input.context_item_id,
      source_id: input.source_id,
      source_content_hash: input.source_content_hash,
      segments: input.segments,
      resolved_quote: "assistant",
    }))

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    const assistantText = await screen.findByText("Persisted assistant answer")
    await waitFor(() => expect(listWorkspaceContext).toHaveBeenCalled())
    const range = document.createRange()
    range.setStart(assistantText.firstChild!, 10)
    range.setEnd(assistantText.firstChild!, 19)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    fireEvent.pointerUp(assistantText)
    fireEvent.click(await screen.findByRole("button", { name: "Add to chat" }))

    expect(await screen.findByText("“assistant”")).toBeInTheDocument()
    expect(api.addWorkspaceContext).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: "assistant_message",
      source_id: "msg-2",
      source_revision_id: null,
      segments: [expect.objectContaining({
        text_node_id: "message-body",
        start_utf16: 10,
        end_utf16: 19,
      })],
    }))
    await waitFor(() => expect(screen.getByLabelText("Ask the AI Assistant")).toHaveFocus())
  })

  // The workspace's own writes keep the cached context current, so a tab switch
  // re-reads nothing, and a failed read there cannot replace loaded chips with
  // the unavailable alert.
  it("keeps loaded chat context when the window regains focus", async () => {
    const api = backendApi()
    const item = pendingContext({ resolved_quote: "Keep after focus" })
    const listWorkspaceContext = vi.fn()
      .mockResolvedValueOnce({ items: [item] })
      .mockRejectedValue(new TypeError("Failed to fetch"))
    api.listWorkspaceContext = listWorkspaceContext
    api.addWorkspaceContext = vi.fn()
    api.removeWorkspaceContext = vi.fn()

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)
    await screen.findByText("“Keep after focus”")
    expect(listWorkspaceContext).toHaveBeenCalledTimes(1)

    await act(async () => {
      fireEvent(window, new Event("visibilitychange"))
      // Let a focus refetch, if one starts, settle and render.
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(screen.queryByText("Chat context is unavailable. Reload the workspace and try again.")).toBeNull()
    expect(listWorkspaceContext).toHaveBeenCalledTimes(1)
    expect(screen.getByText("“Keep after focus”")).toBeInTheDocument()
  })
})

describe("Cowork Workspace — assistant refresh connection failure", () => {
  it("keeps the last validated workspace and exposes one inline Retry", async () => {
    const artifact = {
      artifact_id: "art-live-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "live-ranking.csv",
      status: "candidate_owned",
      latest_revision_id: "rev-1",
      latest_revision: null,
      created_by_actor: "candidate",
      created_at: "2026-07-05T10:00:00Z",
      updated_at: "2026-07-05T10:05:00Z",
    }
    const message = {
      message_id: "m-live-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      role: "candidate",
      body: "Persisted candidate line",
      metadata: {},
      seq: 1,
      created_by_actor: "candidate",
      created_at: "2026-07-05T10:00:00Z",
    }
    const api = buildCoworkApi({
      // First poll succeeds, every later poll fails.
      listWorkspaceArtifacts: vi
        .fn()
        .mockResolvedValueOnce({ items: [artifact] })
        .mockRejectedValue(new Error("network down")),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [message] }),
    })
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} sessionId="session-1" api={api} />)

    // Prior success: the live artifact, message, and composer render.
    expect(await screen.findByText("live-ranking.csv")).toBeInTheDocument()
    expect(screen.getByText("Persisted candidate line")).toBeInTheDocument()
    const input = screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement

    // A composer send triggers an assistant-scoped refresh. Connection failure
    // stays explicit and retryable without replacing the validated workspace.
    fireEvent.change(input, { target: { value: "ping" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The AI Assistant couldn’t respond.",
    )
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1)
    expect(screen.getByText("live-ranking.csv")).toBeInTheDocument()
    expect(screen.getByText("Persisted candidate line")).toBeInTheDocument()
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
  })
})

describe("Cowork Workspace — free panel resize", () => {
  // react-resizable-panels is mocked, so resize is verified at the props level:
  // every divider carries a pixel floor (v4 numeric sizes are pixels)
  // and no maximum cap, and the drag handles render.
  it("gives every shell divider a pixel minimum and no maximum cap", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)

    const sizes = {
      "resizable-panel-task": { def: "18%", min: "220" },
      "resizable-panel-conversation": { def: "60%", min: "320" },
      "resizable-panel-files": { def: "22%", min: "192" },
    }
    for (const [testId, { def, min }] of Object.entries(sizes)) {
      const panel = screen.getByTestId(testId)
      expect(panel).toHaveAttribute("data-default-size", def)
      expect(panel).toHaveAttribute("data-min-size", min)
      expect(panel).not.toHaveAttribute("data-max-size")
    }

    expect(screen.getByLabelText("Resize task and conversation")).toBeInTheDocument()
    expect(screen.getByLabelText("Resize conversation and files")).toBeInTheDocument()
  })

  it("wires the active file as a fourth peer panel with proportional defaults and pixel minimums", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-source-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "01_intake_form/pro_intake_form.csv",
      status: "source",
      latest_revision_id: "rev-source-1",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-source-1",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-source-1",
          parent_revision_id: null,
          revision_number: 1,
          content: "The intake lists the deadline as September 12.",
          content_hash: "sha256:source",
          metadata: { path: "01_intake_form/pro_intake_form.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("pro_intake_form.csv"))
    await screen.findByTestId("resizable-panel-active-file")

    const navigator = screen.getByTestId("resizable-panel-files")
    expect(navigator).toHaveAttribute("data-default-size", "13%")
    expect(navigator).toHaveAttribute("data-min-size", "192")
    expect(navigator).not.toHaveAttribute("data-max-size")
    const activeFile = screen.getByTestId("resizable-panel-active-file")
    expect(activeFile).toHaveAttribute("data-default-size", "38%")
    expect(activeFile).toHaveAttribute("data-min-size", "320")
    expect(activeFile).not.toHaveAttribute("data-max-size")
    // Opening the preview rebalances the peers for a readable reading measure:
    // task and conversation give up width so the preview opens wide, and the
    // low files floor lets a preview-widening drag cascade into conversation.
    expect(screen.getByTestId("resizable-panel-task")).toHaveAttribute("data-default-size", "16%")
    expect(screen.getByTestId("resizable-panel-conversation")).toHaveAttribute("data-default-size", "33%")
    expect(screen.getByTestId("resizable-panel-conversation")).toHaveAttribute("data-min-size", "320")

    const peerGroup = screen.getByTestId("resizable-panel-task").parentElement
    expect(screen.getByTestId("resizable-panel-conversation").parentElement).toBe(peerGroup)
    expect(navigator.parentElement).toBe(peerGroup)
    expect(activeFile.parentElement).toBe(peerGroup)
    expect(screen.getByLabelText("Resize file navigator and active file")).toBeInTheDocument()
  })

  it("opens a deck with the file pane at half the workspace, under its own panel id", async () => {
    const revision = {
      revision_id: "rev-deck-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_id: "artifact-deck-1",
      parent_revision_id: null,
      revision_number: 1,
      content_hash: "sha256:deck",
      metadata: { path: "outputs/q3-plan.html", content_mode: "deck_html_v1" },
      created_by_actor: "ai_assistant",
      created_from_changeset_id: null,
      created_at: "2026-07-09T14:05:00Z",
    }
    const deckArtifact = {
      artifact_id: "artifact-deck-1",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "html",
      title: "outputs/q3-plan.html",
      status: "active",
      latest_revision_id: "rev-deck-1",
      latest_revision: revision,
      created_by_actor: "ai_assistant",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    // The detail read never settles, so the size comes from the file list alone.
    const getWorkspaceArtifact = vi.fn(() => new Promise<never>(() => {}))
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [deckArtifact] }),
      getWorkspaceArtifact,
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    const row = await screen.findByRole("button", { name: "Open q3-plan.html" })
    expect(within(row).getByLabelText("Deck")).toBeInTheDocument()
    fireEvent.click(row)

    const deckPanel = await screen.findByTestId("resizable-panel-active-deck")
    expect(getWorkspaceArtifact).toHaveBeenCalledWith("artifact-deck-1")
    expect(screen.queryByTestId("resizable-panel-active-file")).toBeNull()
    expect(deckPanel).toHaveAttribute("data-default-size", "50%")
    expect(deckPanel).toHaveAttribute("data-min-size", "320")
    expect(screen.getByTestId("resizable-panel-task")).toHaveAttribute("data-default-size", "14%")
    expect(screen.getByTestId("resizable-panel-conversation")).toHaveAttribute("data-default-size", "23%")
    expect(screen.getByTestId("resizable-panel-files")).toHaveAttribute("data-default-size", "13%")
  })

  it("collapses and reopens the files panel through the toggle (collapsible contract)", () => {
    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={active} />)
    const filesPanel = screen.getByTestId("resizable-panel-files")
    expect(filesPanel).toHaveAttribute("data-collapsible", "true")
    expect(filesPanel).toHaveAttribute("data-collapsed-size", "0%")

    panelRefs.controls.files.collapse.mockClear()
    panelRefs.controls.files.expand.mockClear()

    // "Hide Files" drives filesPanelRef.current.collapse() — the FILES control
    // specifically, not the task or navigator panels.
    fireEvent.click(screen.getByRole("button", { name: "Hide Files" }))
    expect(panelRefs.controls.files.collapse).toHaveBeenCalledTimes(1)
    expect(panelRefs.controls.task.collapse).not.toHaveBeenCalled()
    expect(panelRefs.controls.activeFile.collapse).not.toHaveBeenCalled()

    // "Files" drives filesPanelRef.current.expand() back open.
    fireEvent.click(screen.getByRole("button", { name: "Files" }))
    expect(panelRefs.controls.files.expand).toHaveBeenCalledTimes(1)
    expect(panelRefs.controls.task.expand).not.toHaveBeenCalled()
    expect(panelRefs.controls.activeFile.expand).not.toHaveBeenCalled()
  })

  it("keeps the panel toggle working in both directions while a file preview is open", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-toggle",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "sources/schedule.csv",
      status: "source",
      latest_revision_id: "rev-toggle",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-toggle",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-toggle",
          parent_revision_id: null,
          revision_number: 1,
          content: "day,hours\nMon,8",
          content_hash: "sha256:toggle",
          metadata: { path: "sources/schedule.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("schedule.csv"))
    await screen.findByTestId("cowork-file-viewer")

    // Regression: opening a file used to disable the toggle, stranding the panel
    // open. It must stay a true open<->close toggle with a file open.
    const hide = screen.getByRole("button", { name: "Hide Files" })
    expect(hide).toBeEnabled()
    panelRefs.controls.files.collapse.mockClear()
    panelRefs.controls.files.expand.mockClear()
    fireEvent.click(hide)
    expect(panelRefs.controls.files.collapse).toHaveBeenCalledTimes(1)
    // Hiding the file-list rail must not tear down the open preview: the preview
    // and its resize handle are gated on an open file, not on the rail's state,
    // so a drag or toggle that collapses the rail can never unmount the handle
    // being dragged (the setPointerCapture / corrupted-layout regression).
    expect(screen.getByTestId("cowork-file-viewer")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Files" }))
    expect(panelRefs.controls.files.expand).toHaveBeenCalledTimes(1)
  })

  it("does not resurrect a preview closed with the X when the panel is collapsed then reopened", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-resurrect",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "sources/schedule.csv",
      status: "source",
      latest_revision_id: "rev-r",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-r",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-resurrect",
          parent_revision_id: null,
          revision_number: 1,
          content: "day,hours\nMon,8",
          content_hash: "sha256:r",
          metadata: { path: "sources/schedule.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)
    fireEvent.click(await screen.findByText("schedule.csv"))
    await screen.findByTestId("cowork-file-viewer")

    // Close the preview with the X, then collapse and reopen the panel.
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Hide Files" }))
    fireEvent.click(screen.getByRole("button", { name: "Files" }))

    // Reopen lands on the file list, not the resurrected preview.
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    expect(screen.getByRole("button", { name: "Open schedule.csv" })).toBeInTheDocument()
  })

  it("does not rehydrate a preview closed with the X when a turn writes the file, and reopen shows fresh content", async () => {
    const outputBase = {
      artifact_id: "artifact-apply",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "outputs/schedule.csv",
      status: "candidate_owned",
      created_by_actor: "candidate",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const revision = (revisionId: string, cell: string) => ({
      revision_id: revisionId,
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_id: "artifact-apply",
      parent_revision_id: null,
      revision_number: revisionId === "rev-a" ? 1 : 2,
      content: `day,hours\nMon,${cell}`,
      content_hash: `sha256:${revisionId}`,
      metadata: { path: "outputs/schedule.csv" },
      created_by_actor: revisionId === "rev-a" ? "candidate" : "ai_assistant",
      created_from_changeset_id: revisionId === "rev-a" ? null : "cs-apply",
      created_at: "2026-07-09T14:05:00Z",
    })
    const output = { ...outputBase, latest_revision_id: "rev-a", latest_revision: revision("rev-a", "8") }
    const updatedOutput = { ...outputBase, latest_revision_id: "rev-b", latest_revision: revision("rev-b", "99") }
    const appliedChangeSet = {
      changeset_id: "cs-apply",
      tenant_id: "tenant-a",
      session_id: "session-1",
      status: "applied" as const,
      summary: "Update the schedule",
      rationale: "Bump Monday hours.",
      operations: [
        {
          operation_type: "update_artifact",
          target_artifact_id: "artifact-apply",
          target_artifact_type: "csv",
          base_revision_id: "rev-a",
          operation_payload: {},
          before_preview: "Mon,8",
          after_preview: "Mon,99",
          summary: "Bump Monday hours",
        },
      ],
      created_by_actor: "ai_assistant",
      supersedes_changeset_id: null,
      apply_error_code: null,
      created_at: "2026-07-09T14:06:00Z",
      decided_at: "2026-07-09T14:07:00Z",
      applied_at: "2026-07-09T14:07:00Z",
    }
    let applied = false
    const getWorkspaceArtifact = vi.fn().mockImplementation(async () => (applied ? updatedOutput : output))
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockImplementation(async () => ({ items: [applied ? updatedOutput : output] })),
      getWorkspaceArtifact,
      getActiveChangeSet: vi.fn().mockImplementation(async () => ({ changeset: applied ? appliedChangeSet : null })),
      assistantTurn: vi.fn().mockImplementation(async () => {
        applied = true
        return { kind: "change_set", changeset: appliedChangeSet }
      }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

    // Open the output, read the pre-turn cell, then close the preview with the X.
    fireEvent.click(await screen.findByRole("button", { name: "Open schedule.csv" }))
    expect(await screen.findByRole("cell", { name: "8" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)

    // A turn writes the closed file and settles while the preview is closed.
    const input = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(input, { target: { value: "Bump Monday hours." } })
    fireEvent.keyDown(input, { key: "Enter" })
    expect(await screen.findByText("Spreadsheet · Updated")).toBeInTheDocument()

    // (a) The settled turn must not resurrect the closed preview, and must not
    // re-fetch the closed artifact behind the scenes.
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(1)

    // (b) An explicit reopen fetches the fresh revision, never the stale cache.
    const rail = screen.getByRole("complementary", { name: "Files & activity" })
    fireEvent.click(within(rail).getByRole("button", { name: "Open schedule.csv" }))
    expect(await screen.findByRole("cell", { name: "99" })).toBeInTheDocument()
    expect(screen.queryByRole("cell", { name: "8" })).toBeNull()
    expect(getWorkspaceArtifact).toHaveBeenCalledTimes(2)
  })

  it("labels file cards and the viewer header by basename, with location left to the folder rows", async () => {
    const sourceArtifact = {
      artifact_id: "artifact-basename",
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_type: "csv",
      title: "04_contacts/bowers_contacts.csv",
      status: "source",
      latest_revision_id: "rev-basename",
      latest_revision: null,
      created_by_actor: "system",
      created_at: "2026-07-09T14:00:00Z",
      updated_at: "2026-07-09T14:05:00Z",
    }
    const api = buildCoworkApi({
      listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [sourceArtifact] }),
      getWorkspaceArtifact: vi.fn().mockResolvedValue({
        ...sourceArtifact,
        latest_revision: {
          revision_id: "rev-basename",
          tenant_id: "tenant-a",
          session_id: "session-1",
          artifact_id: "artifact-basename",
          parent_revision_id: null,
          revision_number: 1,
          content: "name\nDana Whitfield",
          content_hash: "sha256:basename",
          metadata: { path: "04_contacts/bowers_contacts.csv" },
          created_by_actor: "system",
          created_from_changeset_id: null,
          created_at: "2026-07-09T14:05:00Z",
        },
      }),
      getActiveChangeSet: vi.fn().mockResolvedValue({ changeset: null }),
      listWorkspaceMessages: vi.fn().mockResolvedValue({ items: [] }),
      getWorkspaceProgress: vi.fn().mockResolvedValue({ steps: [], time_remaining_minutes: null, timebox_deadline_at: null, deliverables: backendDeliverables(empty.task.deliverables) }),
      postWorkspaceMessage: vi.fn(),
    })

    render(<CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} />)

    // The card shows the basename; the folder row conveys location; the full path
    // never renders as a single label.
    expect(await screen.findByText("bowers_contacts.csv")).toBeInTheDocument()
    expect(screen.getByText("04_contacts")).toBeInTheDocument()
    expect(screen.queryByText("04_contacts/bowers_contacts.csv")).toBeNull()

    fireEvent.click(screen.getByText("bowers_contacts.csv"))
    // Viewer header: basename heading, and no duplicated path subtitle.
    expect(await screen.findByRole("heading", { name: "bowers_contacts.csv" })).toBeInTheDocument()
    expect(screen.queryByText("04_contacts/bowers_contacts.csv")).toBeNull()
  })
})
