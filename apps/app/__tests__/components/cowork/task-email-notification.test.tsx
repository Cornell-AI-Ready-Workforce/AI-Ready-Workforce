/**
 * Task email notification (owner pick "B Notification", 11 Dec 2026). A fresh
 * task whose primary source is an email shows a notification from its sender
 * over the centred chat. A click turns it into the email in the middle and
 * records the open the brief link records; the redirect button opens the email
 * in the file pane and clears the middle. A message sent first leaves one row
 * at the top of the thread. No email primary source, a resumed session, or a
 * read-only workspace shows none of it.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { finishTour } from "@/__tests__/components/cowork/finish-tour"
import { buildCoworkApi, buildCoworkSnapshot, served } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(() => {
  cleanup()
  window.localStorage.clear()
})

const SENDER = "Rowan Pike"
const SUBJECT = "Warehouse count before Friday"
const LABEL = "Rowan's email"
const EMAIL_HTML = `<!doctype html><html data-profile="email"><body>
<header data-email>
<p data-field="from">${SENDER} &lt;rowan.pike@example.com&gt;</p>
<p data-field="to">me</p>
<p data-field="date">Tuesday, March 3, 2026, 08:15 ET</p>
<p data-field="subject">${SUBJECT}</p>
</header>
<section data-body>
<p>Hi,</p>
<p>Please count the north aisle before Friday.</p>
</section>
</body></html>`

const createdAt = "2026-07-05T10:00:00Z"

function sourceArtifact(id: string, title: string, materialId: string, content: string, contentMode: string | null) {
  return served({
    artifact_id: id,
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_type: contentMode ? "html" : "csv",
    title,
    status: "source",
    latest_revision_id: `${id}-rev`,
    latest_revision: {
      revision_id: `${id}-rev`,
      tenant_id: "tenant-a",
      session_id: "session-1",
      artifact_id: id,
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "e".repeat(64),
      metadata: { path: `sources/${title}`, material_id: materialId, ...(contentMode ? { content_mode: contentMode } : {}) },
      created_by_actor: "system",
      created_from_changeset_id: null,
      created_at: createdAt,
    },
    created_by_actor: "system",
    created_at: createdAt,
    updated_at: createdAt,
  })
}

const emailArtifact = sourceArtifact("artifact-email", LABEL, "material-email", EMAIL_HTML, "source_html_v1")
const csvArtifact = sourceArtifact("artifact-csv", "counts.csv", "material-csv", "aisle,count\nnorth,12\n", null)

const candidateMessage = {
  message_id: "msg-1",
  tenant_id: "tenant-a",
  session_id: "session-1",
  role: "candidate",
  body: "Where do I start?",
  metadata: { interaction_type: "ask" },
  seq: 1,
  created_by_actor: "candidate",
  created_at: createdAt,
}

function renderWorkspace({
  primary = { materialId: "material-email", label: LABEL },
  status = "in_progress",
  overrides = {},
  tourKey,
}: {
  primary?: { materialId: string; label: string } | null
  status?: "in_progress" | "complete"
  overrides?: Partial<CoworkWorkspaceApi>
  tourKey?: string
} = {}) {
  const api = buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [emailArtifact, csvArtifact] }),
    getWorkspaceArtifact: vi.fn(async (id: string) => (id === "artifact-csv" ? csvArtifact : emailArtifact)),
    ...overrides,
  })
  const snapshot = buildCoworkSnapshot("empty")
  render(
    <CoworkWorkspace
      feedbackCondition="ai_feedback"
      snapshot={{
        ...snapshot,
        // A live session's seed snapshot carries no messages (cowork-session.ts).
        messages: [],
        task: { ...snapshot.task, status, ...(primary ? { primarySource: primary } : {}) },
      }}
      sessionId="session-1"
      api={api}
      attemptOneTourSeenKey={tourKey}
    />,
  )
  return api
}

const notification = () => screen.findByRole("article", { name: `New email from ${SENDER}: ${SUBJECT}` })
const slot = () => document.querySelector("[data-task-email]")
const composer = () => screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
const redirectName = `Open ${LABEL} in the viewer`

// The workspace has loaded its files.
async function loaded() {
  await screen.findByText("counts.csv")
  await waitFor(() => expect(document.querySelector("[data-chat-layout]")).toHaveAttribute("data-chat-layout", "centred"))
}

function send(body: string) {
  fireEvent.change(composer(), { target: { value: body } })
  fireEvent.submit(composer().form!)
}

describe("task email notification", () => {
  it("shows a notification from the email's sender over the centred chat", async () => {
    const api = renderWorkspace()

    const note = await notification()
    expect(within(note).getByText(SENDER)).toBeInTheDocument()
    expect(within(note).getByText("08:15")).toBeInTheDocument()
    expect(within(note).getByText(SUBJECT)).toBeInTheDocument()
    expect(within(note).getByText("Hi, Please count the north aisle before Friday.")).toBeInTheDocument()
    expect(within(note).getByText("RP")).toBeInTheDocument()
    expect(within(note).getByRole("button", { name: "Open email" })).toBeInTheDocument()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalled()
  })

  it("opens the email in the middle and records the open the brief link records", async () => {
    const api = renderWorkspace()
    fireEvent.click(within(await notification()).getByRole("button", { name: "Open email" }))

    const email = screen.getByRole("article", { name: LABEL })
    expect(within(email).getByText("Source · read only")).toBeInTheDocument()
    expect(within(email).getByRole("button", { name: redirectName })).toBeInTheDocument()
    expect(slot()).toHaveAttribute("data-task-email", "window")
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-email"))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBe("1")
  })

  it("opens the email in the file pane from the redirect button and clears the middle", async () => {
    const api = renderWorkspace()
    fireEvent.click(within(await notification()).getByRole("button", { name: "Open email" }))

    fireEvent.click(screen.getByRole("button", { name: redirectName }))

    expect(slot()).toBeNull()
    expect(screen.queryByRole("article", { name: LABEL })).toBeNull()
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(2))
    expect(await screen.findByRole("button", { name: "Close file" })).toBeInTheDocument()
    // The chat goes back to its own centred layout.
    expect(document.querySelector("[data-chat-layout]")).toHaveAttribute("data-chat-layout", "centred")
  })

  it("leaves one row at the top of the thread when a message goes out first", async () => {
    const api = renderWorkspace()
    await notification()

    send("Where do I start?")

    expect(slot()).toBeNull()
    const row = await screen.findByRole("button", { name: redirectName })
    const thread = document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
    expect(thread).toContainElement(row)
    expect(within(row).getByText(SUBJECT)).toBeInTheDocument()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalled()

    fireEvent.click(row)

    expect(screen.queryByRole("button", { name: redirectName })).toBeNull()
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-email"))
    expect(await screen.findByRole("button", { name: "Close file" })).toBeInTheDocument()
  })

  it("ends the flow when the brief link opens the email", async () => {
    const api = renderWorkspace()
    await notification()

    const brief = screen.getByLabelText("Task instructions")
    fireEvent.click(within(brief).getByRole("button", { name: `Open ${LABEL}` }))

    expect(slot()).toBeNull()
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1))
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBe("1")
  })

  it("keeps the notification's place during the tour and shows it once the tour ends", async () => {
    renderWorkspace({ tourKey: "aiw:cowork-tour-seen:session-1" })
    await screen.findByRole("dialog", { name: "Workspace tour" })
    expect(slot()).toHaveAttribute("data-task-email", "reserve")
    expect(screen.queryByRole("article", { name: `New email from ${SENDER}: ${SUBJECT}` })).toBeNull()

    await finishTour()

    expect(await notification()).toBeInTheDocument()
  })

  it("shows nothing without a primary source", async () => {
    renderWorkspace({ primary: null })
    await loaded()

    expect(slot()).toBeNull()
  })

  it("shows nothing when the primary source is not an email", async () => {
    renderWorkspace({ primary: { materialId: "material-csv", label: "counts.csv" } })
    await loaded()

    expect(slot()).toBeNull()
  })

  it("does not come back on a reload after the email was opened", async () => {
    window.localStorage.setItem("aiw:task-email-opened:session-1", "1")
    renderWorkspace()
    await loaded()

    expect(slot()).toBeNull()
  })

  it("does not come back on a reload after a message went out", async () => {
    renderWorkspace({
      overrides: {
        getWorkspaceConversation: vi.fn().mockResolvedValue({
          active_turn: null,
          items: [{ kind: "message", stream_position: 1, occurred_at: createdAt, message: candidateMessage }],
        }),
      },
    })
    await screen.findByText("Where do I start?")

    expect(slot()).toBeNull()
    expect(screen.queryByRole("button", { name: redirectName })).toBeNull()
  })

  it("shows nothing on a read-only workspace", async () => {
    renderWorkspace({ status: "complete" })
    await screen.findByText("counts.csv")

    expect(slot()).toBeNull()
  })
})
