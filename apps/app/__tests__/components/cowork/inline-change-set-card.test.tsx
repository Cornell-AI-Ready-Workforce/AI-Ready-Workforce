import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { InlineChangeSetCard, type ChangedArtifactLabel } from "@/components/candidate/cowork/inline-change-set-card"
import type {
  CandidateWorkspaceChangedArtifact,
  CandidateWorkspaceConversationChangeSetItem,
} from "@/lib/aiw/types"

afterEach(() => {
  cleanup()
})

function changeSetItem(
  changedArtifacts: CandidateWorkspaceChangedArtifact[],
  displayState: CandidateWorkspaceConversationChangeSetItem["display_state"] = "applied",
): CandidateWorkspaceConversationChangeSetItem {
  return {
    kind: "change_set",
    stream_position: 1,
    occurred_at: "2026-08-25T12:00:00Z",
    request_message_id: "message-1",
    display_state: displayState,
    chat_opened_at: null,
    changeset: {
      changeset_id: "changeset-1",
      tenant_id: "tenant-1",
      session_id: "session-1",
      status: displayState,
      summary: "Update the artifact",
      rationale: "Use the confirmed content.",
      operations: [
        {
          operation_type: "create_artifact",
          target_artifact_id: null,
          target_artifact_type: "text",
          base_revision_id: null,
          operation_payload: {},
          before_preview: "",
          after_preview: "After",
          summary: "Create the artifact",
        },
      ],
      created_by_actor: "ai_assistant",
      supersedes_changeset_id: null,
      apply_error_code: null,
      created_at: "2026-08-25T12:00:00Z",
      decided_at: null,
      applied_at: "2026-08-25T12:00:00Z",
    },
    changed_artifacts: changedArtifacts,
  }
}

const updatedOutput: CandidateWorkspaceChangedArtifact = {
  artifact_id: "artifact-output",
  path: "outputs/kickoff.md",
  created: false,
}

function renderCard(
  item: CandidateWorkspaceConversationChangeSetItem,
  artifactById?: ReadonlyMap<string, ChangedArtifactLabel>,
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void,
) {
  return render(
    <InlineChangeSetCard
      item={item}
      assistantName="AI Assistant"
      artifactById={artifactById}
      onArtifactOpen={onArtifactOpen}
    />,
  )
}

describe("InlineChangeSetCard", () => {
  it("shows one attachment receipt per changed file, with no title, count or approval control", () => {
    renderCard(changeSetItem([
      updatedOutput,
      { artifact_id: "artifact-notes", path: "outputs/notes.md", created: false },
    ]))

    expect(screen.getByText("kickoff.md")).toBeInTheDocument()
    expect(screen.getByText("notes.md")).toBeInTheDocument()
    expect(screen.getAllByText("Document · Updated")).toHaveLength(2)
    expect(screen.queryByText("Update the artifact")).toBeNull()
    expect(screen.queryByText(/files?$/)).toBeNull()
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull()
  })

  it("gives every receipt one width, with a long name on one line and in full in its names", () => {
    // L186: receipts are 280 px wide whatever their name, so two never differ.
    const name = "Follow-up email to Dana about the West region working session"
    const item = changeSetItem([{ artifact_id: "artifact-email", path: `outputs/${name}`, created: false }, updatedOutput])
    const labels = new Map([["artifact-email", { name: `outputs/${name}`, ext: "emai" }]])
    const { rerender } = renderCard(item, labels, vi.fn())

    for (const receipt of screen.getAllByRole("button", { name: /^Open / })) {
      expect(receipt).toHaveClass("w-[280px]", "max-w-full")
    }
    expect(screen.getByRole("button", { name: `Open ${name}` })).toBeInTheDocument()
    expect(screen.getByText(name)).toHaveClass("truncate")
    expect(screen.getByText(name)).toHaveAttribute("title", name)

    // A receipt with nothing to open keeps the same width.
    rerender(<InlineChangeSetCard item={item} assistantName="AI Assistant" artifactById={labels} />)
    expect(screen.getByText(name).closest("[data-slot]")).toHaveClass("w-[280px]", "max-w-full")
  })

  it("names the file type from the file list", () => {
    renderCard(
      changeSetItem([{ artifact_id: "artifact-email", path: "outputs/Email to Dana", created: false }]),
      new Map([["artifact-email", { name: "outputs/Email to Dana", ext: "emai" }]]),
      vi.fn(),
    )

    expect(screen.getByRole("button", { name: "Open Email to Dana" })).toHaveTextContent("Email · Updated")
  })

  it("names a deck Deck, not Document, with the deck icon", () => {
    renderCard(
      changeSetItem([{ artifact_id: "artifact-deck", path: "outputs/q3-plan.html", created: false }]),
      new Map([["artifact-deck", { name: "outputs/q3-plan.html", ext: "html", deck: true }]]),
      vi.fn(),
    )

    const receipt = screen.getByRole("button", { name: "Open q3-plan.html" })
    expect(receipt).toHaveTextContent("Deck · Updated")
    expect(screen.getByLabelText("Deck")).toBeInTheDocument()
  })

  it("opens a created file by its path before the file list holds it, and says it was created", () => {
    const onArtifactOpen = vi.fn()
    renderCard(
      changeSetItem([{ artifact_id: "artifact-new", path: "outputs/Date comparison.md", created: true }]),
      new Map(),
      onArtifactOpen,
    )

    const button = screen.getByRole("button", { name: "Open Date comparison.md" })
    expect(button).toHaveTextContent("Document · Created")
    fireEvent.click(button)

    expect(onArtifactOpen).toHaveBeenCalledWith("artifact-new", "outputs/Date comparison.md", button)
    expect(screen.queryByText(/\btext\b/)).toBeNull()
  })

  it.each([
    ["awaiting_approval", []],
    ["applying", []],
  ] as const)("shows an old %s card as one passive line with no spinner", (displayState, changed) => {
    renderCard(changeSetItem([...changed], displayState))

    expect(screen.getByText("Not applied · no files changed")).toBeInTheDocument()
    expect(screen.queryByRole("status")).toBeNull()
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("shows the written files of an old card left applying", () => {
    renderCard(changeSetItem([updatedOutput], "applying"))

    expect(screen.getByText("Document · Updated")).toBeInTheDocument()
    expect(screen.queryByRole("status")).toBeNull()
  })

  it("shows the note as written, folder paths included, above the receipts", () => {
    // L226: the note can quote the participant's own text, so the browser keeps
    // its folder paths. The receipt still shows the file name only.
    const item = changeSetItem([updatedOutput])
    item.note = "Rooms come from sources/data/space_availability.xlsx; the draft is in outputs/kickoff.md."
    renderCard(item, undefined, vi.fn())

    const noteNode = screen.getByText("Rooms come from sources/data/space_availability.xlsx; the draft is in outputs/kickoff.md.")
    expect(noteNode.compareDocumentPosition(screen.getByRole("button", { name: "Open kickoff.md" }))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    )
  })

  it("renders no note node when the item has no note", () => {
    const item = changeSetItem([updatedOutput])
    expect(item.note).toBeUndefined()
    renderCard(item)

    // The header's time, then the receipt at once.
    expect(screen.getByRole("article", { name: "Changes" })).toHaveTextContent(/^AI Assistant.*[AP]Mkickoff\.mdDocument · Updated$/)
  })
})
