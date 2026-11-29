import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

// DESIGN.md: a click in the empty page area under an email output's body puts
// the caret at the end of the body's last element.
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function htmlArtifact(profile: "email" | "document", main: string): CandidateWorkspaceArtifact {
  const content = `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="${profile}"><head><meta charset="utf-8"><title>Out</title><style>p{margin:0}</style></head><body>${main}</body></html>`
  return served({
    artifact_id: "artifact-out",
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "html",
    title: "out.html",
    status: "active",
    latest_revision_id: "revision-1",
    latest_revision: {
      revision_id: "revision-1",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: "artifact-out",
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "1".repeat(64),
      metadata: { path: "outputs/out.html", content_mode: "output_html_v1" },
      created_by_actor: "assistant",
      created_from_changeset_id: null,
      created_at: "2026-11-02T10:31:00Z",
    },
    created_by_actor: "assistant",
    created_at: "2026-11-02T10:31:00Z",
    updated_at: "2026-11-02T10:31:00Z",
  })
}

function htmlEmail(body: string): CandidateWorkspaceArtifact {
  return htmlArtifact("email", `<main data-doc><header data-email><p data-field="from" data-id="from">Alex Rivera</p><p data-field="to" data-id="to">Renee Calloway</p><p data-field="cc" data-id="cc"></p><p data-field="bcc" data-id="bcc"></p><p data-field="subject" data-id="subject">Approval note</p></header><section data-body><p data-id="p1">Hi Renee,</p><p data-id="p2">${body}</p></section></main>`)
}

function pane(artifact: CandidateWorkspaceArtifact, editable = true) {
  render(<FileViewerPane artifact={artifact} requestedTitle={artifact.title} loading={false} error={null} editable={editable} onSave={vi.fn()} onReadLatestArtifact={vi.fn()} onClose={vi.fn()} />)
  return screen.getByTestId("output-page").shadowRoot!
}

function element(page: ShadowRoot, selector: string): HTMLElement {
  return page.querySelector(selector) as HTMLElement
}

// The last body element ends at y = 200 on screen.
function bodyEndsAt200(page: ShadowRoot) {
  vi.spyOn(element(page, '[data-id="p2"]'), "getBoundingClientRect").mockReturnValue({ bottom: 200 } as DOMRect)
}

describe("an html email output's Work view", () => {
  it.each([["an empty body", ""], ["a body with text", "Approved for Friday."]])("starts editing the end of %s on a click in the empty page area under it", (_, body) => {
    const page = pane(htmlEmail(body))
    bodyEndsAt200(page)
    // jsdom keeps no selection inside a shadow root; the calls show where the caret goes.
    const selectAll = vi.spyOn(Selection.prototype, "selectAllChildren")
    const toEnd = vi.spyOn(Selection.prototype, "collapseToEnd")
    fireEvent.click(element(page, "[data-output-root]"), { clientY: 400 })

    const last = element(page, '[data-id="p2"]')
    expect(last).toHaveAttribute("contenteditable", "true")
    expect(page.activeElement).toBe(last)
    expect(selectAll).toHaveBeenLastCalledWith(last)
    expect(toEnd).toHaveBeenCalledAfter(selectAll)
  })

  it("starts no edit on a click level with the body or on header space outside a field, and still edits a clicked field", () => {
    const page = pane(htmlEmail("Approved for Friday."))
    bodyEndsAt200(page)
    fireEvent.click(element(page, "[data-output-root]"), { clientY: 150 })
    fireEvent.click(element(page, "header[data-email]"), { clientY: 20 })
    expect(page.querySelector("[contenteditable]")).toBeNull()

    fireEvent.click(element(page, '[data-id="to"]'), { clientY: 40 })
    expect(element(page, '[data-id="to"]')).toHaveAttribute("contenteditable", "true")
  })

  it("keeps the selection of a drag that ends in the empty page area under the body", () => {
    const page = pane(htmlEmail("Approved for Friday."))
    bodyEndsAt200(page)
    const last = element(page, '[data-id="p2"]')
    const dragged = document.createRange()
    dragged.setStart(last.firstChild!, 0)
    dragged.setEnd(last.firstChild!, 8)
    // The click after the drag lands on the page, with "Approved" selected.
    vi.spyOn(Selection.prototype, "rangeCount", "get").mockReturnValue(1)
    vi.spyOn(Selection.prototype, "getRangeAt").mockReturnValue(dragged)
    const selectAll = vi.spyOn(Selection.prototype, "selectAllChildren")
    fireEvent.click(element(page, "[data-output-root]"), { clientY: 400 })

    expect(page.querySelector("[contenteditable]")).toBeNull()
    expect(selectAll).not.toHaveBeenCalled()
    expect(dragged.toString()).toBe("Approved")
  })

  it("stays read only when the view is not editable", () => {
    const page = pane(htmlEmail("Approved for Friday."), false)
    bodyEndsAt200(page)
    fireEvent.click(element(page, "[data-output-root]"), { clientY: 400 })
    expect(page.querySelector("[contenteditable]")).toBeNull()
  })

  it("leaves a document output as it is: a click under the last element starts no edit", () => {
    const page = pane(htmlArtifact("document", '<main data-doc><p data-id="p1">Intro</p><p data-id="p2">Close</p></main>'))
    bodyEndsAt200(page)
    fireEvent.click(element(page, "[data-output-root]"), { clientY: 400 })
    expect(page.querySelector("[contenteditable]")).toBeNull()
  })
})
