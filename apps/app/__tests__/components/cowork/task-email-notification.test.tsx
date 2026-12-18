/**
 * Task email notification (owner pick "B Notification", 11 Dec 2026; L764). A
 * fresh task whose primary source is an email shows a notification from its
 * sender in the empty chat, above the composer. A click turns it into the email
 * in the chat, with no source label, and records the open the brief link
 * records; the redirect button opens the email in the file pane, which keeps
 * the label, and clears the chat. The first message takes the notification or
 * the email out of the chat and leaves no row. No email primary source, a
 * resumed session, or a read-only workspace shows none of it.
 */

import { readFileSync } from "node:fs"

import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { appPath } from "@/__tests__/test-paths"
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

// plan.txt, an output the candidate can edit; "system" until a save of theirs.
function planArtifact(actor: "system" | "candidate", content = "Plan", revision = 1) {
  return served({
    ...sourceArtifact("artifact-plan", "plan.txt", "material-plan", content, null),
    artifact_type: "txt",
    status: "active",
    latest_revision: {
      ...sourceArtifact("artifact-plan", "plan.txt", "material-plan", content, null).latest_revision!,
      revision_number: revision,
      metadata: { path: "outputs/plan.txt", content_mode: "full" },
      created_by_actor: actor,
    },
    created_by_actor: actor,
  })
}

// A deck Output: its unsaved draft is saved before a message goes out.
const deckBase = sourceArtifact(
  "artifact-deck",
  "workforce_plan.html",
  "material-deck",
  readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8"),
  "deck_html_v1",
)
const deck = served({
  ...deckBase,
  status: "active",
  latest_revision: { ...deckBase.latest_revision!, metadata: { path: "outputs/workforce_plan.html", content_mode: "deck_html_v1" } },
})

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
  outputs = [],
}: {
  primary?: { materialId: string; label: string } | null
  status?: "in_progress" | "complete"
  overrides?: Partial<CoworkWorkspaceApi>
  tourKey?: string
  outputs?: (ReturnType<typeof planArtifact> | typeof deck)[]
} = {}) {
  const files = [emailArtifact, csvArtifact, ...outputs]
  const api = buildCoworkApi({
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: files }),
    getWorkspaceArtifact: vi.fn(async (id: string) => files.find((file) => file.artifact_id === id)!),
    listWorkspaceArtifactRevisions: vi.fn(async (id: string) => ({ items: [files.find((file) => file.artifact_id === id)!.latest_revision!] })),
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
      directEditEnabled={outputs.length > 0}
    />,
  )
  return api
}

const notification = () => screen.findByRole("article", { name: `New email from ${SENDER}: ${SUBJECT}` })
const slot = () => document.querySelector("[data-task-email]")
const composer = () => screen.getByLabelText("Ask the AI Assistant") as HTMLTextAreaElement
const composerBlock = () => document.getElementById("cowork-tour-composer")!.parentElement!
const thread = () => document.querySelector<HTMLElement>("[data-cowork-conversation-scroll]")!
const redirectName = `Open ${LABEL} in the viewer`

// The workspace has loaded its files.
async function loaded() {
  await screen.findByText("counts.csv")
  await waitFor(() => expect(screen.queryByText("Loading your workspace…")).toBeNull())
}

// Nothing of the email is left in the chat: no notification, no email, no row.
function expectNoEmailInChat() {
  expect(slot()).toBeNull()
  expect(screen.queryByRole("article", { name: `New email from ${SENDER}: ${SUBJECT}` })).toBeNull()
  expect(screen.queryByRole("article", { name: LABEL })).toBeNull()
  expect(screen.queryByRole("button", { name: redirectName })).toBeNull()
  expect(within(screen.getByRole("main")).queryByText(SUBJECT)).toBeNull()
}

// Opens plan.txt and types a draft that is not saved.
async function draftInPlan(value: string) {
  fireEvent.click(await screen.findByRole("button", { name: "Open plan.txt" }))
  const viewer = await screen.findByTestId("cowork-file-viewer")
  fireEvent.change(await within(viewer).findByRole("textbox", { name: "Work for plan.txt" }), { target: { value } })
  return viewer
}

const briefLink = () => within(screen.getByLabelText("Task instructions")).getByRole("button", { name: `Open ${LABEL}` })

function send(body: string) {
  fireEvent.change(composer(), { target: { value: body } })
  fireEvent.submit(composer().form!)
}

