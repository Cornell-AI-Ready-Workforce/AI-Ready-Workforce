/**
 * Operational performance measurements of the Candidate Workspace
 * (lib/aiw/performance): its load, a file open, a save, and a tab switch, each
 * through the workspace's own controls, with the batch the page sends when the
 * candidate leaves it.
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import { installPerformanceReporting, markNavigationStart } from "@/lib/aiw/performance"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

const empty = buildCoworkSnapshot("empty")
const TRACE_PARENT = /^00-[0-9a-f]{32}-[0-9a-f]{16}-00$/

type Measurement = { operation: string; duration_ms: number; outcome: string; trace_parent?: string }

// The poll's copy of a file (L184), as the workspace tests shape it.
function polledFile(artifactId: string, title: string, content: string | null = "Polled body", revision = 1) {
  return {
    artifact_id: artifactId,
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_type: "markdown",
    title,
    status: "active",
    latest_revision_id: `rev-${artifactId}-${revision}`,
    latest_revision: content === null
      ? null
      : {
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

function filesApi(files: ReturnType<typeof polledFile>[], overrides: Parameters<typeof buildCoworkApi>[0] = {}) {
  return buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: files }),
    // Never settles unless a test says so: nothing on screen may wait on it.
    getWorkspaceArtifact: vi.fn(() => new Promise<never>(() => {})),
    listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [] }),
    getWorkspaceProgress: vi.fn().mockResolvedValue({
      steps: [],
      time_remaining_minutes: null,
      timebox_deadline_at: null,
      deliverables: empty.task.deliverables.map((deliverable) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: deliverable.selectedArtifactId,
        selected_artifact_title: deliverable.selectedArtifactTitle,
        eligible_artifact_ids: deliverable.eligibleArtifactIds,
        linked_elsewhere: [],
      })),
    }),
    ...overrides,
  })
}

function workspace(api: ReturnType<typeof filesApi>, { directEditEnabled = false, measureLoad = false } = {}) {
  return <CoworkWorkspace feedbackCondition="ai_feedback" snapshot={empty} sessionId="session-1" api={api} directEditEnabled={directEditEnabled} measureLoad={measureLoad} />
}

function renderFiles(
  files: ReturnType<typeof polledFile>[],
  overrides: Parameters<typeof buildCoworkApi>[0] = {},
  options: { directEditEnabled?: boolean } = {},
) {
  const api = filesApi(files, overrides)
  render(workspace(api, options))
  return api
}

// The measurement ends in a task after the frame that paints its content;
// this resolves after that task.
function afterNextPaint() {
  return new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)))
}

// The candidate leaves the page: the queue is sent at once.
function sentMeasurements(operation: string): Measurement[] {
  window.dispatchEvent(new Event("pagehide"))
  return vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => url === "/api/telemetry/performance")
    .flatMap(([, init]) => (JSON.parse(String(init?.body)) as { measurements: Measurement[] }).measurements)
    .filter((measurement) => measurement.operation === operation)
}

// The trace a client call carried: a trailing traceparent, or its options' one.
function traceOf(call: unknown[] | undefined): string | undefined {
  const last = call?.at(-1)
  return typeof last === "string" ? last : (last as { traceParent?: string } | undefined)?.traceParent
}

const loadTraces = (api: ReturnType<typeof filesApi>) =>
  [api.listWorkspaceArtifacts, api.getWorkspaceConversation, api.getWorkspaceProgress].flatMap((read) =>
    vi.mocked(read).mock.calls.map((call) => call[1]),
  )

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
  // Sends and clears whatever a test left waiting.
  window.dispatchEvent(new Event("pagehide"))
  vi.unstubAllGlobals()
})

describe("Cowork Workspace — load measurement", () => {
  it("measures the first load to the shown workspace, with one trace across its three reads", async () => {
    const api = filesApi([polledFile("artifact-plan", "plan.md")])
    render(workspace(api, { measureLoad: true }))

    expect(await screen.findByRole("button", { name: "Open plan.md" })).toBeEnabled()
    await afterNextPaint()

    const [traceParent, ...others] = loadTraces(api)
    expect(traceParent).toMatch(TRACE_PARENT)
    expect(others).toEqual([traceParent, traceParent])
    expect(sentMeasurements("workspace.ready")).toEqual([
      { operation: "workspace.ready", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok", trace_parent: traceParent },
    ])
  })

  it("reports a first load that fails as an error, and its Retry carries no trace", async () => {
    const api = filesApi([], {
      listWorkspaceArtifacts: vi.fn()
        .mockRejectedValueOnce(new CandidateApiError("The assessment service is temporarily unavailable.", 503, "unavailable"))
        .mockResolvedValue({ items: [] }),
    })
    render(workspace(api, { measureLoad: true }))

    expect(await screen.findByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    await afterNextPaint()
    const [measurement] = sentMeasurements("workspace.ready")
    expect(measurement).toMatchObject({ operation: "workspace.ready", outcome: "error" })
    expect(measurement.trace_parent).toBe(vi.mocked(api.listWorkspaceArtifacts).mock.calls[0][1])

    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull())
    expect(vi.mocked(api.listWorkspaceArtifacts).mock.calls[1][1]).toBeUndefined()
  })

  it("measures a later visit that shows the cached workspace, and the refetch behind it carries no trace", async () => {
    const api = filesApi([polledFile("artifact-plan", "plan.md")])
    const { rerender } = render(workspace(api, { measureLoad: true }))
    await screen.findByRole("button", { name: "Open plan.md" })
    await afterNextPaint()
    const [firstTrace] = loadTraces(api)

    // The candidate leaves and comes back two hours later; the QueryClient
    // keeps the workspace. The visit is timed from its own navigation.
    rerender(<p>Elsewhere</p>)
    const now = performance.now.bind(performance)
    vi.spyOn(performance, "now").mockImplementation(() => now() + 7_200_000)
    markNavigationStart()
    rerender(workspace(api, { measureLoad: true }))
    expect(screen.getByRole("button", { name: "Open plan.md" })).toBeEnabled()
    await waitFor(() => expect(api.listWorkspaceArtifacts).toHaveBeenCalledTimes(2))
    await afterNextPaint()

    expect(loadTraces(api).filter((trace) => trace !== firstTrace)).toEqual([undefined, undefined, undefined])
    expect(sentMeasurements("workspace.ready")).toEqual([
      { operation: "workspace.ready", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok", trace_parent: firstTrace },
      { operation: "workspace.ready", duration_ms: expect.toSatisfy((ms: number) => ms < 60_000), ended_at_ms: expect.any(Number), outcome: "ok" },
    ])
    // Back on the real clock, for the page state the next tests share.
    vi.restoreAllMocks()
    markNavigationStart()
  })

  it("cancels a load the candidate leaves during its first reads", async () => {
    const api = filesApi([], { listWorkspaceArtifacts: vi.fn(() => new Promise<never>(() => {})) })
    const { unmount } = render(workspace(api, { measureLoad: true }))
    await waitFor(() => expect(api.listWorkspaceArtifacts).toHaveBeenCalled())

    unmount()
    await Promise.resolve()

    expect(sentMeasurements("workspace.ready")).toEqual([
      {
        operation: "workspace.ready",
        duration_ms: expect.any(Number),
        ended_at_ms: expect.any(Number),
        outcome: "cancelled",
        trace_parent: vi.mocked(api.listWorkspaceArtifacts).mock.calls[0][1],
      },
    ])
  })

  it("does not measure a load it was not asked to, and its reads carry no trace", async () => {
    const api = renderFiles([polledFile("artifact-plan", "plan.md")])
    await screen.findByRole("button", { name: "Open plan.md" })
    await afterNextPaint()

    expect(loadTraces(api)).toEqual([undefined, undefined, undefined])
    expect(sentMeasurements("workspace.ready")).toEqual([])
  })
})

describe("Cowork Workspace — file open measurement", () => {
  it("ends once the polled content is on screen, before the detail read settles, with one trace across the open's reads", async () => {
    const api = renderFiles([polledFile("artifact-plan", "plan.md")])

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    expect(await screen.findByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    await afterNextPaint()

    const traceParent = traceOf(vi.mocked(api.getWorkspaceArtifact!).mock.calls[0])
    expect(traceParent).toMatch(TRACE_PARENT)
    expect(traceOf(vi.mocked(api.listWorkspaceArtifactRevisions!).mock.calls[0])).toBe(traceParent)
    expect(sentMeasurements("workspace.file")).toEqual([
      { operation: "workspace.file", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok", trace_parent: traceParent },
    ])
  })

  it("reports an open whose detail read fails as an error", async () => {
    const api = renderFiles([polledFile("artifact-new", "new.md", null)], {
      getWorkspaceArtifact: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    })

    fireEvent.click(await screen.findByRole("button", { name: "Open new.md" }))
    expect(await screen.findByText(/Couldn.t open this file/)).toBeInTheDocument()
    await afterNextPaint()

    expect(sentMeasurements("workspace.file")).toEqual([
      {
        operation: "workspace.file",
        duration_ms: expect.any(Number),
        ended_at_ms: expect.any(Number),
        outcome: "error",
        trace_parent: traceOf(vi.mocked(api.getWorkspaceArtifact!).mock.calls[0]),
      },
    ])
  })

  it("cancels an open the candidate leaves for another file, and keeps the two traces apart", async () => {
    const api = renderFiles([polledFile("artifact-new", "new.md", null), polledFile("artifact-plan", "plan.md")])

    fireEvent.click(await screen.findByRole("button", { name: "Open new.md" }))
    expect(screen.getByText("Opening file…")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(screen.getByTestId("cowork-file-viewer")).toHaveTextContent("Polled body")
    await afterNextPaint()

    const [first, second] = vi.mocked(api.getWorkspaceArtifact!).mock.calls.map(traceOf)
    expect(first).not.toBe(second)
    expect(sentMeasurements("workspace.file")).toEqual([
      { operation: "workspace.file", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "cancelled", trace_parent: first },
      { operation: "workspace.file", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok", trace_parent: second },
    ])
  })
})

describe("Cowork Workspace — save measurement", () => {
  it("ends a save on the stored revision, and reports a failed save as an error", async () => {
    const saveWorkspaceArtifactRevision = vi
      .fn()
      .mockResolvedValueOnce({ artifact: polledFile("artifact-plan", "plan.md", "Saved draft", 2) })
      .mockRejectedValueOnce(new CandidateApiError("The workspace request could not be completed.", 503, "candidate_request_failed"))
    renderFiles([polledFile("artifact-plan", "plan.md")], { saveWorkspaceArtifactRevision }, { directEditEnabled: true })

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    const viewer = screen.getByTestId("cowork-file-viewer")
    fireEvent.click(within(viewer).getByRole("button", { name: "Edit" }))
    const editor = within(viewer).getByRole("textbox", { name: "Work for plan.md" })
    fireEvent.change(editor, { target: { value: "Saved draft" } })
    fireEvent.click(within(viewer).getByRole("button", { name: /^Save/ }))
    expect(await within(viewer).findByText("Saved as revision 2")).toBeInTheDocument()

    fireEvent.change(editor, { target: { value: "Second draft" } })
    fireEvent.click(within(viewer).getByRole("button", { name: /^Save/ }))
    expect(await within(viewer).findByRole("button", { name: /^Retry Save/ })).toBeInTheDocument()

    const [savedTrace, failedTrace] = saveWorkspaceArtifactRevision.mock.calls.map(traceOf)
    expect(savedTrace).toMatch(TRACE_PARENT)
    expect(failedTrace).toMatch(TRACE_PARENT)
    expect(failedTrace).not.toBe(savedTrace)
    expect(sentMeasurements("workspace.save")).toEqual([
      { operation: "workspace.save", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok", trace_parent: savedTrace },
      { operation: "workspace.save", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "error", trace_parent: failedTrace },
    ])
  })
})

describe("Cowork Workspace — tab switch measurement", () => {
  it("ends once the chosen tab is on screen, and cancels a switch a newer one replaces before it shows", async () => {
    const plan = polledFile("artifact-plan", "plan.md")
    renderFiles([plan], { listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [plan.latest_revision] }) })

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    const viewer = screen.getByTestId("cowork-file-viewer")
    fireEvent.click(within(viewer).getByRole("button", { name: "History" }))
    expect(await within(viewer).findByText(/Revision 1/)).toBeInTheDocument()
    await afterNextPaint()
    // Preview commits, then History replaces it before the next paint.
    fireEvent.click(within(viewer).getByRole("button", { name: "History" }))
    fireEvent.click(within(viewer).getByRole("button", { name: "History" }))
    await afterNextPaint()

    expect(sentMeasurements("workspace.tab")).toEqual([
      { operation: "workspace.tab", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok" },
      { operation: "workspace.tab", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "cancelled" },
      { operation: "workspace.tab", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "ok" },
    ])
  })

  it("cancels a switch whose pane another file replaces or Close removes before the switch is painted", async () => {
    renderFiles([polledFile("artifact-plan", "plan.md"), polledFile("artifact-notes", "notes.md")])

    fireEvent.click(await screen.findByRole("button", { name: "Open plan.md" }))
    fireEvent.click(within(screen.getByTestId("cowork-file-viewer")).getByRole("button", { name: "History" }))
    fireEvent.click(screen.getByRole("button", { name: "Open notes.md" }))
    fireEvent.click(within(screen.getByTestId("cowork-file-viewer")).getByRole("button", { name: "History" }))
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    await afterNextPaint()

    expect(sentMeasurements("workspace.tab")).toEqual([
      { operation: "workspace.tab", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "cancelled" },
      { operation: "workspace.tab", duration_ms: expect.any(Number), ended_at_ms: expect.any(Number), outcome: "cancelled" },
    ])
  })
})
