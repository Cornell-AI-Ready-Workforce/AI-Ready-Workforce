import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react"

import { documentArtifact as artifact } from "@/__tests__/factories/document-artifact"
import { served, servedRevision } from "@/__tests__/factories/server-format"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { workspaceDocument } from "@/components/candidate/cowork/workspace-document"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import type { CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

// document_v1 is retired for writes (L697): a stored document stays readable,
// selectable and in History, with no editor, Save row or Restore.

afterEach(cleanup)

function planDocument(text = "Draft the plan"): CandidateWorkspaceDocumentV1 {
  return {
    schema_version: "document_v1",
    presentation_type: "document",
    presentation: {},
    blocks: [
      {
        block_id: "heading-1",
        block_type: "heading",
        text: "Working Session Plan",
        attributes: { level: 1 },
        marks: [{ type: "bold", start_utf16: 0, end_utf16: 7 }],
      },
      {
        block_id: "paragraph-1",
        block_type: "paragraph",
        text,
        attributes: {},
        marks: [],
      },
    ],
  }
}

describe("workspace document rendering", () => {
  it("renders email semantics as selectable text and refuses thread and table", () => {
    const email: CandidateWorkspaceDocumentV1 = {
      schema_version: "document_v1",
      presentation_type: "email",
      presentation: {},
      blocks: [
        { block_id: "from", block_type: "email_header", text: "Dana Whitfield", attributes: { field: "from" }, marks: [] },
        { block_id: "subject", block_type: "email_header", text: "SwiftSeal Recovery Day", attributes: { field: "subject" }, marks: [] },
        { block_id: "body", block_type: "paragraph", text: "Please plan the event.", attributes: {}, marks: [] },
      ],
    }
    render(<WorkspaceDocumentView document={email} />)
    expect(screen.getByText("Dana Whitfield")).toHaveAttribute("data-document-block-id", "from")

    // No stored revision uses them (S4 count), so the view refuses them as it
    // refuses any unknown document.
    const paragraph = { block_id: "p", block_type: "paragraph", text: "Use the latest instruction.", attributes: {}, marks: [] }
    for (const presentation_type of ["thread", "table"]) {
      expect(workspaceDocument({ schema_version: "document_v1", presentation_type, presentation: {}, blocks: [paragraph] })).toBeNull()
    }
    const message = { block_id: "m", block_type: "thread_message", text: "Hi", attributes: { speaker: "Yusuf", timestamp: null, group: null }, marks: [] }
    const cell = { block_id: "c", block_type: "table_cell", text: "48", attributes: { row_id: "r", column_id: "c", is_header: false, scope: null }, marks: [] }
    for (const block of [message, cell]) {
      expect(workspaceDocument({ schema_version: "document_v1", presentation_type: "document", presentation: {}, blocks: [block] })).toBeNull()
    }
  })
})

describe("Work and History", () => {
  it("opens a document_v1 Output read-only: no editor, no Save or Cancel, a read-only status", () => {
    const initial = artifact(planDocument())
    expect([initial.format, initial.format_editable, initial.read_only]).toEqual(["document_v1", false, true])
    render(
      <FileViewerPane
        artifact={initial}
        requestedTitle={initial.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={() => {}}
      />,
    )

    expect(screen.getByText("Draft the plan")).toBeInTheDocument()
    expect(screen.queryByRole("textbox")).toBeNull()
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
    expect(screen.getByRole("tab", { name: "Preview" })).toHaveAttribute("data-active")
    // The label every read-only Output shows today; the owner's wording pick is open.
    expect(screen.getByText("Source · read only")).toBeInTheDocument()
  })

  it("offers no Restore in a document_v1 Output's History", () => {
    const first = artifact(planDocument())
    const second = artifact(planDocument("Applied by AI"), {
      latest_revision: { ...first.latest_revision!, revision_id: "revision-2", revision_number: 2, content: planDocument("Applied by AI"), content_hash: "hash-2", created_by_actor: "assistant", creation_reason: "changeset_apply" },
    })
    render(
      <FileViewerPane
        artifact={second}
        revisions={[first.latest_revision!, second.latest_revision!]}
        requestedTitle={second.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onRestore={vi.fn()}
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole("tab", { name: "History" }))

    expect(screen.getByText("Revision 1")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Restore this version" })).toBeNull()
  })

  it("keeps Restore for a file in another format that takes no save, such as tsv", () => {
    const revision = (number: number, content: string) => ({
      revision_id: `revision-${number}`, tenant_id: "tenant-a", session_id: "session-a", artifact_id: "artifact-tsv",
      parent_revision_id: null, revision_number: number, content, content_hash: `${number}`.repeat(64),
      metadata: { path: "outputs/roster.tsv" }, created_by_actor: "assistant", created_from_changeset_id: null,
      created_at: "2026-11-17T10:00:00Z",
    })
    const latest = revision(2, "name\tteam\nDana\tOps\n")
    const roster = served({
      artifact_id: "artifact-tsv", tenant_id: "tenant-a", session_id: "session-a", artifact_type: "tsv", title: "roster.tsv",
      status: "active", latest_revision_id: "revision-2", latest_revision: latest, created_by_actor: "assistant",
      created_at: "2026-11-17T10:00:00Z", updated_at: "2026-11-17T10:00:00Z",
    })
    // The server reads a tsv as text that takes no candidate save.
    expect([roster.format, roster.format_editable]).toEqual(["text", false])
    render(
      <FileViewerPane
        artifact={roster}
        revisions={[servedRevision(revision(1, "name\tteam\n"), roster), roster.latest_revision!]}
        requestedTitle={roster.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onRestore={vi.fn()}
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole("tab", { name: "History" }))

    expect(screen.getByRole("button", { name: "Restore this version" })).not.toHaveAttribute("aria-disabled", "true")
  })

  it("adds text selected in the read-only Work view to chat", async () => {
    const addContext = vi.fn(async () => undefined)
    const initial = artifact(planDocument())
    render(
      <FileViewerPane
        artifact={initial}
        requestedTitle={initial.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onAddContext={addContext}
        onClose={() => {}}
      />,
    )
    const text = screen.getByText("Draft the plan")
    const range = document.createRange()
    range.selectNodeContents(text)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    fireEvent.pointerUp(text)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(addContext).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: "artifact_revision",
      source_id: "artifact-plan",
      source_revision_id: "revision-1",
      source_content_hash: "hash-1",
      segments: [expect.objectContaining({ text_node_id: "paragraph-1" })],
    })))
  })

  it("shows a newer revision in place in the read-only view", () => {
    const initial = artifact(planDocument())
    const { rerender } = render(
      <FileViewerPane
        artifact={initial}
        requestedTitle={initial.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={() => {}}
      />,
    )
    const applied = artifact(planDocument("Applied by AI"), {
      latest_revision: { ...initial.latest_revision!, revision_id: "revision-2", revision_number: 2, content: planDocument("Applied by AI"), content_hash: "hash-2", created_by_actor: "assistant", creation_reason: "changeset_apply" },
    })

    rerender(
      <FileViewerPane
        artifact={applied}
        requestedTitle={applied.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={() => {}}
      />,
    )

    expect(screen.getByText("Applied by AI")).toBeInTheDocument()
    expect(screen.queryByText("Draft the plan")).toBeNull()
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
  })

  it("shows a semantic source as one read-only latest view", () => {
    const sourceDocument: CandidateWorkspaceDocumentV1 = {
      schema_version: "document_v1",
      presentation_type: "email",
      presentation: {},
      blocks: [
        { block_id: "from", block_type: "email_header", text: "Dana Whitfield", attributes: { field: "from" }, marks: [] },
        { block_id: "body", block_type: "paragraph", text: "Please plan SwiftSeal Recovery Day.", attributes: {}, marks: [] },
      ],
    }
    const source = artifact(sourceDocument, { status: "source", title: "request.email" })
    render(
      <FileViewerPane
        artifact={source}
        requestedTitle={source.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={() => {}}
      />,
    )

    expect(screen.getByText("Source · read only")).toBeInTheDocument()
    expect(screen.queryByText("Current version")).toBeNull()
    expect(screen.queryByText("Revision 1")).toBeNull()
    expect(screen.queryByText("Updated Aug 2, 2026, 8:00 AM")).toBeNull()
    expect(screen.getByText("Dana Whitfield")).toBeInTheDocument()
    expect(screen.queryByRole("tab")).toBeNull()
    expect(screen.queryByRole("textbox")).toBeNull()
  })

  it("fails visibly for malformed declared document_v1 content", () => {
    const malformed = artifact(planDocument(), {
      latest_revision: {
        ...artifact(planDocument()).latest_revision!,
        content: {
          schema_version: "document_v1",
          presentation_type: "email",
          presentation: {},
          blocks: [],
        } as CandidateWorkspaceDocumentV1,
      },
    })
    render(
      <FileViewerPane
        artifact={malformed}
        requestedTitle={malformed.title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={() => {}}
      />,
    )

    expect(screen.getByRole("alert")).toHaveTextContent("structured file couldn't be displayed")
    expect(screen.queryByText(/schema_version/)).toBeNull()
  })

  it("adds text from the exact immutable History revision", async () => {
    const addContext = vi.fn(async () => undefined)
    const savedArtifact = artifact(planDocument())
    render(
      <FileViewerPane
        artifact={savedArtifact}
        revisions={[savedArtifact.latest_revision!]}
        requestedTitle="working-session-plan.document"
        loading={false}
        error={null}
        onAddContext={addContext}
        onClose={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    fireEvent.click(screen.getByText("View revision"))
    const historyPanel = screen.getAllByRole("tabpanel").find((panel) => panel.tabIndex === 0)!
    const historyText = within(historyPanel).getByText("Draft the plan")
    const range = document.createRange()
    range.selectNodeContents(historyText)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    fireEvent.pointerUp(historyText)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(addContext).toHaveBeenCalledWith(expect.objectContaining({
      source_kind: "artifact_revision",
      source_id: "artifact-plan",
      source_revision_id: "revision-1",
      source_content_hash: "hash-1",
      segments: [expect.objectContaining({ text_node_id: "paragraph-1" })],
    })))
  })
})