describe("task email notification", () => {
  it("shows a notification from the email's sender in the empty chat, above the composer", async () => {
    const api = renderWorkspace()

    const note = await notification()
    // The notification takes the empty thread's place; the composer stays last.
    expect(slot()).toHaveAttribute("data-task-email", "note")
    expect(slot()).toHaveClass("flex-1", "justify-center")
    expect(thread()).toHaveAttribute("hidden")
    expect(slot()!.nextElementSibling).toBe(composerBlock())
    expect(composer()).toHaveAttribute("placeholder", "Ask AI Assistant")
    expect(within(screen.getByRole("main")).queryByText("AI Assistant")).toBeNull()
    expect(within(note).getByText(SENDER)).toBeInTheDocument()
    expect(within(note).getByText("08:15")).toBeInTheDocument()
    expect(within(note).getByText(SUBJECT)).toBeInTheDocument()
    expect(within(note).getByText("Hi, Please count the north aisle before Friday.")).toBeInTheDocument()
    expect(within(note).getByText("RP")).toBeInTheDocument()
    expect(within(note).getByRole("button", { name: "Open email" })).toBeInTheDocument()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalled()
  })

  it("opens the email in the chat with no source label and records the open the brief link records", async () => {
    const api = renderWorkspace()
    fireEvent.click(within(await notification()).getByRole("button", { name: "Open email" }))

    const email = screen.getByRole("article", { name: LABEL })
    expect(within(email).queryByText("Source · read only")).toBeNull()
    expect(within(email).getByRole("button", { name: redirectName })).toBeInTheDocument()
    expect(slot()).toHaveAttribute("data-task-email", "window")
    expect(slot()).toHaveClass("flex-1")
    expect(slot()!.nextElementSibling).toBe(composerBlock())
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-email"))
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBe("1")
  })

  it("opens the email in the file pane from the redirect button, with the source label there, and clears the chat", async () => {
    const api = renderWorkspace()
    fireEvent.click(within(await notification()).getByRole("button", { name: "Open email" }))

    fireEvent.click(screen.getByRole("button", { name: redirectName }))

    expect(slot()).toBeNull()
    expect(screen.queryByRole("article", { name: LABEL })).toBeNull()
    expect(await screen.findByRole("button", { name: "Close file" })).toBeInTheDocument()
    expect(within(screen.getByTestId("cowork-file-viewer")).getByText("Source · read only")).toBeInTheDocument()
    // One reading, one recorded open: the read in the chat recorded it.
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1)
    // The empty thread takes the chat's free space again.
    expect(thread()).not.toHaveAttribute("hidden")
  })

  it("takes the notification out of the chat on the first message, leaves no row and records no open", async () => {
    const api = renderWorkspace()
    await notification()

    send("Where do I start?")

    expectNoEmailInChat()
    expect(within(thread()).getByText("Where do I start?")).toBeInTheDocument()
    expect(thread()).not.toHaveAttribute("hidden")
    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalled())
    expectNoEmailInChat()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalled()
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBeNull()

    // The brief link still opens the email, in the file pane.
    fireEvent.click(briefLink())
    expect(await screen.findByRole("button", { name: "Close file" })).toBeInTheDocument()
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-email"))
    expectNoEmailInChat()
  })

  it("takes the notification away at the send while an open deck draft saves first", async () => {
    let finishSave!: (value: { artifact: typeof deck }) => void
    const api = renderWorkspace({
      outputs: [deck],
      overrides: {
        saveWorkspaceArtifactRevision: vi.fn(() => new Promise<{ artifact: typeof deck }>((resolve) => (finishSave = resolve))),
      },
    })
    await notification()
    fireEvent.click(await screen.findByRole("button", { name: "Open workforce_plan.html" }))
    // jsdom cannot type into contenteditable: the text node changes and an input event announces it.
    const bullet = (await screen.findByTestId("deck-canvas")).firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
    fireEvent.click(bullet)
    ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
    fireEvent.input(bullet)
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    send("Where do I start?")

    expect(await within(composer().form!).findByText("Saving revision…")).toBeInTheDocument()
    expect(api.postWorkspaceMessage).not.toHaveBeenCalled()
    expectNoEmailInChat()

    finishSave({ artifact: { ...deck, latest_revision: { ...deck.latest_revision!, revision_id: "artifact-deck-rev-2", revision_number: 2 } } })
    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalled())
    expectNoEmailInChat()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalledWith("artifact-email")
  })

  it("brings the notification back when the first message fails before it is saved", async () => {
    renderWorkspace({ overrides: { postWorkspaceMessage: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) } })
    await notification()

    send("Where do I start?")
    expectNoEmailInChat()

    await waitFor(() => expect(composer().value).toBe("Where do I start?"))
    expect(await notification()).toBeInTheDocument()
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

  it("shows nothing during the tour and the notification once the tour ends", async () => {
    renderWorkspace({ tourKey: "aiw:cowork-tour-seen:session-1" })
    await screen.findByRole("dialog", { name: "Workspace tour" })
    expect(slot()).toBeNull()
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

  it("does not come back on a reload after a message went out, not even on the next send", async () => {
    const api = renderWorkspace({
      overrides: {
        getWorkspaceConversation: vi.fn().mockResolvedValue({
          active_turn: null,
          items: [{ kind: "message", stream_position: 1, occurred_at: createdAt, message: candidateMessage }],
        }),
      },
    })
    await screen.findByText("Where do I start?")

    send("What comes next?")

    await waitFor(() => expect(api.postWorkspaceMessage).toHaveBeenCalled())
    expectNoEmailInChat()
  })

  it("shows the notification at once when a reload after the finished tour has nothing to show", async () => {
    // The tour was finished, so its seen flag is written, but the deadline has
    // not landed yet: the tour mounts with no step to show.
    window.localStorage.setItem("aiw:cowork-tour-seen:session-1", "1")
    renderWorkspace({ tourKey: "aiw:cowork-tour-seen:session-1" })

    expect(await notification()).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("keeps the notification when an output is saved before the email opens", async () => {
    const saved = planArtifact("candidate", "Saved draft", 2)
    // The re-read after the save also lists notes.csv, so the test can see when
    // the re-read state has rendered.
    const notes = sourceArtifact("artifact-notes", "notes.csv", "material-notes", "aisle,note\n", null)
    renderWorkspace({
      outputs: [planArtifact("system")],
      overrides: {
        saveWorkspaceArtifactRevision: vi.fn().mockResolvedValue({ artifact: saved }),
        listWorkspaceArtifacts: vi
          .fn()
          .mockResolvedValueOnce({ items: [emailArtifact, csvArtifact, planArtifact("system")] })
          .mockResolvedValue({ items: [emailArtifact, csvArtifact, saved, notes] }),
      },
    })
    await notification()

    const viewer = await draftInPlan("Saved draft")
    fireEvent.click(within(viewer).getByRole("button", { name: /^Save/ }))
    expect(await within(viewer).findByText("Saved as revision 2")).toBeInTheDocument()

    expect(await screen.findByText("notes.csv")).toBeInTheDocument()
    expect(screen.getByRole("article", { name: `New email from ${SENDER}: ${SUBJECT}` })).toBeInTheDocument()
  })

  it("keeps the email where it was when the discard prompt over a draft is kept", async () => {
    const api = renderWorkspace({ outputs: [planArtifact("system")], overrides: { saveWorkspaceArtifactRevision: vi.fn() } })
    await notification()
    await draftInPlan("My draft")

    fireEvent.click(briefLink())
    fireEvent.click(await screen.findByRole("button", { name: "Keep editing" }))

    expect(await notification()).toBeInTheDocument()
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBeNull()
    expect(api.getWorkspaceArtifact).not.toHaveBeenCalledWith("artifact-email")

    fireEvent.click(briefLink())
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes and open file" }))

    expect(slot()).toBeNull()
    expect(window.localStorage.getItem("aiw:task-email-opened:session-1")).toBe("1")
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledWith("artifact-email"))
  })

  it("takes the email read in the chat away on the first message, and the brief link opens it with no second open", async () => {
    const api = renderWorkspace()
    fireEvent.click(within(await notification()).getByRole("button", { name: "Open email" }))
    await waitFor(() => expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1))

    send("Where do I start?")
    expectNoEmailInChat()

    fireEvent.click(briefLink())
    expect(await screen.findByRole("button", { name: "Close file" })).toBeInTheDocument()
    expect(api.getWorkspaceArtifact).toHaveBeenCalledTimes(1)
  })

  it("takes the notification away when the workspace turns read-only after it showed", async () => {
    let timeUp = false
    const progress = buildCoworkApi().getWorkspaceProgress!
    renderWorkspace({
      overrides: {
        getWorkspaceProgress: vi.fn(async (...args: Parameters<typeof progress>) => ({
          ...(await progress(...args)),
          ...(timeUp ? { timebox_state: "expired", time_remaining_minutes: 0 } : {}),
        })),
      },
    })
    await notification()

    timeUp = true
    // The next poll ends the time: the composer goes with the workspace's writes.
    await waitFor(() => expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull(), { timeout: 6000 })
    expect(slot()).toBeNull()
  }, 10_000)

  it("shows nothing on a read-only workspace", async () => {
    renderWorkspace({ status: "complete" })
    await screen.findByText("counts.csv")

    expect(slot()).toBeNull()
  })
})
