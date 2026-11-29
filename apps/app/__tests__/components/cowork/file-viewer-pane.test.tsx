import { createHash } from "node:crypto"
import { readFileSync } from "node:fs"

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { discardDraft } from "@/__tests__/discard-draft"
import { appPath } from "@/__tests__/test-paths"
import { COWORK_UPDATED_NOTICE_INSET_PX, FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import * as coworkWorkbook from "@/lib/aiw/cowork-workbook"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

const TWO_SHEET_WORKBOOK = [
  "## Sheet: Budget",
  "| Line | Amount |",
  "| --- | --- |",
  "| Ads | 1200 |",
  "",
  "## Sheet: Notes",
  "Freeform note without a table.",
].join("\n")

function artifact(title: string, content: unknown, status = "source"): CandidateWorkspaceArtifact {
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: title.split(".").at(-1) ?? "text",
    title,
    status,
    latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: `artifact-${title}`,
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "sha256:test",
      metadata: { path: `sources/${title}`, content_mode: "full" },
      created_by_actor: "system",
      created_from_changeset_id: null,
      created_at: "2026-08-02T12:00:00Z",
    },
    created_by_actor: "system",
    created_at: "2026-08-02T12:00:00Z",
    updated_at: "2026-08-02T12:00:00Z",
  })
}

