/**
 * The Output editor's selection toolbar from the keyboard (DESIGN.md §
 * Files, editing, and selection): Alt+F10 focuses it from any cell or selection, it acts on
 * that cell's row or that selection, and Escape returns to the page. jsdom
 * keeps no selection inside a shadow root and has no layout, so the
 * browser's composed range and the boxes are stood in for.
 */

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"

const TABLE = '<table><thead><tr data-id="t-1"><th data-id="h1">Step</th><th data-id="h2">Owner</th></tr></thead><tbody><tr data-id="t-2"><td data-id="c1">Kickoff</td><td data-id="c2">Dana</td></tr><tr data-id="t-3"><td data-id="c3">Review</td><td data-id="c4">Lee</td></tr><tr data-id="t-4"><td data-id="c5">Launch</td><td data-id="c6">Sam</td></tr></tbody></table>'

const ELEMENT_BOX = Element.prototype.getBoundingClientRect
const PANE = { left: 0, right: 1000, top: 0, bottom: 700, width: 1000, height: 700, x: 0, y: 0 } as DOMRect
const CELL = { left: 100, right: 300, top: 280, bottom: 300, width: 200, height: 20, x: 100, y: 280 } as DOMRect

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  Reflect.deleteProperty(Range.prototype, "getClientRects")
})

function pane({ name = "document.html", editable = true, onAddContext }: { name?: string; editable?: boolean; onAddContext?: () => Promise<void> } = {}) {
  const artifact = outputTemplateArtifact(name)
  // The document gets the table; the deck's empty bullet gets text.
  const content = String(artifact.latest_revision!.content)
    .replace("</main>", name === "document.html" ? `${TABLE}</main>` : "</main>")
    .replace('<li data-id="s2-b1"></li>', '<li data-id="s2-b1">Hiring plan</li>')
  const onClose = vi.fn()
  render(<FileViewerPane artifact={{ ...artifact, latest_revision: { ...artifact.latest_revision!, content } }} requestedTitle={name} loading={false} error={null} editable={editable} onSave={vi.fn()} onAddContext={onAddContext} onReadLatestArtifact={vi.fn()} onClose={onClose} />)
  return { page: screen.getByTestId("output-page").shadowRoot!, onClose }
}

function cell(page: ShadowRoot, id: string): HTMLElement {
  return page.querySelector(`[data-id="${id}"]`) as HTMLElement
}

// Puts the caret, or a selection from start to end, in a cell's text. The
// toolbar's copy that measures it has no box, so it takes its assumed size.
function selectIn(target: HTMLElement, start: number, end = start, click = true) {
  if (click) fireEvent.click(target)
  const text = target.firstChild!
  const range = new StaticRange({ startContainer: text, startOffset: start, endContainer: text, endOffset: end })
  const selection = {
    rangeCount: 1,
    getComposedRanges: () => [range],
    getRangeAt: () => null,
    setBaseAndExtent: vi.fn(),
    selectAllChildren: vi.fn(),
    collapseToEnd: vi.fn(),
  }
  vi.spyOn(document, "getSelection").mockReturnValue(selection as unknown as Selection)
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function box(this: Element) {
    if (this.closest("[data-output-toolbar]")) return ELEMENT_BOX.call(this)
    return this.matches("td,th,li") ? CELL : PANE
  })
  Range.prototype.getClientRects = () => [CELL] as unknown as DOMRectList
  act(() => {
    document.dispatchEvent(new Event("selectionchange"))
  })
  return { text, selection }
}

const toolbar = () => screen.getByRole("toolbar", { name: "Selection" })

