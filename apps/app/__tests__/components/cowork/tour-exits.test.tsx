/**
 * The Task 1 tour ends only at its last step or at the server's tour limit
 * (L751). A reload during it shows it again from the first step, and while it
 * runs nothing in reach removes it or its anchor: Files cannot be hidden, the
 * open file cannot be closed on a do-it step, and the composer, the deliverable
 * links and Submit are inert. All of it lifts when either end comes. The file
 * the tour opened closes once the tour leaves its edit step, so the task starts
 * with no file open.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import type { ReactNode } from "react"

import { finishTour } from "@/__tests__/components/cowork/finish-tour"
import { buildCoworkApi, buildCoworkSnapshot, served } from "@/__tests__/factories/cowork-workspace"
import { COMPOSER_STEP_TEXT } from "@/components/candidate/cowork/cowork-tour"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

// Lets a test hold the viewer code's load, which the tour awaits before it opens the file.
const viewerLoad = vi.hoisted(() => ({ hold: null as Promise<void> | null }))
vi.mock("@/components/candidate/cowork/load-file-viewer-pane", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/components/candidate/cowork/load-file-viewer-pane")>()
  return {
    ...actual,
    loadFileViewerPane: async () => {
      await viewerLoad.hold
      return actual.loadFileViewerPane()
    },
  }
})

afterEach(() => {
  cleanup()
  window.localStorage.clear()
  serverDeadline = null
  viewerLoad.hold = null
})

const SEEN_KEY = "aiw:cowork-tour-seen:session-1"
const createdAt = "2026-07-05T10:00:00Z"
const EDIT_STEP = "You can make changes manually too! Try typing something."

// The output the open and edit steps demonstrate.
const output = served({
  artifact_id: "artifact-plan",
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_type: "markdown",
  title: "plan.md",
  status: "active",
  latest_revision_id: "artifact-plan-rev",
  latest_revision: {
    revision_id: "artifact-plan-rev",
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_id: "artifact-plan",
    parent_revision_id: null,
    revision_number: 1,
    content: "Plan body",
    content_hash: "p".repeat(64),
    metadata: { path: "outputs/plan.md" },
    created_by_actor: "system",
    created_from_changeset_id: null,
    created_at: createdAt,
  },
  created_by_actor: "system",
  created_at: createdAt,
  updated_at: createdAt,
})

// The server's timebox anchor as the progress poll reports it: null while the
// tour defers the timer, the deadline once the server anchors it.
let serverDeadline: string | null = null

// primaryIsOutput: the brief's primary source link opens the tour's output, so
// the candidate can open it while Files is hidden, before the tour mounts.
function renderWorkspace({ primaryIsOutput = false } = {}) {
  const base = buildCoworkSnapshot("empty")
  const snapshot = primaryIsOutput ? { ...base, task: { ...base.task, primarySource: { materialId: "plan-material", label: "the plan" } } } : base
  const listed = primaryIsOutput
    ? { ...output, latest_revision: { ...output.latest_revision!, metadata: { ...output.latest_revision!.metadata, material_id: "plan-material" } } }
    : output
  const api = buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [listed] }),
    getWorkspaceArtifact: vi.fn().mockResolvedValue(listed),
    saveWorkspaceArtifactRevision: vi.fn(),
    selectWorkspaceDeliverable: vi.fn(),
  })
  const progress = api.getWorkspaceProgress
  api.getWorkspaceProgress = vi.fn(async (...args: Parameters<typeof progress>) => ({
    ...(await progress(...args)),
    time_remaining_minutes: serverDeadline ? 27 : null,
    timebox_deadline_at: serverDeadline,
  }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } })
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  }
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={{ ...snapshot, messages: [] }}
      sessionId="session-1"
      api={api}
      onSubmit={vi.fn().mockResolvedValue({ ok: true })}
      attemptOneTourSeenKey={SEEN_KEY}
      directEditEnabled
    />,
    { wrapper: Wrapper },
  )
  return queryClient
}

const tourPopup = () => screen.getByRole("dialog", { name: "Workspace tour" })
const closeFile = () => screen.getByRole("button", { name: "Close file" })
const inert = (element: Element) => element.closest("[inert]") !== null

// Two pointer steps, then the open step, which waits on the candidate's click.
async function reachOpenStep() {
  fireEvent.click(await screen.findByRole("button", { name: "Next" }))
  fireEvent.click(screen.getByRole("button", { name: "Next" }))
  await screen.findByText("Click plan.md to open it.")
}

// The open step's row, its Next, the edit step's typing, then the steps to Done.
async function walkRestOfTour() {
  fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
  fireEvent.click(await within(tourPopup()).findByRole("button", { name: "Next" }))
  await screen.findByText(EDIT_STEP)
  fireEvent.change(screen.getByRole("textbox", { name: "Work for plan.md" }), { target: { value: "Plan body, typed" } })
  await finishTour()
}

describe("Task 1 tour exits (L751)", () => {
  it("shows the tour again from its first step after a reload during it", async () => {
    renderWorkspace()
    fireEvent.click(await screen.findByRole("button", { name: "Next" }))
    expect(within(tourPopup()).getByText(/^2 of \d+$/)).toBeInTheDocument()

    cleanup()
    renderWorkspace()

    expect(await screen.findByText("Read the task here.")).toBeInTheDocument()
    expect(within(tourPopup()).getByText(/^1 of \d+$/)).toBeInTheDocument()
    expect(window.localStorage.getItem(SEEN_KEY)).toBeNull()
  })

  it("writes the seen flag when the last step is finished, and the tour does not show again", async () => {
    renderWorkspace()
    await reachOpenStep()
    await walkRestOfTour()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")

    cleanup()
    renderWorkspace()

    await screen.findByRole("button", { name: "Open plan.md" })
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("keeps Files open while the tour runs", async () => {
    renderWorkspace()
    await reachOpenStep()

    const toggle = screen.getByRole("button", { name: "Hide Files" })
    expect(toggle).toBeDisabled()
    expect(toggle).toHaveAttribute("aria-expanded", "true")
    // No separator can collapse the panel: it is not collapsible.
    expect(screen.getByTestId("resizable-panel-files")).not.toHaveAttribute("data-collapsible")
    fireEvent.click(toggle)
    expect(screen.getByText("Click plan.md to open it.")).toBeInTheDocument()

    await walkRestOfTour()
    expect(screen.getByRole("button", { name: "Hide Files" })).toBeEnabled()
    expect(screen.getByTestId("resizable-panel-files")).toHaveAttribute("data-collapsible", "true")
  })

  it("keeps the composer, the deliverable links and Submit inert while the tour runs", async () => {
    renderWorkspace()
    await reachOpenStep()

    const composer = screen.getByLabelText("Ask the AI Assistant")
    const link = screen.getAllByRole("button", { name: /^Link an artifact to / })[0]
    const submit = screen.getByRole("button", { name: "Submit" })
    expect(inert(composer)).toBe(true)
    expect(inert(link)).toBe(true)
    expect(inert(submit)).toBe(true)

    await walkRestOfTour()
    expect(inert(screen.getByLabelText("Ask the AI Assistant"))).toBe(false)
    expect(inert(screen.getAllByRole("button", { name: /^Link an artifact to / })[0])).toBe(false)
    expect(inert(screen.getByRole("button", { name: "Submit" }))).toBe(false)
  })

  it("keeps the open file on screen through the open and edit steps, and closes it when the tour moves on", async () => {
    renderWorkspace()
    await reachOpenStep()
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))

    expect(await screen.findByRole("button", { name: "Close file" })).toBeDisabled()
    fireEvent.click(await within(tourPopup()).findByRole("button", { name: "Next" }))
    await screen.findByText(EDIT_STEP)
    expect(closeFile()).toBeDisabled()

    fireEvent.change(screen.getByRole("textbox", { name: "Work for plan.md" }), { target: { value: "Plan body, typed" } })
    const next = within(tourPopup()).getByRole("button", { name: "Next" })
    next.focus()
    await act(async () => {
      fireEvent.click(next)
    })
    expect(await within(tourPopup()).findByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()
    // By test id: the step's dim hides the workspace from role queries.
    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    // The popup keeps the keyboard: the close does not send it to the file's row.
    await act(() => new Promise((resolve) => window.setTimeout(resolve, 0)))
    expect(tourPopup()).toContainElement(document.activeElement as HTMLElement)

    await finishTour()
    expect(screen.queryByRole("button", { name: "Close file" })).toBeNull()
    // The typing was thrown away: the file opens on its saved text.
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    const viewer = await screen.findByRole("region", { name: "plan.md" })
    expect(await within(viewer).findByText("Plan body")).toBeInTheDocument()
    expect(within(viewer).queryByText(/typed/)).toBeNull()
  })
  it("lifts every lock when the server's tour limit ends the tour mid-step", async () => {
    const queryClient = renderWorkspace()
    await reachOpenStep()
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    fireEvent.click(await within(tourPopup()).findByRole("button", { name: "Next" }))
    await screen.findByText(EDIT_STEP)
    expect(closeFile()).toBeDisabled()

    // The server's 180 s cap anchors the timer; the next poll carries the deadline.
    serverDeadline = new Date(Date.now() + 27 * 60_000).toISOString()
    await act(async () => {
      await queryClient.refetchQueries()
    })

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull())
    expect(window.localStorage.getItem(SEEN_KEY)).toBeNull()
    const toggle = screen.getByRole("button", { name: "Hide Files" })
    expect(toggle).toBeEnabled()
    expect(screen.getByTestId("resizable-panel-files")).toHaveAttribute("data-collapsible", "true")
    // The file the tour opened closes with it.
    expect(screen.queryByRole("button", { name: "Close file" })).toBeNull()
    expect(inert(screen.getByLabelText("Ask the AI Assistant"))).toBe(false)
    expect(inert(screen.getAllByRole("button", { name: /^Link an artifact to / })[0])).toBe(false)
    expect(inert(screen.getByRole("button", { name: "Submit" }))).toBe(false)
    fireEvent.click(toggle)
    expect(screen.getByRole("button", { name: "Files" })).toHaveAttribute("aria-expanded", "false")
  })

  it("leaves open a file the candidate opens after the tour when the server's tour limit lands", async () => {
    const queryClient = renderWorkspace()
    await reachOpenStep()
    await walkRestOfTour()
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(await screen.findByRole("button", { name: "Close file" })).toBeEnabled()

    serverDeadline = new Date(Date.now() + 27 * 60_000).toISOString()
    await act(async () => {
      await queryClient.refetchQueries()
    })

    await waitFor(() => expect(screen.getByText("27 minutes remaining")).toBeInTheDocument())
    expect(closeFile()).toBeEnabled()
  })

  it("puts no file on screen when the server's tour limit lands while the open step is opening it", async () => {
    const queryClient = renderWorkspace()
    await reachOpenStep()
    let release = () => {}
    viewerLoad.hold = new Promise<void>((resolve) => {
      release = resolve
    })
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))
    expect(await screen.findByText("Opening file…")).toBeInTheDocument()

    serverDeadline = new Date(Date.now() + 27 * 60_000).toISOString()
    await act(async () => {
      await queryClient.refetchQueries()
    })
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull())
    await act(async () => {
      release()
      await new Promise((resolve) => window.setTimeout(resolve, 0))
    })

    expect(screen.queryByTestId("cowork-file-viewer")).toBeNull()
    expect(screen.queryByRole("button", { name: "Close file" })).toBeNull()
  })

  it("keeps the tour's output open on its saved content when the candidate opened it before the tour", async () => {
    renderWorkspace({ primaryIsOutput: true })
    // Hide Files before the payload lands, so the tour waits.
    fireEvent.click(screen.getByRole("button", { name: "Hide Files" }))
    const brief = await screen.findByRole("button", { name: "Open the plan" })
    await waitFor(() => expect(brief).toBeEnabled())
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    // The open shows Files again, which mounts the tour over the open file.
    fireEvent.click(brief)
    expect(await screen.findByText("Read the task here.")).toBeInTheDocument()
    expect(screen.getByTestId("cowork-file-viewer")).toBeInTheDocument()

    await reachOpenStep()
    await walkRestOfTour()

    const viewer = screen.getByTestId("cowork-file-viewer")
    expect(viewer).toHaveTextContent("Plan body")
    expect(viewer).not.toHaveTextContent("typed")
  })
})