describe("Candidate Workspace file viewer pane", () => {
  it("renders markdown headings, lists, tables, and code without passing through HTML", () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "guide.md",
          [
            "# Guide",
            "- Read the source",
            "",
            "| Owner | Status |",
            "| --- | --- |",
            "| Finance | Ready |",
            "",
            "```ts",
            "const safe = true",
            "```",
            "<img src=x onerror=alert(1)>",
          ].join("\n"),
        )}
        requestedTitle="guide.md"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("region", { name: "guide.md" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()
    expect(screen.getByRole("listitem")).toHaveTextContent("Read the source")
    const table = screen.getByRole("table")
    expect(within(table).getByRole("columnheader", { name: "Owner" })).toHaveAttribute("scope", "col")
    expect(within(table).getByRole("cell", { name: "Finance" })).toBeInTheDocument()
    expect(screen.getByText("const safe = true")).toBeInTheDocument()
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument()
    expect(document.querySelector("img")).toBeNull()
  })

  it("renders a leading DEL marker as a bullet without exposing the control character", () => {
    render(
      <FileViewerPane
        artifact={artifact("request.md", "\x7f One day, on site at Portland HQ...")}
        requestedTitle="request.md"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("listitem")).toHaveTextContent("One day, on site at Portland HQ...")
    expect(screen.getByRole("listitem")).toHaveClass("list-disc")
    expect(screen.getByTestId("cowork-file-viewer")).not.toHaveTextContent("\x7f")
  })

  it("shows the participant's Markdown text as written in the formatted view, folder paths included", () => {
    // L226: the formatted view does not drop folder prefixes from file text.
    const saved = artifact("rooms.md", "Rooms come from sources/data/space_availability.xlsx.", "active")
    const output = {
      ...saved,
      artifact_type: "document",
      latest_revision: { ...saved.latest_revision!, created_by_actor: "candidate" },
    }
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision]}
        requestedTitle="rooms.md"
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByText("Rooms come from sources/data/space_availability.xlsx.")).toBeInTheDocument()
  })

  it("renders a leading DEL marker as readable Markdown in the read-only Source view", () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "request.md",
          "\x7f One day, on site at Portland HQ...\n  \x7f Indented item\nPortland\u0007HQ",
        )}
        requestedTitle="request.md"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Source" }))

    const source = screen.getByText((_, element) => element?.tagName === "PRE").closest("pre")
    expect(source).toHaveTextContent("- One day, on site at Portland HQ...")
    expect(source?.textContent).toContain("  - Indented item")
    expect(source).toHaveTextContent("Portland HQ")
    expect(source?.textContent).not.toContain("\x7f")
    expect(source?.textContent).not.toContain("\u0007")
  })

  it("renders CSV as a pane-contained table with scoped headers and quoted cells", () => {
    render(
      <FileViewerPane
        artifact={artifact("queue.csv", 'Owner,Note,Count\nFinance,"Ready, reviewed",12')}
        requestedTitle="queue.csv"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(table.parentElement).toHaveClass("overflow-auto")
    expect(within(table).getByRole("columnheader", { name: "Owner" })).toHaveAttribute("scope", "col")
    expect(within(table).getByRole("cell", { name: "Ready, reviewed" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "12" })).toHaveAttribute("data-numeric")
  })

  it("renders plaintext in monospace with whitespace preserved", () => {
    render(
      <FileViewerPane
        artifact={artifact("notes.txt", "first\n    indented")}
        requestedTitle="notes.txt"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByText(/first/).closest("pre")).toHaveClass("font-mono", "whitespace-pre")
  })

  it("opens eligible HTML in a strictly sandboxed Preview", () => {
    render(
      <FileViewerPane
        artifact={artifact("report.html", "<h1>Unsafe preview</h1>")}
        requestedTitle="report.html"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("heading", { name: "report.html" })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: "Unsafe preview" })).toBeNull()
    const frame = screen.getByTitle("Preview report.html")
    expect(frame).toHaveAttribute("sandbox", "")
    expect(frame.getAttribute("srcdoc")).toContain("default-src 'none'")
    expect(frame.getAttribute("srcdoc")).toContain("<h1>Unsafe preview</h1>")
  })

  it("saves an eligible Output explicitly from Work and updates History", async () => {
    const output = artifact("memo.txt", "# Before", "active")
    const onSave = vi.fn().mockResolvedValue({
      artifact: {
        ...output,
        latest_revision_id: "revision-b",
        latest_revision: {
          ...output.latest_revision!,
          revision_id: "revision-b",
          parent_revision_id: "revision-a",
          revision_number: 2,
          content: "# After",
          content_hash: "sha256:after",
          created_by_actor: "candidate",
          created_by_subject: "candidate-1",
          creation_reason: "candidate_save",
          created_at: "2026-08-02T12:05:00Z",
        },
      },
    })
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("tab", { name: "Work" })).toHaveAttribute("data-active")
    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "# After" } })
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    fireEvent.keyDown(editor, { key: "s", ctrlKey: true })
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      base_revision_id: "revision-a",
      base_content_hash: "sha256:test",
      content: "# After",
      client_save_id: expect.any(String),
    })))
    expect(await screen.findByText("Saved as revision 2")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(screen.getByText("Revision 2")).toBeInTheDocument()
    fireEvent.click(screen.getAllByText("Revision details")[0])
    expect(screen.getByText("You")).toBeInTheDocument()
    fireEvent.click(screen.getByText("View changes"))
    expect(screen.getByRole("region", { name: "Revision 2 changes" })).toHaveTextContent("# Before")
    expect(screen.getByRole("region", { name: "Revision 2 changes" })).toHaveTextContent("# After")
  })

  it("opens an assistant-made Markdown document formatted and saves its text from the Edit switch", async () => {
    const output = {
      ...artifact("kickoff_plan", "# Plan\n- **Owner** confirms", "active"),
      artifact_type: "document",
    }
    const onSave = vi.fn().mockResolvedValue({
      artifact: {
        ...output,
        latest_revision_id: "revision-b",
        latest_revision: {
          ...output.latest_revision!,
          revision_id: "revision-b",
          parent_revision_id: "revision-a",
          revision_number: 2,
          content: "# Plan\n- Owner confirms by Friday",
          content_hash: "sha256:after",
          created_by_actor: "candidate",
          creation_reason: "candidate_save",
        },
      },
    })
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="kickoff_plan"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    // Formatted Work, with the editable status and no editor yet.
    expect(screen.getByRole("tab", { name: "Work" })).toHaveAttribute("data-active")
    expect(screen.getByRole("heading", { name: "Plan" })).toBeInTheDocument()
    expect(screen.getByText("Saved · revision 1")).toBeInTheDocument()
    expect(screen.queryByRole("textbox", { name: "Work for kickoff_plan" })).toBeNull()

    // Edit shows the Markdown text with its marks.
    const edit = screen.getByRole("button", { name: "Edit" })
    expect(edit).toHaveAttribute("aria-pressed", "false")
    fireEvent.click(edit)
    const editor = screen.getByRole("textbox", { name: "Work for kickoff_plan" })
    expect(editor).toHaveValue("# Plan\n- **Owner** confirms")
    fireEvent.change(editor, { target: { value: "# Plan\n- Owner confirms by Friday" } })
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    // The formatted view shows the draft, and closing still asks first.
    fireEvent.click(edit)
    expect(screen.getByRole("listitem")).toHaveTextContent("Owner confirms by Friday")
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    expect(screen.getByRole("alertdialog", { name: "Discard unsaved changes?" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }))

    // Save writes the Markdown string as a new revision.
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      base_revision_id: "revision-a",
      base_content_hash: "sha256:test",
      content: "# Plan\n- Owner confirms by Friday",
      client_save_id: expect.any(String),
    }))
    expect(await screen.findByText("Saved as revision 2")).toBeInTheDocument()
  })

  it("keeps a newer revision from replacing a dirty formatted draft and shows the notice", () => {
    const output = {
      ...artifact("kickoff_plan", "# Plan\n- Owner confirms", "active"),
      artifact_type: "document",
    }
    const newer = {
      ...output,
      latest_revision_id: "revision-b",
      latest_revision: {
        ...output.latest_revision!,
        revision_id: "revision-b",
        parent_revision_id: "revision-a",
        revision_number: 2,
        content: "# Plan\n- Assistant version",
        content_hash: "sha256:assistant",
      },
    }
    const pane = (paneArtifact: CandidateWorkspaceArtifact) => (
      <FileViewerPane
        artifact={paneArtifact}
        revisions={[output.latest_revision!]}
        requestedTitle="kickoff_plan"
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onReadLatestArtifact={vi.fn()}
        onClose={vi.fn()}
      />
    )
    const { rerender } = render(pane(output))

    const edit = screen.getByRole("button", { name: "Edit" })
    fireEvent.click(edit)
    fireEvent.change(screen.getByRole("textbox", { name: "Work for kickoff_plan" }), {
      target: { value: "# Plan\n- Your draft" },
    })
    fireEvent.click(edit)
    rerender(pane(newer))

    expect(screen.getByText("The assistant updated this file")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Load latest" })).toBeInTheDocument()
    expect(screen.getByRole("listitem")).toHaveTextContent("Your draft")
    expect(screen.queryByText("Assistant version")).toBeNull()
    fireEvent.click(edit)
    expect(screen.getByRole("textbox", { name: "Work for kickoff_plan" })).toHaveValue("# Plan\n- Your draft")
  })

  it("opens the editable Output Email to Dr. Lee formatted, with the Edit switch to its Markdown text", () => {
    const title = "Email to Dr. Lee"
    const output = { ...artifact(title, "# Memo\n- First point", "active"), artifact_type: "email" }
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle={title}
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("heading", { name: "Memo" })).toBeInTheDocument()
    expect(screen.queryByRole("textbox", { name: `Work for ${title}` })).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Edit" }))
    expect(screen.getByRole("textbox", { name: `Work for ${title}` })).toHaveValue("# Memo\n- First point")
  })

  it("renders an extensionless Source of type document as raw text, as before", () => {
    const source = { ...artifact("kickoff_plan", "# Plan\n- **Owner** confirms"), artifact_type: "document" }
    render(
      <FileViewerPane
        artifact={source}
        requestedTitle="kickoff_plan"
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByText(/# Plan/).closest("pre")).toHaveClass("font-mono", "whitespace-pre")
    expect(screen.queryByRole("heading", { name: "Plan" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Source" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull()
    expect(screen.getByText("Source · read only")).toBeInTheDocument()
  })

  it("pins a dirty Work draft to its pre-rehydration base revision", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const advanced = {
      ...output,
      latest_revision_id: "revision-b",
      latest_revision: {
        ...output.latest_revision!,
        revision_id: "revision-b",
        parent_revision_id: "revision-a",
        revision_number: 2,
        content: "Applied Change Set",
        content_hash: "sha256:applied",
      },
    }
    const onSave = vi.fn().mockResolvedValue({ artifact: advanced })
    const { rerender } = render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
      target: { value: "Your draft" },
    })
    rerender(
      <FileViewerPane
        artifact={advanced}
        revisions={[output.latest_revision!, advanced.latest_revision]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      base_revision_id: "revision-a",
      base_content_hash: "sha256:test",
      content: "Your draft",
    })))
  })

  describe("History restore", () => {
    function outputWithHistory() {
      const base = artifact("memo.txt", "First", "active")
      const revision = (number: number, content: string) => ({
        ...base.latest_revision!,
        revision_id: `revision-${number}`,
        parent_revision_id: number > 1 ? `revision-${number - 1}` : null,
        revision_number: number,
        content,
        content_hash: `sha256:${number}`,
      })
      const revisions = [revision(1, "First"), revision(2, "Second"), revision(3, "Third")]
      const output = { ...base, latest_revision_id: "revision-3", latest_revision: revisions[2] }
      const restored = {
        ...output,
        latest_revision_id: "revision-4",
        latest_revision: {
          ...revision(4, "First"),
          content_hash: "sha256:1",
          created_by_actor: "candidate",
          creation_reason: "candidate_restore" as const,
        },
      }
      return { output, revisions, restored }
    }

    type PaneProps = Parameters<typeof FileViewerPane>[0]

    function renderPane(
      onRestore?: PaneProps["onRestore"],
      { artifact: paneArtifact, revisions: paneRevisions }: Partial<Pick<PaneProps, "artifact" | "revisions">> = {},
    ) {
      const { output, revisions } = outputWithHistory()
      const pane = (props: Partial<PaneProps> = {}) => (
        <FileViewerPane
          artifact={paneArtifact ?? output}
          revisions={paneRevisions ?? revisions}
          requestedTitle="memo.txt"
          loading={false}
          error={null}
          editable
          onSave={vi.fn()}
          onRestore={onRestore}
          onClose={vi.fn()}
          {...props}
        />
      )
      const { rerender } = render(pane())
      return { rerender: (props: Partial<PaneProps>) => rerender(pane(props)) }
    }

    function revisionCard(number: number) {
      return within(screen.getByText(`Revision ${number}`).closest("li")!)
    }

    it("restores the chosen revision on the current base and shows the new revision", async () => {
      const { restored } = outputWithHistory()
      const onRestore = vi.fn().mockResolvedValue({ artifact: restored })
      renderPane(onRestore)

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      expect(revisionCard(3).queryByRole("button", { name: "Restore this version" })).toBeNull()
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))

      await waitFor(() => expect(onRestore).toHaveBeenCalledWith("revision-1", {
        base_revision_id: "revision-3",
        base_content_hash: "sha256:3",
        client_save_id: expect.any(String),
      }))
      expect(await screen.findByText("Revision 4")).toBeInTheDocument()
      fireEvent.click(revisionCard(4).getByText("Revision details"))
      expect(revisionCard(4).getByText("Restored")).toBeInTheDocument()
      fireEvent.click(screen.getByRole("tab", { name: "Work" }))
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("First")
    })

    it("labels an AI change revision without its Change Set id", () => {
      const { output, revisions } = outputWithHistory()
      const aiChange = {
        ...revisions[2],
        created_by_actor: "ai_assistant",
        created_from_changeset_id: "cs-a1b2c3",
        creation_reason: "changeset_apply" as const,
      }
      renderPane(undefined, {
        artifact: { ...output, latest_revision: aiChange },
        revisions: [revisions[0], revisions[1], aiChange],
      })

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(3).getByText("Revision details"))
      expect(revisionCard(3).getByText("AI change")).toBeInTheDocument()
      expect(revisionCard(3).queryByText(/cs-a1b2c3/)).toBeNull()
    })

    it("asks before a restore discards unsaved text", async () => {
      const { restored } = outputWithHistory()
      const onRestore = vi.fn().mockResolvedValue({ artifact: restored })
      renderPane(onRestore)

      fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
        target: { value: "Your draft" },
      })
      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(2).getByRole("button", { name: "Restore this version" }))

      const prompt = screen.getByRole("alertdialog", { name: "Discard unsaved changes?" })
      expect(onRestore).not.toHaveBeenCalled()
      fireEvent.click(within(prompt).getByRole("button", { name: "Restore and discard my draft" }))

      await waitFor(() => expect(onRestore).toHaveBeenCalledWith("revision-2", expect.objectContaining({
        base_revision_id: "revision-3",
      })))
    })

    it("disables every restore while one runs and shows an alert when it fails", async () => {
      let rejectRestore: (error: Error) => void = () => {}
      const onRestore = vi.fn().mockImplementation(
        () => new Promise((_resolve, reject) => { rejectRestore = reject }),
      )
      renderPane(onRestore)

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))

      const running = await revisionCard(1).findByRole("button", { name: "Restoring…" })
      expect(running).toHaveAttribute("aria-busy", "true")
      expect(running).toBeDisabled()
      expect(revisionCard(2).getByRole("button", { name: "Restore this version" })).toBeDisabled()
      fireEvent.click(revisionCard(2).getByRole("button", { name: "Restore this version" }))
      expect(onRestore).toHaveBeenCalledTimes(1)

      rejectRestore(new TypeError("Failed to fetch"))

      expect(await revisionCard(1).findByRole("alert")).toHaveTextContent(
        "Restore failed. Try again.",
      )
      expect(screen.queryByText("Failed to fetch")).toBeNull()
      expect(revisionCard(1).getByRole("button", { name: "Restore this version" })).toBeEnabled()
    })

    it("locks the editor while a restore runs, and keeps the running control until it settles", async () => {
      const { restored } = outputWithHistory()
      let resolveRestore: (value: { artifact: typeof restored }) => void = () => {}
      const onRestore = vi.fn().mockImplementation(
        () => new Promise((resolve) => { resolveRestore = resolve }),
      )
      const { rerender } = renderPane(onRestore)

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))
      await revisionCard(1).findByRole("button", { name: "Restoring…" })

      // A poll can bring the restored revision in before the request settles.
      rerender({ artifact: restored })
      expect(revisionCard(1).getByRole("button", { name: "Restoring…" })).toBeDisabled()

      fireEvent.click(screen.getByRole("tab", { name: "Work" }))
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toBeDisabled()

      resolveRestore({ artifact: restored })
      await waitFor(() => expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toBeEnabled())
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("First")
    })

    it("keeps the draft and the newer revision when a restore meets a stale base, then retries on it", async () => {
      const { revisions } = outputWithHistory()
      const newer = { ...revisions[2], revision_id: "revision-4", parent_revision_id: "revision-3", revision_number: 4, content: "Fourth", content_hash: "sha256:4" }
      const onRestore = vi.fn().mockRejectedValueOnce(
        new CandidateApiError("The file changed.", 409, "stale_base_revision", newer),
      ).mockReturnValueOnce(new Promise(() => {}))
      renderPane(onRestore)

      fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
        target: { value: "Your draft" },
      })
      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))
      fireEvent.click(screen.getByRole("button", { name: "Restore and discard my draft" }))

      expect(await revisionCard(1).findByRole("alert")).toHaveTextContent(
        "This file has a newer version now. Try the restore again.",
      )
      expect(screen.queryByText("Restore failed. Try again.")).toBeNull()
      expect(screen.getByText("Revision 4")).toBeInTheDocument()

      fireEvent.click(screen.getByRole("tab", { name: "Work" }))
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Your draft")

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))
      fireEvent.click(screen.getByRole("button", { name: "Restore and discard my draft" }))
      await waitFor(() => expect(onRestore).toHaveBeenCalledTimes(2))
      expect(onRestore.mock.calls[1]).toEqual(["revision-1", expect.objectContaining({
        base_revision_id: "revision-4",
        base_content_hash: "sha256:4",
      })])
      expect(onRestore.mock.calls[1][1].client_save_id).not.toBe(onRestore.mock.calls[0][1].client_save_id)
    })

    it("disables the retry when the stale response already holds the target's content", async () => {
      const { revisions } = outputWithHistory()
      const newer = { ...revisions[0], revision_id: "revision-4", parent_revision_id: "revision-3", revision_number: 4 }
      const onRestore = vi.fn().mockRejectedValue(
        new CandidateApiError("The file changed.", 409, "stale_base_revision", newer),
      )
      renderPane(onRestore)

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(revisionCard(1).getByRole("button", { name: "Restore this version" }))

      expect(await revisionCard(1).findByRole("alert")).toHaveTextContent(
        "This file has a newer version now. Try the restore again.",
      )
      expect(revisionCard(1).getByRole("button", { name: "Restore this version" })).toBeDisabled()
    })

    it("shows restore disabled where the server would refuse it", () => {
      const { output, revisions } = outputWithHistory()
      const sameAsNewest = { ...revisions[0], content_hash: revisions[2].content_hash }
      renderPane(vi.fn(), { revisions: [sameAsNewest, revisions[1], revisions[2]] })

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      expect(revisionCard(1).getByRole("button", { name: "Restore this version" })).toBeDisabled()
      expect(revisionCard(2).getByRole("button", { name: "Restore this version" })).toBeEnabled()
      expect(revisionCard(3).queryByRole("button", { name: "Restore this version" })).toBeNull()
      cleanup()

      renderPane(vi.fn(), { artifact: { ...output, status: "generated_evidence" } })
      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      expect(revisionCard(2).getByRole("button", { name: "Restore this version" })).toBeDisabled()
    })
  })

  it("does not expose Source editing for an unsupported Output format", () => {
    const output = artifact("brief.pdf", "PDF placeholder", "active")
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="brief.pdf"
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={vi.fn()}
      />,
    )

    expect(screen.queryByRole("tab", { name: "Source" })).toBeNull()
    expect(screen.getByText("Source · read only")).toBeInTheDocument()
  })

  it("prompts before closing a dirty draft", () => {
    const output = artifact("memo.txt", "Before", "active")
    const onClose = vi.fn()
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={vi.fn()}
        onClose={onClose}
      />,
    )

    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "Your draft" } })
    fireEvent.click(screen.getByRole("button", { name: "Close file" }))
    expect(screen.getByRole("alertdialog", { name: "Discard unsaved changes?" })).toHaveAttribute(
      "aria-modal",
      "true",
    )
    expect(onClose).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }))
  })

  it("keeps a dirty draft when encountering a conflict", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const current = {
      ...output.latest_revision!,
      revision_id: "revision-current",
      revision_number: 2,
      content: "Latest saved version",
      content_hash: "sha256:latest",
    }
    const onSave = vi.fn().mockRejectedValue(
      new CandidateApiError("stale_base_revision", 409, "stale_base_revision", current),
    )
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "Your draft" } })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await waitFor(() => {
      expect(screen.getByRole("textbox", { name: "Conflicting draft" })).toHaveValue("Your draft")
      expect(screen.getByRole("textbox", { name: "Latest saved content" })).toHaveValue("Latest saved version")
    })
    // The conflict replaces the editor, so the first resolution control takes focus.
    expect(screen.getByRole("button", { name: "Return to editor" })).toHaveFocus()

    fireEvent.click(screen.getByRole("button", { name: "Return to editor" }))
    expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Your draft")
  })

  it("rebases a kept draft onto the conflicting revision so the retry saves the candidate's text", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const current = {
      ...output.latest_revision!,
      revision_id: "revision-current",
      revision_number: 2,
      content: "Latest saved version",
      content_hash: "sha256:latest",
    }
    const onSave = vi
      .fn()
      .mockRejectedValueOnce(
        new CandidateApiError("stale_base_revision", 409, "stale_base_revision", current),
      )
      .mockImplementation(async () => ({
        artifact: {
          ...output,
          latest_revision_id: "revision-mine",
          latest_revision: { ...current, revision_id: "revision-mine", revision_number: 3, content: "Your draft" },
        },
      }))
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
      target: { value: "Your draft" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Return to editor" })).toBeInTheDocument())

    fireEvent.click(screen.getByRole("button", { name: "Return to editor" }))
    fireEvent.click(screen.getByRole("button", { name: /save/i }))

    // Keeping the draft rebases it onto the revision that caused the conflict, so
    // the retry carries the latest base and lands the candidate's text — without
    // the rebase it would re-conflict against the same revision forever.
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1][0]).toMatchObject({
      base_revision_id: "revision-current",
      base_content_hash: "sha256:latest",
      content: "Your draft",
    })
    expect(await screen.findByText("Saved as revision 3")).toBeInTheDocument()
  })

  it("loads the server's newest revision, not the cached conflict, when the candidate takes the latest", async () => {
    // A Change Set can land while the conflict is on screen, so the cached
    // conflict revision may already be superseded. Load latest re-reads.
    const output = artifact("memo.txt", "Before", "active")
    const cachedConflict = {
      ...output.latest_revision!,
      revision_id: "revision-current",
      revision_number: 2,
      content: "Latest saved version",
      content_hash: "sha256:latest",
    }
    const newerRevision = {
      ...cachedConflict,
      revision_id: "revision-newer",
      revision_number: 3,
      content: "Newer server version",
      content_hash: "sha256:newer",
    }
    const onSave = vi.fn().mockRejectedValue(
      new CandidateApiError("stale_base_revision", 409, "stale_base_revision", cachedConflict),
    )
    const onReadLatestArtifact = vi.fn().mockResolvedValue({
      ...output,
      latest_revision_id: newerRevision.revision_id,
      latest_revision: newerRevision,
    })
    const onArtifactUpdated = vi.fn()
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onReadLatestArtifact={onReadLatestArtifact}
        onArtifactUpdated={onArtifactUpdated}
        onClose={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
      target: { value: "Your draft" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Load latest" })).toBeInTheDocument())

    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))

    expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Newer server version")
    expect(onArtifactUpdated).toHaveBeenCalledWith(
      expect.objectContaining({ latest_revision_id: "revision-newer" }),
    )

    // The next save is based on what was actually loaded.
    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
      target: { value: "Newer server version, edited" },
    })
    fireEvent.click(screen.getByRole("button", { name: /save/i }))
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1][0]).toMatchObject({
      base_revision_id: "revision-newer",
      base_content_hash: "sha256:newer",
    })
  })

  it("keeps the conflict and the draft when loading the latest revision fails", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const current = {
      ...output.latest_revision!,
      revision_id: "revision-current",
      revision_number: 2,
      content: "Latest saved version",
      content_hash: "sha256:latest",
    }
    const onSave = vi.fn().mockRejectedValue(
      new CandidateApiError("stale_base_revision", 409, "stale_base_revision", current),
    )
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onReadLatestArtifact={vi.fn().mockRejectedValue(new TypeError("Failed to fetch"))}
        onClose={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
      target: { value: "Your draft" },
    })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Load latest" })).toBeInTheDocument())

    fireEvent.click(screen.getByRole("button", { name: "Load latest" }))

    expect(
      await screen.findByText("Your changes weren’t saved. Check your connection and try again."),
    ).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Conflicting draft" })).toHaveValue("Your draft")
    expect(screen.getByRole("button", { name: "Load latest" })).toBeEnabled()
  })

  it("settles back to an idle state (no stuck saving, no alert) when a save hits the attempt deadline", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const onSave = vi.fn().mockRejectedValue(
      new CandidateApiError(
        "The workspace request could not be completed.",
        409,
        "candidate_session_time_expired",
      ),
    )
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "a late edit past the deadline" } })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())

    // The deadline 409 is neither an alert nor a false "saved" — WS19 P-3 ignores it.
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.queryByText("Saving revision…")).toBeNull()
    expect(screen.queryByText(/Saved as revision/)).toBeNull()

    // The pane's OWN state settled back to idle (not stuck "saving", not "failed"):
    // the editor and a plain "Save" control are interactive again. A "failed" state
    // would relabel the control "Retry Save", so /^Save/ finding it proves clean/idle.
    const save = screen.getByRole("button", { name: /^Save/ })
    expect(save).toBeEnabled()
    expect(save).not.toHaveTextContent("Retry Save")
    expect(editor).toBeEnabled()
  })

  it("shows candidate-safe copy, not the raw browser error, when an Output save fails offline", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const onSave = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"))
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "an offline edit" } })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    expect(
      await screen.findByText("Your changes weren’t saved. Check your connection and try again."),
    ).toBeInTheDocument()
    // The raw browser error never reaches the candidate, and a retry is offered.
    expect(screen.queryByText("Failed to fetch")).toBeNull()
    expect(screen.getByRole("button", { name: /^Retry Save/ })).toBeInTheDocument()
  })

  it("passes a CandidateApiError's sanitized save message through unchanged", async () => {
    const output = artifact("memo.txt", "Before", "active")
    const onSave = vi.fn().mockRejectedValue(
      new CandidateApiError("That output can no longer be edited.", 409, "artifact_locked"),
    )
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="memo.txt"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onClose={vi.fn()}
      />,
    )

    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "an edit" } })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await waitFor(() => expect(onSave).toHaveBeenCalled())
    // Server-provided, already-sanitized detail reaches the candidate verbatim.
    expect(await screen.findByText("That output can no longer be edited.")).toBeInTheDocument()
    expect(
      screen.queryByText("Your changes weren’t saved. Check your connection and try again."),
    ).toBeNull()
    expect(screen.getByRole("button", { name: /^Retry Save/ })).toBeInTheDocument()
  })

  it("renders an xlsx projection as one tab per sheet with real tables", () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "budget.xlsx",
          [
            "## Sheet: Budget",
            "| Line | Amount |",
            "| --- | --- |",
            "| Ads | 1200 |",
            "",
            "## Sheet: Notes",
            "Freeform note without a table.",
          ].join("\n"),
        )}
        requestedTitle="budget.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("tab", { name: "Budget" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "Notes" })).toBeInTheDocument()

    // The sheet-tab strip must grow to a second row when the names wrap rather
    // than keeping a fixed height and letting a wrapped tab paint behind the
    // table (the clipped-sheet-name-behind-the-grid bleed).
    const sheetTabs = screen.getByRole("tablist", { name: "Workbook sheets" })
    expect(sheetTabs).toHaveClass("flex-wrap")
    expect(sheetTabs).not.toHaveClass("group-data-horizontal/tabs:h-8")

    // The default sheet renders as a real table, not raw pipe text.
    const budgetPanel = screen.getByRole("tabpanel", { name: "Budget" })
    const table = within(budgetPanel).getByRole("table")
    expect(within(table).getByRole("columnheader", { name: "Line" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "Ads" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "1200" })).toBeInTheDocument()

    // A non-tabular sheet falls back to plain text within that sheet.
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    const notesPanel = screen.getByRole("tabpanel", { name: "Notes" })
    expect(within(notesPanel).getByText("Freeform note without a table.")).toBeInTheDocument()
    expect(within(notesPanel).queryByRole("table")).toBeNull()
  })

  it("keeps an unparseable xlsx table row as text instead of dropping it", () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "ledger.xlsx",
          [
            "## Sheet: Ledger",
            "| Line | Amount |",
            "| --- | --- |",
            "| Ads | 1200 |",
            "| Ops | 800 | stray |",
          ].join("\n"),
        )}
        requestedTitle="ledger.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(within(table).getByRole("cell", { name: "Ads" })).toBeInTheDocument()
    // The malformed row is not silently masked; it renders as text, not a cell.
    expect(screen.getByText(/stray/)).toBeInTheDocument()
    expect(screen.queryByRole("cell", { name: "stray" })).toBeNull()
  })

  it("falls back to raw text when an xlsx projection has no sheet headings", () => {
    render(
      <FileViewerPane
        artifact={artifact("raw.xlsx", "no sheet markers here\njust text")}
        requestedTitle="raw.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByText(/no sheet markers here/).closest("pre")).toHaveClass("font-mono", "whitespace-pre")
    expect(screen.queryByRole("table")).toBeNull()
  })

  it("renders TAB-separated xlsx sheets as tables and keeps stray lines as text", () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "people_directory.xlsx",
          [
            "## Sheet: Directory",
            "Employee ID\tName\tTeam",
            "E-001\tRenée Dupont\tSales — West",
            "E-002\t山田太郎\tProduct (Marketing)",
            "Note: headcount excludes contractors.",
            "## Sheet: Summary",
            "Metric\tValue",
          ].join("\n"),
        )}
        requestedTitle="people_directory.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    // The first TSV row is the header; unicode, em-dash, and comma/paren cells survive.
    const directory = screen.getByRole("tabpanel", { name: "Directory" })
    const table = within(directory).getByRole("table")
    expect(within(table).getByRole("columnheader", { name: "Employee ID" })).toBeInTheDocument()
    expect(within(table).getByRole("columnheader", { name: "Team" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "Renée Dupont" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "山田太郎" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "Sales — West" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "Product (Marketing)" })).toBeInTheDocument()

    // A non-tabular line within the sheet renders as text, not a masked cell.
    expect(within(directory).getByText(/headcount excludes contractors/)).toBeInTheDocument()
    expect(within(directory).queryByRole("cell", { name: /headcount/ })).toBeNull()

    // A header-only sheet still renders as a table.
    fireEvent.click(screen.getByRole("tab", { name: "Summary" }))
    const summaryTable = within(screen.getByRole("tabpanel", { name: "Summary" })).getByRole("table")
    expect(within(summaryTable).getByRole("columnheader", { name: "Metric" })).toBeInTheDocument()
    expect(within(summaryTable).getByRole("columnheader", { name: "Value" })).toBeInTheDocument()
  })

  it("preserves all nine columns of the authoritative directory projection per row", () => {
    // Excerpt of the deployed pilot family's people_directory.xlsx projection
    // (header + 3 fictional rows) — the real nine-column TSV shape.
    render(
      <FileViewerPane
        artifact={artifact(
          "people_directory.xlsx",
          [
            "## Sheet: Directory",
            "Employee ID\tName\tTeam\tRole\tWork Location\tTime Zone\tEmail\tDietary / Accessibility Notes\tRelevant Recent Work",
            "MH-1042\tAisha Bello\tSales – West\tRegional Sales Director, West\tPortland HQ\tPT\taisha.bello@meridianhomesupply.com\tUses a wheelchair — requires step-free access and 36in clearance at seating\tOwns West region number; escalated the SwiftSeal shortfall in the Aug forecast call",
            "MH-1108\tMarcus Bell\tSales – West\tKey Account Manager – Mass & Hardware\tPortland HQ\tPT\tmarcus.bell@meridianhomesupply.com\t—\tHolds the Mass retailer relationships; collected shelf-reset and buyer feedback in Jun–Aug",
            "MH-1233\tMarisol Bell-Ortega\tSales – West\tSales Operations Analyst\tPortland HQ\tPT\tmarisol.bell-ortega@meridianhomesupply.com\t—\tMaintains the West forecast model and territory dashboards",
          ].join("\n"),
        )}
        requestedTitle="people_directory.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(within(table).getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
      "Employee ID",
      "Name",
      "Team",
      "Role",
      "Work Location",
      "Time Zone",
      "Email",
      "Dietary / Accessibility Notes",
      "Relevant Recent Work",
    ])

    // Three data rows survive; one asserted cell-exact (all nine columns, in order).
    const dataRows = within(table).getAllByRole("row").slice(1)
    expect(dataRows).toHaveLength(3)
    const aishaRow = dataRows.find((row) => within(row).queryByText("MH-1042"))
    expect(aishaRow).toBeDefined()
    expect(within(aishaRow!).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "MH-1042",
      "Aisha Bello",
      "Sales – West",
      "Regional Sales Director, West",
      "Portland HQ",
      "PT",
      "aisha.bello@meridianhomesupply.com",
      "Uses a wheelchair — requires step-free access and 36in clearance at seating",
      "Owns West region number; escalated the SwiftSeal shortfall in the Aug forecast call",
    ])
    expect(within(table).getByRole("cell", { name: "Marcus Bell" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "Marisol Bell-Ortega" })).toBeInTheDocument()
  })

  it("pads a TSV row shorter than the header without truncating its cells", () => {
    render(
      <FileViewerPane
        artifact={artifact("ragged.xlsx", ["## Sheet: Data", "Col A\tCol B\tCol C", "left\tmiddle"].join("\n"))}
        requestedTitle="ragged.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(within(table).getAllByRole("columnheader")).toHaveLength(3)
    const cells = within(within(table).getAllByRole("row")[1]).getAllByRole("cell")
    expect(cells.map((cell) => cell.textContent)).toEqual(["left", "middle", ""])
  })

  it("grows the column count for a TSV row with extra cells, dropping nothing", () => {
    render(
      <FileViewerPane
        artifact={artifact("wide.xlsx", ["## Sheet: Data", "Col A\tCol B", "a\tb\tEXTRA"].join("\n"))}
        requestedTitle="wide.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(within(table).getAllByRole("columnheader")).toHaveLength(3)
    const cells = within(within(table).getAllByRole("row")[1]).getAllByRole("cell")
    expect(cells.map((cell) => cell.textContent)).toEqual(["a", "b", "EXTRA"])
  })

  it("shows an empty xlsx projection as raw text, not a broken workbook", () => {
    render(
      <FileViewerPane
        artifact={artifact("empty.xlsx", "")}
        requestedTitle="empty.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.queryByRole("table")).toBeNull()
    expect(screen.queryByRole("tab", { name: "Data" })).toBeNull()
    expect(screen.getByText("No content.").closest("pre")).toHaveClass("font-mono")
  })

  it("toggles a read-only markdown preview between formatted and raw source", () => {
    render(
      <FileViewerPane
        artifact={artifact("guide.md", "# Guide\n- point one")}
        requestedTitle="guide.md"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    // Formatted by default.
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()
    const toggle = screen.getByRole("button", { name: "Source" })
    expect(toggle).toHaveAttribute("aria-pressed", "false")

    // Flip to raw: the markdown syntax shows literally and the heading disappears.
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "true")
    expect(screen.queryByRole("heading", { name: "Guide" })).toBeNull()
    expect(screen.getByText(/# Guide/).closest("pre")).toHaveClass("font-mono")

    // Flip back to formatted.
    fireEvent.click(toggle)
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()
  })

  it("records the Source switch, and Source again when Preview comes back from History with it on", () => {
    const onView = vi.fn()
    const output = artifact("guide.md", "# Guide", "active")
    render(
      <FileViewerPane
        artifact={output}
        revisions={[output.latest_revision!]}
        requestedTitle="guide.md"
        loading={false}
        error={null}
        onView={onView}
        onClose={vi.fn()}
      />,
    )
    expect(onView).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Source" }))
    expect(onView).toHaveBeenLastCalledWith("artifact-guide.md", { view_mode: "source", revision_id: "revision-a" })

    fireEvent.click(screen.getByRole("tab", { name: "History" }))
    expect(onView).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole("tab", { name: "Preview" }))
    expect(screen.getByText(/# Guide/).closest("pre")).toHaveClass("font-mono")
    expect(onView).toHaveBeenLastCalledWith("artifact-guide.md", { view_mode: "source", revision_id: "revision-a" })

    fireEvent.click(screen.getByRole("button", { name: "Source" }))
    expect(onView).toHaveBeenLastCalledWith("artifact-guide.md", { view_mode: "preview", revision_id: "revision-a" })
    expect(onView).toHaveBeenCalledTimes(3)
  })

  it("hides version tabs for a read-only source but still renders its content", () => {
    render(
      <FileViewerPane
        artifact={artifact("guide.md", "# Guide")}
        requestedTitle="guide.md"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    // Sources are unmodifiable, so there is no History (owner decision 2026-08-25).
    expect(screen.queryByRole("tab", { name: "History" })).toBeNull()
    expect(screen.queryByRole("tab", { name: "Preview" })).toBeNull()
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()
    expect(screen.getByText("Source · read only")).toBeInTheDocument()
    expect(screen.queryByText("Revision 1")).toBeNull()
  })

  it("mounts only the active xlsx sheet, unmounting the previous one on switch", () => {
    render(
      <FileViewerPane
        artifact={artifact("workbook.xlsx", TWO_SHEET_WORKBOOK)}
        requestedTitle="workbook.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    // The default (Budget) sheet is mounted; the inactive (Notes) sheet is not.
    expect(screen.getByRole("cell", { name: "Ads" })).toBeInTheDocument()
    expect(screen.queryByText("Freeform note without a table.")).toBeNull()

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))

    // Switching mounts the incoming sheet and unmounts the outgoing table.
    expect(screen.getByText("Freeform note without a table.")).toBeInTheDocument()
    expect(screen.queryByRole("cell", { name: "Ads" })).toBeNull()
  })

  it("opens a different workbook on its first sheet", () => {
    const { rerender } = render(
      <FileViewerPane
        artifact={artifact("first.xlsx", TWO_SHEET_WORKBOOK)}
        requestedTitle="first.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    const second = artifact(
      "second.xlsx",
      ["## Sheet: First", "Item\tValue", "A\t1", "## Sheet: Second", "Item\tValue", "B\t2"].join("\n"),
    )
    rerender(
      <FileViewerPane
        artifact={second}
        requestedTitle="second.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(screen.getByRole("tabpanel", { name: "First" })).toBeInTheDocument()
    expect(screen.getByRole("cell", { name: "A" })).toBeInTheDocument()
    expect(screen.queryByRole("cell", { name: "B" })).toBeNull()
  })

  it("parses once per workbook, re-parses on new content, and fresh-parses a new artifact", () => {
    const parseSpy = vi.spyOn(coworkWorkbook, "parseWorkbook")
    const first = artifact("workbook.xlsx", TWO_SHEET_WORKBOOK)
    const { rerender } = render(
      <FileViewerPane
        artifact={first}
        requestedTitle="workbook.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    expect(parseSpy).toHaveBeenCalledTimes(1)
    // Revisiting a sheet reads the cached parse — it never re-parses.
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    fireEvent.click(screen.getByRole("tab", { name: "Budget" }))
    expect(parseSpy).toHaveBeenCalledTimes(1)

    // A newer revision with changed content re-parses and shows the new data.
    const revised = {
      ...first,
      latest_revision_id: "revision-2",
      latest_revision: {
        ...first.latest_revision!,
        revision_id: "revision-2",
        revision_number: 2,
        content: ["## Sheet: Budget", "| Line | Amount |", "| --- | --- |", "| Rebrand | 4200 |"].join("\n"),
      },
    }
    rerender(
      <FileViewerPane
        artifact={revised}
        requestedTitle="workbook.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )
    expect(parseSpy).toHaveBeenCalledTimes(2)
    expect(screen.getByRole("cell", { name: "Rebrand" })).toBeInTheDocument()

    // A different artifact parses fresh.
    const other = artifact(
      "other.xlsx",
      ["## Sheet: Ledger", "| Item | Qty |", "| --- | --- |", "| Bolts | 9 |"].join("\n"),
    )
    rerender(
      <FileViewerPane
        artifact={other}
        requestedTitle="other.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )
    expect(parseSpy).toHaveBeenCalledTimes(3)
    expect(screen.getByRole("cell", { name: "Bolts" })).toBeInTheDocument()
    parseSpy.mockRestore()
  })

  it("associates each sheet tab with the panel and labels the panel by the incoming sheet", () => {
    render(
      <FileViewerPane
        artifact={artifact("workbook.xlsx", TWO_SHEET_WORKBOOK)}
        requestedTitle="workbook.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const budgetTab = screen.getByRole("tab", { name: "Budget" })
    const notesTab = screen.getByRole("tab", { name: "Notes" })
    const panel = screen.getByRole("tabpanel", { name: "Budget" })
    // Manual ARIA tabs wiring: every tab controls the panel; the panel is
    // labelled by the active tab (and has an id both tabs point to).
    expect(panel.id).toBeTruthy()
    expect(budgetTab).toHaveAttribute("aria-controls", panel.id)
    expect(notesTab).toHaveAttribute("aria-controls", panel.id)
    expect(panel).toHaveAttribute("aria-labelledby", budgetTab.id)

    // Switching relabels the panel to the INCOMING sheet's tab (not a stale one),
    // so the skeleton shown until paint never carries the previous sheet's name.
    fireEvent.click(notesTab)
    const panelAfter = screen.getByRole("tabpanel", { name: "Notes" })
    expect(panelAfter).toHaveAttribute("aria-labelledby", notesTab.id)
  })

  it("shows the sheet tabs under the sheet and switches sheets from them by click and keyboard", async () => {
    render(
      <FileViewerPane
        artifact={artifact(
          "workbook.xlsx",
          ["## Sheet: First", "Item\tValue", "A\t1", "## Sheet: Second", "Item\tValue", "B\t2"].join("\n"),
        )}
        requestedTitle="workbook.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    // Owner pick 1A: the strip follows the sheet in page order.
    const strip = screen.getByRole("tablist", { name: "Workbook sheets" })
    const panel = screen.getByRole("tabpanel", { name: "First" })
    expect(panel.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    await userEvent.click(within(strip).getByRole("tab", { name: "Second" }))
    expect(await screen.findByRole("cell", { name: "B" })).toBeInTheDocument()
    expect(screen.queryByRole("cell", { name: "A" })).toBeNull()

    const user = userEvent.setup()
    await user.keyboard("{ArrowLeft}")
    const first = within(strip).getByRole("tab", { name: "First" })
    expect(first).toHaveFocus()
    await user.keyboard("{Enter}")
    expect(first).toHaveAttribute("aria-selected", "true")
    expect(await screen.findByRole("cell", { name: "A" })).toBeInTheDocument()
  })

  it("renders every row of a large sheet without containment windowing", () => {
    const lines = ["## Sheet: Big", "Col A\tCol B"]
    for (let index = 1; index <= 500; index += 1) lines.push(`r${index}a\tr${index}b`)
    render(
      <FileViewerPane
        artifact={artifact("big.xlsx", lines.join("\n"))}
        requestedTitle="big.xlsx"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )

    const table = screen.getByRole("table")
    expect(table.tagName).toBe("DIV")
    expect(table).toHaveClass("grid")
    // Total row count is preserved semantically (header + 500 data rows).
    const rows = within(table).getAllByRole("row")
    expect(rows).toHaveLength(501)
    expect(within(table).getByRole("cell", { name: "r1a" })).toBeInTheDocument()
    expect(within(table).getByRole("cell", { name: "r500a" })).toBeInTheDocument()
    // content-visibility's layout containment would force each row's subgrid to
    // compute to `none` (cells stack vertically, off-screen cells drop from the
    // accessibility tree), so no row may carry it.
    for (const row of rows) {
      expect(row.className).not.toContain("content-visibility")
      expect(row.className).not.toContain("contain-intrinsic-size")
    }
  })

  describe("assistant-updated floating notice", () => {
    const editableOutput = () => (artifact("memo.txt", "Before", "active"))
    const newerOutput = (output: ReturnType<typeof editableOutput>) => {
      const newerRevision = {
        ...output.latest_revision!,
        revision_id: "revision-b",
        parent_revision_id: output.latest_revision!.revision_id,
        revision_number: 2,
        content: "Assistant version",
        content_hash: "sha256:assistant",
      }
      return { ...output, latest_revision_id: newerRevision.revision_id, latest_revision: newerRevision }
    }

    function renderNoticePane(onReadLatestArtifact = vi.fn(), onView = vi.fn()) {
      const output = editableOutput()
      const pane = (paneArtifact: CandidateWorkspaceArtifact) => (
        <FileViewerPane
          artifact={paneArtifact}
          revisions={[output.latest_revision!]}
          requestedTitle="memo.txt"
          loading={false}
          error={null}
          editable
          onSave={vi.fn()}
          onReadLatestArtifact={onReadLatestArtifact}
          onView={onView}
          onClose={vi.fn()}
        />
      )
      const { rerender } = render(pane(output))
      return { bringNewerRevision: () => rerender(pane(newerOutput(output))) }
    }

    it("shows the notice when a newer revision arrives under a dirty draft, and not under a clean one", () => {
      const { bringNewerRevision } = renderNoticePane()
      fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
        target: { value: "Your draft" },
      })
      expect(screen.queryByText("The assistant updated this file")).toBeNull()

      bringNewerRevision()

      expect(screen.getByText("The assistant updated this file")).toBeInTheDocument()
      expect(screen.getByRole("button", { name: "Load latest" })).toBeInTheDocument()
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Your draft")

      // The notice floats ABOVE the Save/Cancel control row, never over it: its
      // wrapper reserves the row's height so both controls stay reachable below.
      expect(screen.getByTestId("cowork-updated-notice")).toHaveStyle({
        bottom: `${COWORK_UPDATED_NOTICE_INSET_PX}px`,
      })
      expect(COWORK_UPDATED_NOTICE_INSET_PX).toBeGreaterThan(16)
      expect(screen.getByRole("button", { name: /^Save/ })).toBeInTheDocument()
      expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument()

      // Back to clean: the editor shows the newer revision and the notice goes.
      discardDraft()
      expect(screen.queryByText("The assistant updated this file")).toBeNull()
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Assistant version")
    })

    it("records Work on the draft's base revision, not the one behind Load latest", () => {
      const onView = vi.fn()
      const { bringNewerRevision } = renderNoticePane(vi.fn(), onView)
      fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
        target: { value: "Your draft" },
      })
      bringNewerRevision()

      fireEvent.click(screen.getByRole("tab", { name: "History" }))
      fireEvent.click(screen.getByRole("tab", { name: "Work" }))

      expect(onView).toHaveBeenCalledWith("artifact-memo.txt", { view_mode: "preview", revision_id: "revision-a" })
      expect(onView).toHaveBeenCalledTimes(1)
    })

    it("routes the notice's Load latest through the read-latest path into the conflict view", async () => {
      const onReadLatestArtifact = vi.fn().mockResolvedValue(newerOutput(editableOutput()))
      const { bringNewerRevision } = renderNoticePane(onReadLatestArtifact)

      fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), {
        target: { value: "Your draft" },
      })
      bringNewerRevision()
      fireEvent.click(screen.getByRole("button", { name: "Load latest" }))

      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Return to editor" })).toBeInTheDocument(),
      )
      expect(onReadLatestArtifact).toHaveBeenCalledTimes(1)
      // The draft is preserved; the side-by-side shows the server's latest.
      expect(screen.getByRole("textbox", { name: "Conflicting draft" })).toHaveValue("Your draft")
      expect(screen.getByRole("textbox", { name: "Latest saved content" })).toHaveValue("Assistant version")
      expect(screen.queryByText("The assistant updated this file")).toBeNull()
    })
  })

  describe("deck Preview", () => {
    const SAMPLE_DECK = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")

    function deckArtifact(content: string = SAMPLE_DECK): CandidateWorkspaceArtifact {
      const base = artifact("q3-workforce-plan.html", content)
      return served({
        ...base,
        status: "active",
        latest_revision: {
          ...base.latest_revision!,
          metadata: { path: "outputs/q3-workforce-plan.html", content_mode: "deck_html_v1" },
        },
      })
    }

    function canvasRoot(): ShadowRoot {
      return screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!
    }

    function shownSlide(): string | null | undefined {
      return canvasRoot().querySelector("section[data-deck-current]")?.getAttribute("data-id")
    }

    // jsdom keeps no selection inside a shadow root and has no layout, so the
    // browser's composed range and the geometry are stood in for.
    function selectInCanvas(start: [Node, number], end: [Node, number]) {
      let range: StaticRange | null = new StaticRange({
        startContainer: start[0],
        startOffset: start[1],
        endContainer: end[0],
        endOffset: end[1],
      })
      const selection = {
        get rangeCount() {
          return range ? 1 : 0
        },
        getComposedRanges: () => (range ? [range] : []),
        getRangeAt: () => null,
        removeAllRanges: () => {
          range = null
          document.dispatchEvent(new Event("selectionchange"))
        },
      } as unknown as Selection
      vi.spyOn(document, "getSelection").mockReturnValue(selection)
      vi.spyOn(window, "getSelection").mockReturnValue(selection)
      act(() => {
        document.dispatchEvent(new Event("selectionchange"))
      })
    }

    type Box = { left: number; right: number; top: number; bottom: number }

    const ELEMENT_BOX = Element.prototype.getBoundingClientRect

    // The pane is the tab panel that scrolls the preview; the window is jsdom's 1024 × 768.
    // The selection is one line box, or a list of them for a selection that wraps.
    // The shown slide fills the pane unless a case scrolls the slide's own text.
    function stubGeometry(pane: Box) {
      const selected: { current: Box | Box[] } = { current: { left: 0, right: 0, top: 0, bottom: 0 } }
      const slideBox = { current: pane }
      const panel = document.querySelector("[data-deck-preview]")!.closest('[role="tabpanel"]')!
      vi.spyOn(panel, "getBoundingClientRect").mockReturnValue(
        { ...pane, width: pane.right - pane.left, height: pane.bottom - pane.top, x: pane.left, y: pane.top } as DOMRect,
      )
      vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function slideRect(this: Element) {
        if (!this.matches("section[data-slide]")) return ELEMENT_BOX.call(this)
        const box = slideBox.current
        return { ...box, width: box.right - box.left, height: box.bottom - box.top, x: box.left, y: box.top } as DOMRect
      })
      Range.prototype.getClientRects = function getClientRects() {
        const lines = Array.isArray(selected.current) ? selected.current : [selected.current]
        return lines.map((box) => (
          { ...box, width: box.right - box.left, height: box.bottom - box.top, x: box.left, y: box.top }
        )) as unknown as DOMRectList
      }
      return { panel, selected, slideBox }
    }

    function renderDeckOnSlide3(onAddContext = vi.fn(async () => undefined)) {
      render(
        <FileViewerPane
          artifact={deckArtifact()}
          requestedTitle="q3-workforce-plan.html"
          loading={false}
          error={null}
          onAddContext={onAddContext}
          onClose={vi.fn()}
        />,
      )
      fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
      return Array.from(canvasRoot().querySelector('[data-id="s3-b1"]')!.childNodes)
    }

    // The visible bubble is the Selection toolbar; its measuring copy has no role.
    function bubblePosition() {
      return screen.queryByRole("toolbar", { name: "Selection" })?.style
    }

    afterEach(() => {
      vi.restoreAllMocks()
      Reflect.deleteProperty(Range.prototype, "getClientRects")
    })

    it("mounts the sanitized deck in a shadow root, with no iframe and no text editor", () => {
      render(
        <FileViewerPane
          artifact={deckArtifact()}
          requestedTitle="q3-workforce-plan.html"
          loading={false}
          error={null}
          editable
          onSave={vi.fn()}
          onClose={vi.fn()}
        />,
      )

      expect(document.querySelector("iframe")).toBeNull()
      expect(screen.queryByRole("textbox")).toBeNull()
      expect(screen.getByRole("tab", { name: "Preview" })).toBeInTheDocument()
      expect(screen.getByRole("tab", { name: "History" })).toBeInTheDocument()
      expect(screen.queryByRole("tab", { name: "Work" })).toBeNull()
      expect(screen.getByText("Saved · revision 1")).toBeInTheDocument()
      expect(canvasRoot().querySelectorAll("main[data-deck] > section[data-slide]")).toHaveLength(6)
      expect(canvasRoot().querySelector("style")!.textContent).toContain(":host{--deck-accent:#0b3d91;")
      expect(shownSlide()).toBe("s1")
      expect(screen.getByRole("group", { name: "Slide 1 of 6" })).toBeInTheDocument()
      const film = screen.getByRole("group", { name: "Slides" })
      expect(within(film).getAllByRole("button").map((thumb) => thumb.getAttribute("aria-label"))).toEqual(
        ["Slide 1", "Slide 2", "Slide 3", "Slide 4", "Slide 5", "Slide 6"],
      )
      expect(within(film).getByRole("button", { name: "Slide 1" })).toHaveAttribute("aria-current", "true")
      expect(screen.getByText("1 / 6")).toBeInTheDocument()
    })

    it("scales the 960 px slide box to the canvas width", () => {
      vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(688)
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      expect(screen.getByTestId("deck-canvas").style.getPropertyValue("--slide-scale")).toBe(String(688 / 960))
    })

    it("mounts every shadow host inside a paint-contained frame", () => {
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      const hosts = Array.from(document.querySelectorAll("*")).filter((element) => element.shadowRoot)
      expect(hosts).toHaveLength(7)
      expect(canvasRoot().host.parentElement!.className).toContain("[contain:paint]")
      const thumbnailFrames = screen.getAllByTestId("deck-thumbnail-frame")
      expect(thumbnailFrames).toHaveLength(6)
      for (const frame of thumbnailFrames) {
        expect(frame.className).toContain("[contain:strict]")
        expect(frame.firstElementChild!.shadowRoot).not.toBeNull()
      }
    })

    it.each([
      ["a script", '<h1 data-id="s1-title">Q3 workforce plan<script>alert(1)</script></h1>'],
    ])("refuses a deck with %s: the alert shows and nothing mounts", (_label, title) => {
      const hostile = SAMPLE_DECK.replace('<h1 data-id="s1-title">Q3 workforce plan</h1>', title)
      render(
        <FileViewerPane artifact={deckArtifact(hostile)} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      expect(screen.getByRole("alert")).toHaveTextContent("This deck can’t be shown, reload the workspace.")
      expect(Array.from(document.querySelectorAll("*")).filter((element) => element.shadowRoot)).toEqual([])
      expect(document.querySelector("script, img, iframe, [src], [onclick], [id='title']")).toBeNull()
      expect(screen.queryByText("Q3 workforce plan")).toBeNull()
      expect(screen.queryByTestId("deck-canvas")).toBeNull()
    })

    it("moves between slides from the filmstrip and the arrow keys", () => {
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
      expect(shownSlide()).toBe("s3")
      expect(screen.getByRole("button", { name: "Slide 3" })).toHaveAttribute("aria-current", "true")
      expect(screen.getByRole("button", { name: "Slide 1" })).not.toHaveAttribute("aria-current")

      const stage = screen.getByRole("group", { name: "Slide 3 of 6" })
      fireEvent.keyDown(stage, { key: "ArrowRight" })
      expect(shownSlide()).toBe("s4")
      expect(screen.getByText("4 / 6")).toBeInTheDocument()
      fireEvent.keyDown(stage, { key: "ArrowLeft" })
      fireEvent.keyDown(stage, { key: "ArrowLeft" })
      expect(shownSlide()).toBe("s2")
      // Shift+Arrow extends a text selection; it does not change the slide.
      fireEvent.keyDown(stage, { key: "ArrowLeft", shiftKey: true })
      expect(shownSlide()).toBe("s2")
      fireEvent.keyDown(stage, { key: "ArrowLeft" })
      fireEvent.keyDown(stage, { key: "ArrowLeft" })
      expect(shownSlide()).toBe("s1")
      expect(screen.getByRole("group", { name: "Slide 1 of 6" })).toBeInTheDocument()
    })

    it("keeps the arrow keys working after a thumbnail click", () => {
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      const thumbnail = screen.getByRole("button", { name: "Slide 3" })
      thumbnail.focus()
      fireEvent.click(thumbnail)
      fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" })

      expect(document.activeElement).toBe(thumbnail)
      expect(shownSlide()).toBe("s4")
      expect(screen.getByRole("button", { name: "Slide 4" })).toHaveAttribute("aria-current", "true")
    })

    it("leaves the arrow keys to the Notes control and Add to chat, and to a handler that took them", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      const { selected } = stubGeometry({ left: 100, right: 560, top: 0, bottom: 700 })
      selected.current = { left: 200, right: 320, top: 280, bottom: 300 }
      selectInCanvas([lead, 5], [tail, 4])

      const notes = screen.getByRole("button", { name: "Notes" })
      notes.focus()
      fireEvent.keyDown(notes, { key: "ArrowRight" })
      const add = screen.getByRole("button", { name: "Add to chat" })
      add.focus()
      fireEvent.keyDown(add, { key: "ArrowRight" })
      expect(shownSlide()).toBe("s3")
      expect(screen.getByRole("button", { name: "Add to chat" })).toBe(add)

      const stage = screen.getByRole("group", { name: "Slide 3 of 6" })
      stage.addEventListener("keydown", (event) => event.preventDefault())
      fireEvent.keyDown(stage, { key: "ArrowRight" })
      expect(shownSlide()).toBe("s3")
    })

    it("keeps a deck link from navigating on a click or a middle click", () => {
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )
      fireEvent.click(screen.getByRole("button", { name: "Slide 4" }))
      const link = canvasRoot().querySelector('[data-id="s4-note"] a')!

      for (const type of ["click", "auxclick"]) {
        const event = new MouseEvent(type, { bubbles: true, composed: true, cancelable: true, button: type === "click" ? 0 : 1 })
        link.dispatchEvent(event)
        expect(event.defaultPrevented, type).toBe(true)
      }
    })

    it("toggles the current slide's notes from the tab row, shows them under the filmstrip, and offers no toggle without notes", () => {
      render(
        <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} onClose={vi.fn()} />,
      )

      expect(screen.queryByRole("button", { name: "Notes" })).toBeNull()
      fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
      const toggle = screen.getByRole("button", { name: "Notes" })
      expect(toggle).toHaveAttribute("aria-pressed", "false")
      // The tab row holds the tablist and, at its right end, Notes and the status.
      expect(toggle.closest("div")!.parentElement!.contains(screen.getByRole("tablist"))).toBe(true)
      expect(document.querySelector("[data-deck-preview]")!.contains(toggle)).toBe(false)
      expect(screen.queryByRole("region", { name: "Notes" })).toBeNull()

      fireEvent.click(toggle)
      expect(toggle).toHaveAttribute("aria-pressed", "true")
      const notes = screen.getByRole("region", { name: "Notes" })
      expect(notes).toHaveTextContent("Operations hiring ran two weeks behind plan because the Reno depot opened late.")
      expect(screen.getByRole("group", { name: "Slides" }).compareDocumentPosition(notes) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

      fireEvent.click(screen.getByRole("button", { name: "Slide 4" }))
      expect(screen.queryByRole("button", { name: "Notes" })).toBeNull()
      expect(screen.queryByRole("region", { name: "Notes" })).toBeNull()

      fireEvent.click(screen.getByRole("button", { name: "Slide 5" }))
      expect(screen.getByRole("region", { name: "Notes" })).toHaveTextContent("Agency rates are fixed until 31 January.")
    })

    it("adds a selection to chat as the element id and its offsets, from a bubble above the selected text", async () => {
      const onAddContext = vi.fn(async () => undefined)
      const [lead, , tail] = renderDeckOnSlide3(onAddContext)
      const { selected } = stubGeometry({ left: 100, right: 560, top: 0, bottom: 700 })
      selected.current = { left: 500, right: 620, top: 280, bottom: 300 }

      selectInCanvas([lead, 5], [tail, 4])

      // 26 px of bubble and 8 px of gap above the selection; shifted left to stay inside the pane.
      expect(bubblePosition()).toMatchObject({ left: "432px", top: "246px" })
      selected.current = { left: 200, right: 320, top: 280, bottom: 300 }
      act(() => {
        document.dispatchEvent(new Event("selectionchange"))
      })
      // Centred on the selection: 260 less half the 128 px bubble.
      expect(bubblePosition()).toMatchObject({ left: "196px", top: "246px" })
      expect(onAddContext).not.toHaveBeenCalled()

      fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

      await waitFor(() => expect(onAddContext).toHaveBeenCalledTimes(1))
      expect(onAddContext).toHaveBeenCalledWith({
        context_item_id: expect.any(String),
        source_kind: "artifact_revision",
        source_id: "artifact-q3-workforce-plan.html",
        source_revision_id: "revision-a",
        source_content_hash: "sha256:test",
        segments: [{
          text_node_id: "s3-b1",
          start_utf16: 5,
          end_utf16: 19,
          quote_sha256: createHash("sha256").update("hange: +21 FTE").digest("hex"),
        }],
      })
      await waitFor(() => expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull())
    })

    it("places the bubble below a selection near the pane's top only when it does not fit above", () => {
      // L195: the rule of every other selection (L185), inside the visible pane.
      const [lead, , tail] = renderDeckOnSlide3()
      const { panel, selected } = stubGeometry({ left: 100, right: 560, top: 100, bottom: 600 })
      // A selection that wraps: a wide first line and a short second one.
      selected.current = [
        { left: 300, right: 540, top: 134, bottom: 154 },
        { left: 120, right: 240, top: 154, bottom: 174 },
      ]

      selectInCanvas([lead, 5], [tail, 4])

      // 134 less 8 px of gap and 26 px of bubble is the pane's top: it fits, centred on the first line.
      expect(bubblePosition()).toMatchObject({ left: "356px", top: "100px" })

      selected.current = [
        { left: 300, right: 540, top: 133, bottom: 153 },
        { left: 120, right: 240, top: 153, bottom: 173 },
      ]
      act(() => {
        panel.dispatchEvent(new Event("scroll"))
      })
      // One pixel higher it does not fit: 8 px under the last line, centred on it.
      expect(bubblePosition()).toMatchObject({ left: "116px", top: "181px" })
    })

    it("offers no bubble where the viewport clips the pane narrower than the bubble", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      // A 320 px pane at x 970-1290 in jsdom's 1024 px window: 54 px on screen.
      const { selected } = stubGeometry({ left: 970, right: 1290, top: 0, bottom: 700 })
      selected.current = { left: 980, right: 1010, top: 280, bottom: 300 }

      selectInCanvas([lead, 5], [tail, 4])

      expect(bubblePosition()).toBeUndefined()
    })

    it("offers no bubble in a pane too low to hold it", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      const { selected } = stubGeometry({ left: 100, right: 560, top: 300, bottom: 315 })
      selected.current = { left: 200, right: 320, top: 302, bottom: 312 }

      selectInCanvas([lead, 5], [tail, 4])

      expect(bubblePosition()).toBeUndefined()
    })

    it("measures the bubble before placing it, so a bubble the assumed size would not fit still shows", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      // 110 px on screen: the assumed 128 px would not fit, the measured 100 px does.
      const { selected } = stubGeometry({ left: 100, right: 210, top: 0, bottom: 700 })
      selected.current = { left: 150, right: 190, top: 280, bottom: 300 }
      // stubGeometry already stubs this method for the slide, so keep its stub for every other element.
      const measure = vi.mocked(Element.prototype.getBoundingClientRect).getMockImplementation()!
      vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
        return this.hasAttribute("data-deck-bubble")
          ? ({ left: 0, right: 100, top: 0, bottom: 30, width: 100, height: 30, x: 0, y: 0 } as DOMRect)
          : measure.call(this)
      })

      selectInCanvas([lead, 5], [tail, 4])

      // 210 - 100, on the first selection; 30 px of bubble and 8 px of gap above it.
      expect(bubblePosition()).toMatchObject({ left: "110px", top: "242px" })
      expect(document.querySelector('[data-deck-bubble="measuring"]')).toBeNull()
    })

    it("hides the bubble while the selection is scrolled out of the visible pane", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      const { panel, selected } = stubGeometry({ left: 100, right: 560, top: 100, bottom: 600 })
      selected.current = { left: 200, right: 320, top: 20, bottom: 40 }

      selectInCanvas([lead, 5], [tail, 4])
      expect(bubblePosition()).toBeUndefined()

      selected.current = { left: 200, right: 320, top: 220, bottom: 240 }
      act(() => {
        panel.dispatchEvent(new Event("scroll"))
      })
      expect(bubblePosition()).toMatchObject({ left: "196px", top: "186px" })

      selected.current = { left: 200, right: 320, top: 640, bottom: 660 }
      act(() => {
        panel.dispatchEvent(new Event("scroll"))
      })
      expect(bubblePosition()).toBeUndefined()
    })

    it("follows a scroll inside an overfull slide and hides the bubble once the selection leaves the slide", () => {
      const [lead, , tail] = renderDeckOnSlide3()
      const { selected, slideBox } = stubGeometry({ left: 100, right: 560, top: 0, bottom: 700 })
      slideBox.current = { left: 100, right: 560, top: 100, bottom: 360 }
      selected.current = { left: 200, right: 320, top: 280, bottom: 300 }
      const scrollSlide = () => act(() => {
        // A scroll event stays inside the shadow root.
        canvasRoot().querySelector("section[data-deck-current]")!.dispatchEvent(new Event("scroll"))
      })

      selectInCanvas([lead, 5], [tail, 4])
      expect(bubblePosition()).toMatchObject({ left: "196px", top: "246px" })

      selected.current = { left: 200, right: 320, top: 180, bottom: 200 }
      scrollSlide()
      expect(bubblePosition()).toMatchObject({ left: "196px", top: "146px" })

      // Above the slide's top edge the slide hides the text, though the pane still holds it.
      selected.current = { left: 200, right: 320, top: 60, bottom: 80 }
      scrollSlide()
      expect(bubblePosition()).toBeUndefined()
    })

    it("adds a History selection on a deck revision as that revision's element and offsets", async () => {
      const onAddContext = vi.fn(async () => undefined)
      const current = deckArtifact()
      const first = {
        ...current.latest_revision!,
        revision_id: "revision-1",
        revision_number: 1,
        content_hash: "sha256:first",
        content: SAMPLE_DECK.replace("HR and Finance leadership review", "Leadership review draft"),
      }
      const second = { ...current.latest_revision!, revision_id: "revision-2", revision_number: 2, parent_revision_id: "revision-1" }
      render(
        <FileViewerPane
          artifact={{ ...current, latest_revision_id: "revision-2", latest_revision: second }}
          revisions={[first, second]}
          initialMode="history"
          requestedTitle="q3-workforce-plan.html"
          loading={false}
          error={null}
          onAddContext={onAddContext}
          onClose={vi.fn()}
        />,
      )
      fireEvent.click(screen.getByRole("button", { name: "View revision" }))
      const region = screen.getByRole("region", { name: "Revision 1 changes" })
      expect(within(region).queryByText(/<section/)).toBeNull()
      const root = within(region).getByTestId("deck-canvas").firstElementChild!.shadowRoot!
      const text = root.querySelector('[data-id="s1-sub"]')!.firstChild!
      expect(text.textContent).toBe("Leadership review draft")
      const { selected } = stubGeometry({ left: 100, right: 560, top: 0, bottom: 700 })
      selected.current = { left: 200, right: 320, top: 280, bottom: 300 }

      selectInCanvas([text, 0], [text, 10])
      fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

      await waitFor(() => expect(onAddContext).toHaveBeenCalledTimes(1))
      expect(onAddContext).toHaveBeenCalledWith({
        context_item_id: expect.any(String),
        source_kind: "artifact_revision",
        source_id: "artifact-q3-workforce-plan.html",
        source_revision_id: "revision-1",
        source_content_hash: "sha256:first",
        segments: [{
          text_node_id: "s1-sub",
          start_utf16: 0,
          end_utf16: 10,
          quote_sha256: createHash("sha256").update("Leadership").digest("hex"),
        }],
      })
    })

    it("offers no bubble for a selection across two elements", () => {
      renderDeckOnSlide3()
      stubGeometry({ left: 100, right: 560, top: 0, bottom: 700 })

      selectInCanvas(
        [canvasRoot().querySelector('[data-id="s3-b1"]')!.firstChild!, 2],
        [canvasRoot().querySelector('[data-id="s3-b2"]')!.firstChild!, 4],
      )

      expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull()
    })

    it("opens a History revision's notes from its own Notes control, in the first and the Before/After views", () => {
      const current = deckArtifact()
      const first = { ...current.latest_revision!, revision_id: "revision-1", revision_number: 1 }
      const second = { ...current.latest_revision!, revision_id: "revision-2", revision_number: 2, parent_revision_id: "revision-1" }
      render(
        <FileViewerPane
          artifact={{ ...current, latest_revision_id: "revision-2", latest_revision: second }}
          revisions={[first, second]}
          initialMode="history"
          requestedTitle="q3-workforce-plan.html"
          loading={false}
          error={null}
          onClose={vi.fn()}
        />,
      )

      for (const trigger of ["View revision", "View changes"]) {
        fireEvent.click(screen.getByRole("button", { name: trigger }))
      }
      const firstView = screen.getByRole("region", { name: "Revision 1 changes" })
      const changes = screen.getByRole("region", { name: "Revision 2 changes" })
      for (const view of [firstView, changes]) {
        const previews = Array.from(view.querySelectorAll("[data-deck-preview]")) as HTMLElement[]
        expect(previews.length).toBeGreaterThan(0)
        for (const preview of previews) {
          expect(within(preview).queryByRole("button", { name: "Notes" })).toBeNull()
          fireEvent.click(within(preview).getByRole("button", { name: "Slide 3" }))
          fireEvent.click(within(preview).getByRole("button", { name: "Notes" }))
          expect(within(preview).getByRole("region", { name: "Notes" })).toHaveTextContent(
            "Operations hiring ran two weeks behind plan because the Reno depot opened late.",
          )
        }
      }
    })

    describe("editing", () => {
      type PaneProps = Parameters<typeof FileViewerPane>[0]
      function renderEditable(onSave: NonNullable<PaneProps["onSave"]>, extra: Partial<PaneProps> = {}) {
        const view = render(
          <FileViewerPane
            artifact={deckArtifact()}
            requestedTitle="q3-workforce-plan.html"
            loading={false}
            error={null}
            editable
            onSave={onSave}
            onClose={vi.fn()}
            {...extra}
          />,
        )
        fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
        return view
      }

      function editBullet() {
        const bullet = canvasRoot().querySelector('[data-id="s3-b2"]') as HTMLElement
        fireEvent.click(bullet)
        ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
        fireEvent.input(bullet)
        return bullet
      }

      const edit = {
        kind: "set_text",
        id: "s3-b2",
        html: "Backfills: <strong>6</strong> roles open longer than 90 days",
        expected_text: "Backfills: 6 roles open longer than 60 days",
      }

      it("shows Save and Cancel only while the deck draft is dirty", () => {
        renderEditable(vi.fn())

        expect(screen.getByRole("tab", { name: "Preview" })).toBeInTheDocument()
        expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
        expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
        editBullet()
        expect(screen.getByRole("button", { name: /^Save/ })).toBeInTheDocument()
        discardDraft()
        expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
        expect(canvasRoot().querySelector('[data-id="s3-b2"]')).toHaveTextContent("60 days")
      })

      it("saves deck_transaction_v1 on the base revision and swaps the Preview to the new revision", async () => {
        const saved = deckArtifact(SAMPLE_DECK.replace("longer than 60 days", "longer than 90 days"))
        const onSave = vi.fn().mockResolvedValue({
          artifact: { ...saved, latest_revision_id: "revision-b", latest_revision: { ...saved.latest_revision!, revision_id: "revision-b", revision_number: 2 } },
        })
        renderEditable(onSave)
        editBullet()

        fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

        await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
        expect(onSave).toHaveBeenCalledWith({ base_revision_id: "revision-a", client_save_id: expect.any(String), ops: [edit] })
        await waitFor(() => expect(screen.getByText("Saved · revision 2")).toBeInTheDocument())
        expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
        expect(canvasRoot().querySelector('[data-id="s3-b2"]')).toHaveTextContent("90 days")
        expect(canvasRoot().querySelector('[data-id="s3-b2"]')).not.toHaveAttribute("contenteditable")
      })

      it("shows the conflict view with Load latest on a stale base, and Load latest swaps to it", async () => {
        const latest = deckArtifact(SAMPLE_DECK.replace("Backfills:", "Open backfills:"))
        const current = { ...latest.latest_revision!, revision_id: "revision-c", revision_number: 3 }
        const onSave = vi.fn().mockRejectedValue(
          new CandidateApiError("The file changed.", 409, "stale_base_revision", current),
        )
        const onReadLatestArtifact = vi.fn().mockResolvedValue({ ...latest, latest_revision_id: "revision-c", latest_revision: current })
        renderEditable(onSave, { onReadLatestArtifact })
        editBullet()

        fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

        const conflict = await screen.findByRole("alert")
        expect(within(conflict).getByText("Latest saved version")).toBeInTheDocument()
        expect(within(conflict).getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]'))
          .toHaveTextContent("Open backfills: 6 roles open longer than 60 days")
        // The draft stays below the conflict view.
        const draftCanvas = screen.getAllByTestId("deck-canvas").at(-1)!.firstElementChild!.shadowRoot!
        expect(draftCanvas.querySelector('[data-id="s3-b2"]')).toHaveTextContent("90 days")
        fireEvent.click(within(conflict).getByRole("button", { name: "Load latest" }))
        await waitFor(() => expect(screen.queryByText("Latest saved version")).toBeNull())
        expect(canvasRoot().querySelector('[data-id="s3-b2"]')).toHaveTextContent("Open backfills: 6 roles open longer than 60 days")
        expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()
      })

      it("keeps the draft on its base and offers Load latest when an assistant revision arrives", () => {
        const view = renderEditable(vi.fn())
        editBullet()
        const newer = deckArtifact(SAMPLE_DECK.replace("Agenda", "Today"))
        view.rerender(
          <FileViewerPane
            artifact={{ ...newer, latest_revision_id: "revision-d", latest_revision: { ...newer.latest_revision!, revision_id: "revision-d", revision_number: 4 } }}
            requestedTitle="q3-workforce-plan.html"
            loading={false}
            error={null}
            editable
            onSave={vi.fn()}
            onReadLatestArtifact={vi.fn()}
            onClose={vi.fn()}
          />,
        )

        expect(screen.getByText("The assistant updated this file")).toBeInTheDocument()
        expect(canvasRoot().querySelector('[data-id="s3-b2"]')).toHaveTextContent("90 days")
        expect(canvasRoot().querySelector('[data-id="s2-title"]')).toHaveTextContent("Agenda")
      })
    })
  })
})