describe("the Output toolbar from the keyboard", () => {
  it("takes focus on Alt+F10 from a middle row's cell and adds a row after that row", () => {
    const { page } = pane()
    selectIn(cell(page, "c3"), 2)

    expect(fireEvent.keyDown(cell(page, "c3"), { key: "F10", altKey: true })).toBe(false)
    expect(document.activeElement).toBe(within(toolbar()).getByRole("button", { name: "Add row" }))

    fireEvent.click(within(toolbar()).getByRole("button", { name: "Add row" }))
    const rows = Array.from(page.querySelectorAll("tbody tr"), (row) => row.getAttribute("data-id"))
    expect(rows).toHaveLength(4)
    expect(rows.slice(0, 2)).toEqual(["t-2", "t-3"])
    expect(rows[3]).toBe("t-4")
  })

  it("takes focus on Alt+F10 from a selection and acts on that selection", () => {
    const { page } = pane()
    selectIn(cell(page, "c4"), 0, 3)

    expect(fireEvent.keyDown(cell(page, "c4"), { key: "F10", altKey: true })).toBe(false)
    expect(document.activeElement).toBe(within(toolbar()).getByRole("button", { name: "Bold" }))
    fireEvent.click(within(toolbar()).getByRole("button", { name: "Bold" }))
    expect(cell(page, "c4").innerHTML).toBe("<strong>Lee</strong>")
  })

  it("returns focus to the cell on Escape, with the selection kept, and keeps the file open", () => {
    const { page, onClose } = pane()
    const { text, selection } = selectIn(cell(page, "c4"), 1, 3)
    fireEvent.keyDown(cell(page, "c4"), { key: "F10", altKey: true })

    expect(fireEvent.keyDown(document.activeElement!, { key: "Escape" })).toBe(false)
    expect(page.activeElement).toBe(cell(page, "c4"))
    expect(selection.setBaseAndExtent).toHaveBeenCalledExactlyOnceWith(text, 1, text, 3)
    expect(onClose).not.toHaveBeenCalled()
  })

  it("acts with the caret alone after a drag that ends off the text, though Tab set the outline before (L743)", () => {
    const { page } = pane()
    // jsdom has no Range boxes; Tab reveals the caret by its box.
    Range.prototype.getClientRects = () => [] as unknown as DOMRectList
    fireEvent.click(cell(page, "c1"))
    fireEvent.keyDown(cell(page, "c1"), { key: "Tab" })
    expect(page.host).toHaveAttribute("data-output-keyboard")
    // The drag selects text in a cell not in edit and is let go off the text.
    selectIn(cell(page, "c5"), 0, 3, false)
    fireEvent.click(page.querySelector("main")!)
    fireEvent.click(within(toolbar()).getByRole("button", { name: "Bold" }))
    expect(cell(page, "c5").innerHTML).toBe("<strong>Lau</strong>nch")
    expect(page.host).not.toHaveAttribute("data-output-keyboard")
  })

  it("returns focus to the cell on Escape with the caret kept", () => {
    const { page } = pane()
    const { text, selection } = selectIn(cell(page, "c3"), 2)
    expect(page.host).not.toHaveAttribute("data-output-keyboard")
    fireEvent.keyDown(cell(page, "c3"), { key: "F10", altKey: true })
    fireEvent.keyDown(document.activeElement!, { key: "Escape" })
    expect(page.activeElement).toBe(cell(page, "c3"))
    // Back from the toolbar by key, the cell shows the focus outline (L743).
    expect(page.host).toHaveAttribute("data-output-keyboard")
    expect(selection.setBaseAndExtent).toHaveBeenCalledExactlyOnceWith(text, 2, text, 2)
  })

  it("leaves Alt+F10 to the browser on a page that cannot be edited, where Escape closes the file", () => {
    const { page } = pane({ editable: false, onAddContext: vi.fn(async () => undefined) })
    selectIn(cell(page, "c4"), 0, 3)
    expect(within(toolbar()).getByRole("button", { name: "Add to chat" })).toBeInTheDocument()

    expect(fireEvent.keyDown(cell(page, "c4"), { key: "F10", altKey: true })).toBe(true)
    expect(toolbar()).not.toContainElement(document.activeElement as HTMLElement)
  })

  it("takes focus on Alt+F10 from an editable slide's bullet and returns to it on Escape", () => {
    const { page, onClose } = pane({ name: "deck.html" })
    fireEvent.click(screen.getByRole("button", { name: "Slide 2" }))
    const { text, selection } = selectIn(cell(page, "s2-b1"), 1, 4)

    expect(fireEvent.keyDown(cell(page, "s2-b1"), { key: "F10", altKey: true })).toBe(false)
    expect(document.activeElement).toBe(within(toolbar()).getByRole("button", { name: "Bold" }))
    fireEvent.keyDown(document.activeElement!, { key: "Escape" })
    expect(page.activeElement).toBe(cell(page, "s2-b1"))
    expect(selection.setBaseAndExtent).toHaveBeenCalledExactlyOnceWith(text, 1, text, 4)
    expect(onClose).not.toHaveBeenCalled()
  })

  it("leaves Alt+F10 to the browser when no toolbar shows", () => {
    const { page } = pane()
    fireEvent.click(cell(page, "h1"))
    expect(fireEvent.keyDown(cell(page, "h1"), { key: "F10", altKey: true })).toBe(true)
  })
})
