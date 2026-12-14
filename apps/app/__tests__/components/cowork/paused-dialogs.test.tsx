import { createRef, type ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"

import { served } from "@/__tests__/factories/server-format"
import { DeckLinkDialog } from "@/components/candidate/cowork/deck-link-dialog"
import { FileViewerPane, type FileViewerPaneHandle } from "@/components/candidate/cowork/file-viewer-pane"
import { CancelDraftButton } from "@/components/candidate/cowork/save-row"
import { SubmitDeliverables } from "@/components/candidate/cowork/submit-deliverables"
import { WorkspacePausedContext } from "@/components/candidate/cowork/workspace-paused"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CoworkArtifact, CoworkDeliverable } from "@/lib/aiw/cowork-workspace"

// L743: the workspace's dialogs render in a portal outside the inert workspace,
// so none of them shows over the paused page. Each one comes back as it was
// after Resume.

afterEach(cleanup)

const SUMMARY: CoworkDeliverable = {
  key: "summary",
  label: "Summary",
  selectedArtifactId: null,
  selectedArtifactTitle: null,
  eligibleArtifactIds: ["artifact-summary"],
  linkedElsewhere: [],
}

const OUTPUT: CoworkArtifact = {
  artifactId: "artifact-summary",
  name: "summary.md",
  ext: "md",
  updatedAt: "1:00 PM",
  href: "#workspace-artifact-artifact-summary",
  status: "active",
}

// Renders the tree running, and returns a switch for the pause.
function renderPausable(tree: ReactNode) {
  const view = render(<WorkspacePausedContext value={false}>{tree}</WorkspacePausedContext>)
  return (pausedNow: boolean) => view.rerender(<WorkspacePausedContext value={pausedNow}>{tree}</WorkspacePausedContext>)
}

const dialogsOnScreen = () => [...screen.queryAllByRole("dialog"), ...screen.queryAllByRole("alertdialog")]

describe("a workspace dialog while the timer is paused", () => {
  it("hides the submit confirm and shows it again after Resume", async () => {
    const setPaused = renderPausable(
      <SubmitDeliverables deliverables={[]} outputs={[]} validationKey="v1" onLink={vi.fn()} onSubmit={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Submit" }))
    expect(await screen.findByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()

    setPaused(true)
    await waitFor(() => expect(dialogsOnScreen()).toEqual([]))

    setPaused(false)
    expect(await screen.findByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()
  })

  it("hides Submit's linking dialog", async () => {
    const setPaused = renderPausable(
      <SubmitDeliverables deliverables={[SUMMARY]} outputs={[OUTPUT]} validationKey="v1" onLink={vi.fn()} onSubmit={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Submit" }))
    await screen.findByRole("dialog", { name: "Select the artifact to submit as your Summary" })

    setPaused(true)
    await waitFor(() => expect(dialogsOnScreen()).toEqual([]))
  })

  it("hides an editor's Cancel prompt", async () => {
    const setPaused = renderPausable(<CancelDraftButton disabled={false} onDiscard={vi.fn()} />)
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }))
    await screen.findByRole("alertdialog", { name: "Discard unsaved changes?" })

    setPaused(true)
    await waitFor(() => expect(dialogsOnScreen()).toEqual([]))
  })

  it("hides the deck's Link dialog", async () => {
    const link = { elementId: "s1-b1", range: document.createRange(), url: "", refused: false }
    const setPaused = renderPausable(<DeckLinkDialog link={link} onUrl={vi.fn()} onCancel={vi.fn()} onConfirm={vi.fn()} />)
    await screen.findByRole("dialog", { name: "Link" })

    setPaused(true)
    await waitFor(() => expect(dialogsOnScreen()).toEqual([]))
  })

  it("hides the file pane's discard prompt", async () => {
    const memo = served({
      artifact_id: "artifact-memo", tenant_id: "tenant-a", session_id: "session-a", artifact_type: "txt", title: "memo.txt", status: "active",
      latest_revision_id: "revision-1",
      latest_revision: {
        revision_id: "revision-1", tenant_id: "tenant-a", session_id: "session-a", artifact_id: "artifact-memo", parent_revision_id: null,
        revision_number: 1, content: "Before", content_hash: "a".repeat(64), metadata: { path: "outputs/memo.txt", content_mode: "full" },
        created_by_actor: "assistant", created_from_changeset_id: null, created_at: "2026-12-13T10:00:00Z",
      },
      created_by_actor: "assistant", created_at: "2026-12-13T10:00:00Z", updated_at: "2026-12-13T10:00:00Z",
    })
    const setPaused = renderPausable(
      <FileViewerPane ref={createRef<FileViewerPaneHandle>()} artifact={memo} requestedTitle="memo.txt" loading={false} error={null} editable onSave={vi.fn()} onClose={vi.fn()} />,
    )
    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), { target: { value: "Typed" } })
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    await screen.findByRole("alertdialog", { name: "Discard unsaved changes?" })

    setPaused(true)
    await waitFor(() => expect(dialogsOnScreen()).toEqual([]))
  })
})

describe("Submit refused because the timer is paused", () => {
  it("closes the confirm with no error when the submit answers paused", async () => {
    render(
      <SubmitDeliverables deliverables={[]} outputs={[]} validationKey="v1" onLink={vi.fn()}
        onSubmit={vi.fn().mockResolvedValue({ ok: false, paused: true })} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Submit" }))
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))

    await vi.waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByRole("button", { name: "Submit" })).toBeEnabled()
  })

  it("closes the linking dialog with no error when the link is refused as paused", async () => {
    render(
      <SubmitDeliverables deliverables={[SUMMARY]} outputs={[OUTPUT]} validationKey="v1" onSubmit={vi.fn()}
        onLink={vi.fn().mockRejectedValue(new CandidateApiError("The workspace request could not be completed.", 409, "candidate_session_paused"))} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Submit" }))
    const dialog = await screen.findByRole("dialog", { name: "Select the artifact to submit as your Summary" })
    fireEvent.click(within(dialog).getByRole("radio", { name: "summary.md" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Submit" }))

    await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(screen.queryByRole("alert")).toBeNull()
  })
})
