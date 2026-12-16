/**
 * The Task 1 tour ends only at its last step or at the server's tour limit
 * (L751). A reload during it shows it again from the first step, and while it
 * runs nothing in reach removes it or its anchor: Files cannot be hidden, the
 * open file cannot be closed on a do-it step, and the composer, the deliverable
 * links and Submit are inert.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { finishTour } from "@/__tests__/components/cowork/finish-tour"
import { buildCoworkApi, buildCoworkSnapshot, served } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(() => {
  cleanup()
  window.localStorage.clear()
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

function renderWorkspace() {
  const snapshot = buildCoworkSnapshot("empty")
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={{ ...snapshot, messages: [] }}
      sessionId="session-1"
      api={buildCoworkApi({
        listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [output] }),
        getWorkspaceArtifact: vi.fn().mockResolvedValue(output),
        saveWorkspaceArtifactRevision: vi.fn(),
        selectWorkspaceDeliverable: vi.fn(),
      })}
      onSubmit={vi.fn().mockResolvedValue({ ok: true })}
      attemptOneTourSeenKey={SEEN_KEY}
      directEditEnabled
    />,
  )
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

  it("keeps the open file on screen through the open and edit steps", async () => {
    renderWorkspace()
    await reachOpenStep()
    fireEvent.click(screen.getByRole("button", { name: "Open plan.md" }))

    expect(await screen.findByRole("button", { name: "Close file" })).toBeDisabled()
    fireEvent.click(await within(tourPopup()).findByRole("button", { name: "Next" }))
    await screen.findByText(EDIT_STEP)
    expect(closeFile()).toBeDisabled()

    fireEvent.change(screen.getByRole("textbox", { name: "Work for plan.md" }), { target: { value: "Plan body, typed" } })
    await finishTour()
    expect(closeFile()).toBeEnabled()
  })
})
