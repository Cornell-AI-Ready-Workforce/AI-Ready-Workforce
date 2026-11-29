/**
 * An editor's Cancel asks first (L635, DESIGN.md § Files, editing, and
 * selection): "Discard unsaved changes?" with Keep editing and Discard and no
 * body line, in the close dialog's component. Discard does what Cancel did
 * before; Keep editing and Escape keep the draft and give focus back to
 * Cancel. All three editors ask the same way: output, deck and text.
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { deckArtifact } from "@/__tests__/factories/deck-artifact"
import { outputTemplateArtifact, served } from "@/__tests__/factories/server-format"
import { FileViewerPane, type FileViewerPaneHandle } from "@/components/candidate/cowork/file-viewer-pane"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

afterEach(cleanup)

const TITLE = "Discard unsaved changes?"

function memo(): CandidateWorkspaceArtifact {
  return served({
    artifact_id: "artifact-memo", tenant_id: "tenant-a", session_id: "session-a", artifact_type: "txt", title: "memo.txt",
    status: "active", latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a", tenant_id: "tenant-a", session_id: "session-a", artifact_id: "artifact-memo",
      parent_revision_id: null, revision_number: 1, content: "First", content_hash: "sha256:test",
      metadata: { path: "outputs/memo.txt", content_mode: "full" }, created_by_actor: "assistant",
      created_from_changeset_id: null, created_at: "2026-11-02T10:31:00Z",
    },
    created_by_actor: "assistant", created_at: "2026-11-02T10:31:00Z", updated_at: "2026-11-02T10:31:00Z",
  })
}

const outputParagraph = () => screen.getByTestId("output-page").shadowRoot!.querySelector('[data-id="p1"]') as HTMLElement
const deckBullet = () => screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement

// Each editor: its file, one typed change, and the draft text it shows.
const EDITORS = {
  output: {
    artifact: () => outputTemplateArtifact("document.html"),
    edit: () => {
      const paragraph = outputParagraph()
      fireEvent.click(paragraph)
      paragraph.append(" Approved")
      fireEvent.input(paragraph)
    },
    draft: () => outputParagraph().textContent,
  },
  deck: {
    artifact: () => deckArtifact(),
    // jsdom cannot type into contenteditable; the text node changes and an input event follows.
    edit: () => {
      fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
      const bullet = deckBullet()
      fireEvent.click(bullet)
      ;(bullet.lastChild as Text).data += " QA"
      fireEvent.input(bullet)
    },
    draft: () => deckBullet().textContent,
  },
  text: {
    artifact: memo,
    edit: () => fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), { target: { value: "Your draft" } }),
    draft: () => (screen.getByRole("textbox", { name: "Work for memo.txt" }) as HTMLTextAreaElement).value,
  },
}

function pane(artifact: CandidateWorkspaceArtifact) {
  const calls = { onSave: vi.fn(), onClose: vi.fn(), onDraftCancel: vi.fn(), onReadLatestArtifact: vi.fn() }
  const ref: { current: FileViewerPaneHandle | null } = { current: null }
  render(<FileViewerPane ref={ref} artifact={artifact} requestedTitle={artifact.title} loading={false} error={null} editable {...calls} />)
  return { ...calls, ref }
}

const dialogs = () => screen.queryAllByRole("alertdialog")
// A closed dialog leaves the page after its exit animation.
const allClosed = () => waitFor(() => expect(dialogs()).toEqual([]))
const cancel = () => within(screen.getByTestId("cowork-file-viewer")).getByRole("button", { name: "Cancel" })

describe.each(Object.entries(EDITORS))("Cancel in the %s editor", (_name, editor) => {
  it("asks first with the title and two buttons only, in the close dialog's look", () => {
    pane(editor.artifact())
    editor.edit()
    fireEvent.click(cancel())

    const dialog = screen.getByRole("alertdialog", { name: TITLE })
    expect(dialog).not.toHaveAttribute("aria-describedby")
    expect(dialog.querySelector('[data-slot="alert-dialog-description"]')).toBeNull()
    expect(within(dialog).getAllByRole("button").map((button) => button.textContent)).toEqual(["Keep editing", "Discard"])
    expect(within(dialog).getByRole("button", { name: "Keep editing" })).toHaveClass("bg-[var(--color-surface-card)]")
    expect(within(dialog).getByRole("button", { name: "Discard" })).toHaveClass("bg-[var(--color-heading)]")
    for (const button of within(dialog).getAllByRole("button")) {
      expect(button).toHaveClass("focus-visible:outline-2", "focus-visible:outline-solid", "focus-visible:outline-[var(--color-accent)]")
    }
  })

  it.each([
    ["Keep editing", () => fireEvent.click(screen.getByRole("button", { name: "Keep editing" }))],
    ["Escape", () => fireEvent.keyDown(screen.getByRole("alertdialog", { name: TITLE }), { key: "Escape" })],
  ])("keeps the draft on %s and gives focus back to Cancel, with no second dialog", async (_how, dismiss) => {
    const calls = pane(editor.artifact())
    editor.edit()
    const draft = editor.draft()
    fireEvent.click(cancel())
    dismiss()

    await allClosed()
    expect(editor.draft()).toBe(draft)
    expect(cancel()).toHaveFocus()
    expect(calls.onClose).not.toHaveBeenCalled()
    expect(calls.onDraftCancel).not.toHaveBeenCalled()
  })

  it("discards as Cancel did before: the saved file, the same callback, no request", async () => {
    const fresh = pane(editor.artifact())
    const saved = editor.draft()
    cleanup()
    expect(fresh.onDraftCancel).not.toHaveBeenCalled()

    const calls = pane(editor.artifact())
    editor.edit()
    expect(editor.draft()).not.toBe(saved)
    fireEvent.click(cancel())
    fireEvent.click(screen.getByRole("button", { name: "Discard" }))

    await allClosed()
    expect(editor.draft()).toBe(saved)
    expect(screen.queryByText("Unsaved changes")).toBeNull()
    expect(calls.onDraftCancel).toHaveBeenCalledOnce()
    expect(calls.onSave).not.toHaveBeenCalled()
    expect(calls.onReadLatestArtifact).not.toHaveBeenCalled()
    expect(calls.onClose).not.toHaveBeenCalled()
  })

  it("opens one dialog at a time next to the close dialog", async () => {
    const calls = pane(editor.artifact())
    editor.edit()
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    expect(dialogs()).toHaveLength(1)
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }))
    await allClosed()
    fireEvent.click(cancel())
    expect(dialogs()).toHaveLength(1)
    // Escape in the Cancel dialog closes it and never reaches the pane's close.
    fireEvent.keyDown(screen.getByRole("alertdialog", { name: TITLE }), { key: "Escape" })
    await allClosed()
    expect(calls.onClose).not.toHaveBeenCalled()
  })
})

describe("Cancel with no unsaved edits", () => {
  it.each(["output", "deck"] as const)("shows no Cancel in the %s editor", (name) => {
    pane(EDITORS[name].artifact())
    expect(within(screen.getByTestId("cowork-file-viewer")).queryByRole("button", { name: "Cancel" })).toBeNull()
  })

  it("dims Cancel in the text editor, so no dialog can open", () => {
    pane(memo())
    expect(cancel()).toBeDisabled()
    fireEvent.click(cancel())
    expect(dialogs()).toEqual([])
  })

  it("leaves the tour's discard without a dialog", () => {
    const { ref } = pane(memo())
    EDITORS.text.edit()
    act(() => ref.current!.discardTourDraft())
    expect(dialogs()).toEqual([])
    expect(EDITORS.text.draft()).toBe("First")
  })
})
