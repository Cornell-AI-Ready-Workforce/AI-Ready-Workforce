/**
 * The email profile (L589) on an older-format email, document_v1 with presentation
 * "email" (L594): MAIL_CSS and decorateMail's drawn nodes around the stored
 * fields, in the read-only view.
 */

import { createHash } from "node:crypto"

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ContextSelectionSurface } from "@/components/candidate/cowork/context-selection"
import { MAIL_CSS } from "@/components/candidate/cowork/profiles/email"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import type { CandidateWorkspaceDocumentBlock, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

afterEach(() => {
  cleanup()
  window.getSelection()?.removeAllRanges()
})

const header = (block_id: string, field: string, text: string, marks: CandidateWorkspaceDocumentBlock["marks"] = []) =>
  ({ block_id, block_type: "email_header", text, attributes: { field }, marks }) as CandidateWorkspaceDocumentBlock

// The Recovery Day request email's shape: a letterhead heading before the
// header fields, a To named "[You]", a Cc, a stored date and no Bcc.
const REQUEST: CandidateWorkspaceDocumentV1 = {
  schema_version: "document_v1",
  presentation_type: "email",
  presentation: {},
  blocks: [
    { block_id: "letterhead", block_type: "heading", text: "MERIDIAN HOME SUPPLY CO.", attributes: { level: 1 }, marks: [] },
    header("from", "from", "Dana Whitfield <dana.whitfield@example.test>"),
    header("to", "to", "[You] <you@example.test>"),
    header("cc", "cc", "Elise Marchand", [{ type: "bold", start_utf16: 0, end_utf16: 5 }]),
    header("bcc", "bcc", ""),
    header("date", "date", "Thursday, September 10, 2026, 07:52 PT"),
    header("subject", "subject", "SwiftSeal West: need a working day next week"),
    { block_id: "body", block_type: "paragraph", text: "Hi,", attributes: {}, marks: [] },
  ],
}

const STORED = REQUEST.blocks.filter((block) => block.block_type === "email_header" && block.text)
const order = (root: Element) =>
  Array.from(root.children, (node) => node.getAttribute("data-field") ?? node.getAttribute("data-aiw-render"))
const drawnText = (root: Element) =>
  Array.from(root.querySelectorAll("[data-aiw-render]"), (node) => [node.getAttribute("data-aiw-render"), node.getAttribute("data-aiw-text"), node.textContent])
const hash = (value: string) => createHash("sha256").update(value).digest("hex")

describe("older-format email mail look", () => {
  it("draws a read-only email with the subject title, avatar, sender line, to me, Cc and date, and no label list", () => {
    const { container } = render(<WorkspaceDocumentView document={REQUEST} />)
    const head = container.querySelector("header[data-email]")!

    expect(document.head.querySelector('style[data-href="aiw-profile-email"]')?.textContent).toBe(MAIL_CSS)
    expect(order(head)).toEqual(["avatar", "from", "label-to", "me", "to", "label-cc", "cc", "date", "subject"])
    // Drawn nodes hold no DOM text; their words are MAIL_CSS generated content.
    expect(drawnText(head)).toEqual([
      ["avatar", "DW", ""],
      ["label-to", null, ""],
      ["me", null, ""],
      ["label-cc", null, ""],
    ])
    expect(head.querySelector('[data-aiw-render="avatar"]')).toHaveAttribute("aria-hidden", "true")
    for (const block of STORED) {
      const field = head.querySelector(`p[data-field="${block.block_id}"]`)!
      expect(field).toHaveAttribute("data-document-block-id", block.block_id)
      expect(field.textContent).toBe(block.text)
    }
    expect(head.querySelector('p[data-field="cc"] strong')).toHaveTextContent("Elise")
    expect(head.querySelector('[data-field="bcc"]')).toBeNull()
    expect(container.querySelector("dl, dt, dd")).toBeNull()
    expect(screen.queryByText(/^(From|To|Cc|Date|Subject):?$/i)).toBeNull()
    expect(screen.queryByText(/Reply|Forward/)).toBeNull()
    expect(screen.getByText("MERIDIAN HOME SUPPLY CO.").closest("header")).toBeNull()
    // L595: the stored date takes the date line under the recipients; values break between words.
    const style = (name: string) => getComputedStyle(head.querySelector(`p[data-field="${name}"]`)!)
    expect(getComputedStyle(head).gridTemplateAreas).toMatch(/"avatar label-cc cc" "avatar label-bcc bcc" "avatar date date"$/)
    expect([style("date").gridArea, style("date").textAlign]).toEqual(["date", "start"])
    for (const name of ["from", "to", "cc"]) expect([style(name).overflowWrap, style(name).wordBreak]).toEqual(["break-word", "normal"])
  })

  it("quotes only stored header values, with their block ids", async () => {
    const add = vi.fn(async () => undefined)
    const { container } = render(
      <ContextSelectionSurface
        source={{ sourceKind: "artifact_revision", sourceId: "artifact-1", sourceRevisionId: "revision-1", sourceContentHash: "hash-1", selectionMode: "document" }}
        onAdd={add}
      >
        <WorkspaceDocumentView document={REQUEST} />
      </ContextSelectionSurface>,
    )
    const head = container.querySelector("header[data-email]")!
    const range = document.createRange()
    range.selectNodeContents(head)
    window.getSelection()!.addRange(range)
    fireEvent.pointerUp(head)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(add).toHaveBeenCalledOnce())
    expect(add).toHaveBeenCalledWith(expect.objectContaining({
      segments: STORED.map((block) => ({
        text_node_id: block.block_id,
        start_utf16: 0,
        end_utf16: block.text.length,
        quote_sha256: hash(block.text),
      })),
    }))
  })
})
