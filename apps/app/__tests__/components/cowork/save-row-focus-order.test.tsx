/**
 * The Save row's focus order (DESIGN.md § Files, editing, and selection): after the editing
 * surface, Tab reaches Save first and Cancel second, so Enter after a stray
 * Tab saves and never discards. On screen Cancel stays left of Save. jsdom has
 * no layout: the row's reversed flex direction stands in for the screen order.
 */

import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact, served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

function pane(artifact: CandidateWorkspaceArtifact, { onSave = vi.fn(), tourDemo = false } = {}) {
  render(<FileViewerPane artifact={artifact} requestedTitle={artifact.title} loading={false} error={null} editable tourDemo={tourDemo} onSave={onSave} onReadLatestArtifact={vi.fn()} onClose={vi.fn()} />)
  return onSave
}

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

// The Tab stops in document order. The output page's host stands in for the
// element being edited inside its shadow root.
function tabStops(surface: Element): Element[] {
  const scope = surface.closest('[role="tabpanel"]')!
  // A disabled button is no stop, though Base UI gives it tabindex="0".
  const stops = Array.from(scope.querySelectorAll('button,textarea,input,[tabindex]:not([tabindex="-1"]),[data-testid="output-page"]'))
    .filter((stop) => !stop.matches(":disabled"))
  return stops.slice(stops.indexOf(surface))
}

const name = (element: Element) => element.getAttribute("aria-label") ?? element.getAttribute("data-testid") ?? element.textContent

function expectSaveFirst(surface: Element) {
  const save = screen.getByRole("button", { name: /^Save/ })
  const cancel = screen.getByRole("button", { name: "Cancel" })
  // By name: toEqual compares DOM nodes by their content, not identity.
  expect(tabStops(surface).slice(0, 3).map(name)).toEqual([name(surface), name(save), name(cancel)])
  // On screen Cancel stays left of Save.
  expect(save.parentElement).toBe(cancel.parentElement)
  expect(save.parentElement).toHaveClass("flex-row-reverse")
}

// A typed change in a document or email Output's first paragraph; answers the page host.
function typed(): HTMLElement {
  const host = screen.getByTestId("output-page")
  const paragraph = host.shadowRoot!.querySelector('[data-id="p1"]') as HTMLElement
  fireEvent.click(paragraph)
  paragraph.append("Approved")
  fireEvent.input(paragraph)
  return host
}

// A Save that cannot save stays in the Tab order, looks disabled, and ignores a click, Enter and Space.
function expectInert(save: HTMLElement) {
  expect(save).toHaveAttribute("aria-disabled", "true")
  expect(save).not.toHaveAttribute("disabled")
  expect(save).toHaveClass("aria-disabled:opacity-50")
  fireEvent.click(save)
  fireEvent.keyDown(save, { key: "Enter" })
  fireEvent.keyDown(save, { key: " " })
  fireEvent.keyUp(save, { key: " " })
}

describe("the Save row's focus order", () => {
  it.each(["document.html", "email.html"] as const)("puts Save before Cancel after the page of %s", (name) => {
    pane(outputTemplateArtifact(name))
    expectSaveFirst(typed())
  })

  it("keeps a Save that cannot save as the first stop, and a press on it does nothing, in the tour", () => {
    const onSave = pane(outputTemplateArtifact("document.html"), { tourDemo: true })
    const host = typed()
    expectSaveFirst(host)
    const save = screen.getByRole("button", { name: /^Save/ })
    expectInert(save)
    expect(onSave).not.toHaveBeenCalled()
    expect(host.shadowRoot!.querySelector('[data-id="p1"]')).toHaveTextContent("Approved")
  })

  it("keeps Save as the first stop while a save runs; Cancel waits for it", () => {
    const onSave = pane(outputTemplateArtifact("document.html"), { onSave: vi.fn(() => new Promise<never>(() => {})) })
    const host = typed()
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    expect(onSave).toHaveBeenCalledOnce()
    const save = screen.getByRole("button", { name: /^Save/ })
    expect(tabStops(host).slice(0, 2).map(name)).toEqual([name(host), name(save)])
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled()
    expectInert(save)
    expect(onSave).toHaveBeenCalledOnce()
  })

  it("puts Save before Cancel after a text Output's editor", () => {
    pane(memo())
    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "Your draft" } })
    expectSaveFirst(editor)
  })

  it("keeps a text Output's Save that cannot save as the first stop", () => {
    const onSave = pane(memo(), { tourDemo: true })
    const editor = screen.getByRole("textbox", { name: "Work for memo.txt" })
    fireEvent.change(editor, { target: { value: "Your draft" } })
    expectSaveFirst(editor)
    expectInert(screen.getByRole("button", { name: /^Save/ }))
    expect(onSave).not.toHaveBeenCalled()
    expect(editor).toHaveValue("Your draft")
  })
})
