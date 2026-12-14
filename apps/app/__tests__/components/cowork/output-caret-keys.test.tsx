/**
 * The Output editor's caret after a paste and its Tab key in a table
 * (DESIGN.md § Files, editing, and selection). jsdom has no layout: the host's box, the
 * caret's line box and the measurer's sizes are stand-ins for the ones a
 * browser gives, and the visible-browser look checks the real scroll.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"

const TABLE = '<table><thead><tr data-id="t-1"><th data-id="h1">Step</th><th data-id="h2">Link</th></tr></thead><tbody><tr data-id="t-2"><td data-id="c1">Kickoff</td><td data-id="c2">Teams</td></tr><tr data-id="t-3"><td data-id="c3">Review</td><td data-id="c4">Room 4</td></tr></tbody></table>'
const LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_ZmQ2NjUwYjk%40thread.v2/0"

type Observer = { measure: () => void; targets: Element[] }
let observers: Observer[]

beforeEach(() => {
  observers = []
  // jsdom stand-in: jsdom has no ResizeObserver; the test runs the callback
  // where a browser would after a size change.
  vi.stubGlobal("ResizeObserver", class {
    observer: Observer
    constructor(measure: () => void) {
      this.observer = { measure, targets: [] }
      observers.push(this.observer)
    }
    observe(target: Element) { this.observer.targets.push(target) }
    unobserve() {}
    disconnect() {}
  })
  // jsdom has no Range boxes; a case with layout gives its own.
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  Reflect.deleteProperty(Range.prototype, "getClientRects")
})

function pane(name: "document.html" | "email.html", main = "") {
  const artifact = outputTemplateArtifact(name)
  const content = String(artifact.latest_revision!.content).replace("</main>", `${main}</main>`)
  const revision = { ...artifact.latest_revision!, content }
  render(<FileViewerPane artifact={{ ...artifact, latest_revision: revision }} requestedTitle={name} loading={false} error={null} editable onSave={vi.fn()} onReadLatestArtifact={vi.fn()} onClose={vi.fn()} />)
  const host = screen.getByTestId("output-page")
  return { host, page: host.shadowRoot! }
}

function cell(page: ShadowRoot, id: string): HTMLElement {
  return page.querySelector(`[data-id="${id}"]`) as HTMLElement
}

// The host's box: its padding box starts 1 px inside, at (1, 1), and is
// width × 300 px. The caret's line box is 18 px high with its left and top given.
function layout(host: HTMLElement, width: () => number, caret: { left: number; top: number }) {
  vi.spyOn(host, "getBoundingClientRect").mockReturnValue({ left: 0, top: 0 } as DOMRect)
  for (const [name, value] of [["clientLeft", () => 1], ["clientTop", () => 1], ["clientWidth", width], ["clientHeight", () => 300]] as const) {
    Object.defineProperty(host, name, { configurable: true, get: value })
  }
  Range.prototype.getClientRects = () =>
    [{ left: caret.left, right: caret.left, top: caret.top, bottom: caret.top + 18, width: 0, height: 18 }] as unknown as DOMRectList
  const scrollBy = vi.fn()
  host.scrollBy = scrollBy as unknown as HTMLElement["scrollBy"]
  return scrollBy
}

function paste(target: HTMLElement, text: string) {
  fireEvent.click(target)
  fireEvent.paste(target, { clipboardData: { getData: (type: string) => (type === "text/plain" ? text : "") } })
}

describe("a paste in the Output editor", () => {
  it("scrolls the page so a caret past the pane's right edge is in view", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 500, top: 120 })
    paste(cell(page, "c2"), LINK)

    expect(cell(page, "c2")).toHaveTextContent(`Teams${LINK}`)
    // The caret's right edge at 500 is 99 px past the box's right edge at 401.
    expect(scrollBy).toHaveBeenCalledExactlyOnceWith({ left: 99, top: 0, behavior: "instant" })
  })

  it("scrolls the page down to a caret under the pane's bottom edge", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 200, top: 320 })
    paste(cell(page, "c4"), "Line one\nLine two")
    expect(scrollBy).toHaveBeenCalledExactlyOnceWith({ left: 0, top: 37, behavior: "instant" })
  })

  it("finds a caret after a pasted line break by the break's box", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 450, top: 120 })
    const line = Range.prototype.getClientRects
    // A collapsed range after a trailing br has no box; the br has one.
    Range.prototype.getClientRects = function (this: Range) {
      return this.collapsed ? ([] as unknown as DOMRectList) : line.call(this)
    }
    paste(cell(page, "c2"), `${LINK}\n`)
    expect(cell(page, "c2").lastChild).toHaveProperty("localName", "br")
    expect(scrollBy).toHaveBeenCalledExactlyOnceWith({ left: 49, top: 0, behavior: "instant" })
  })

  it("leaves the page where it is when the caret stays in view", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 380, top: 120 })
    paste(cell(page, "c2"), " room")
    expect(cell(page, "c2")).toHaveTextContent("Teams room")
    expect(scrollBy).not.toHaveBeenCalled()
  })

  it("brings the caret out from under the bars the page draws once it turns wide", async () => {
    const { host, page } = pane("document.html", TABLE)
    // The measurer reads the host with data-wide off and on; on draws the 8 px bar.
    const wide = () => host.hasAttribute("data-wide")
    const scrollBy = layout(host, () => (wide() ? 392 : 400), { left: 400, top: 120 })
    Object.defineProperty(host, "scrollWidth", { configurable: true, get: () => 900 })
    paste(cell(page, "c2"), LINK)
    expect(scrollBy).not.toHaveBeenCalled()

    // jsdom keeps no selection inside a shadow root: the caret the paste left.
    const caret = document.createRange()
    caret.setStart(cell(page, "c2").lastChild!, (cell(page, "c2").lastChild as Text).length)
    vi.spyOn(document, "getSelection").mockReturnValue({ rangeCount: 1, getRangeAt: () => caret } as unknown as Selection)
    const observer = observers.find((entry) => entry.targets.includes(page.querySelector("[data-output-root]")!))!
    observer.measure()
    await new Promise((resolve) => requestAnimationFrame(resolve))

    expect(wide()).toBe(true)
    expect(scrollBy).toHaveBeenCalledExactlyOnceWith({ left: 7, top: 0, behavior: "instant" })
    // A measure that leaves data-wide as it was does not move the page.
    observer.measure()
    await new Promise((resolve) => requestAnimationFrame(resolve))
    expect(scrollBy).toHaveBeenCalledOnce()
  })

  it("moves no page that turns wide while nothing is edited", async () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => (host.hasAttribute("data-wide") ? 392 : 400), { left: 400, top: 120 })
    Object.defineProperty(host, "scrollWidth", { configurable: true, get: () => 900 })
    const caret = document.createRange()
    caret.setStart(cell(page, "c2").firstChild!, 5)
    vi.spyOn(document, "getSelection").mockReturnValue({ rangeCount: 1, getRangeAt: () => caret } as unknown as Selection)
    observers.find((entry) => entry.targets.includes(page.querySelector("[data-output-root]")!))!.measure()
    await new Promise((resolve) => requestAnimationFrame(resolve))
    expect(host.hasAttribute("data-wide")).toBe(true)
    expect(scrollBy).not.toHaveBeenCalled()
  })
})

describe("Tab in the Output editor", () => {
  const tab = (target: HTMLElement, shiftKey = false) => fireEvent.keyDown(target, { key: "Tab", shiftKey })

  it("moves the caret to the next cell, and to the next row's first cell after a row's last cell", () => {
    const { page } = pane("document.html", TABLE)
    const toEnd = vi.spyOn(Selection.prototype, "collapseToEnd")
    fireEvent.click(cell(page, "h2"))

    expect(tab(cell(page, "h2"))).toBe(false)
    expect(cell(page, "h2")).not.toHaveAttribute("contenteditable")
    expect(cell(page, "c1")).toHaveAttribute("contenteditable", "true")
    expect(page.activeElement).toBe(cell(page, "c1"))
    expect(toEnd).toHaveBeenCalled()

    expect(tab(cell(page, "c1"))).toBe(false)
    expect(page.activeElement).toBe(cell(page, "c2"))
  })

  it("moves the caret to the previous cell on Shift+Tab", () => {
    const { page } = pane("document.html", TABLE)
    fireEvent.click(cell(page, "c3"))
    expect(tab(cell(page, "c3"), true)).toBe(false)
    expect(page.activeElement).toBe(cell(page, "c2"))
    expect(cell(page, "c2")).toHaveAttribute("contenteditable", "true")
  })

  it("puts the text typed next into the cell it moved to", () => {
    const { page } = pane("document.html", TABLE)
    fireEvent.click(cell(page, "c1"))
    tab(cell(page, "c1"))
    cell(page, "c2").append(" call")
    fireEvent.input(cell(page, "c2"))
    expect(cell(page, "c2")).toHaveTextContent("Teams call")
    expect(screen.getByRole("button", { name: /^Save/ })).toBeEnabled()
  })

  it("outlines a cell the caret reached by Tab, and no cell after a click (L743)", () => {
    const { host, page } = pane("document.html", TABLE)
    fireEvent.click(cell(page, "c1"))
    expect(host).not.toHaveAttribute("data-output-keyboard")
    tab(cell(page, "c1"))
    expect(host).toHaveAttribute("data-output-keyboard")
    fireEvent.click(cell(page, "c2"))
    expect(host).not.toHaveAttribute("data-output-keyboard")
  })

  it("lets focus leave the table from its last cell on Tab and its first cell on Shift+Tab", () => {
    const { page } = pane("document.html", TABLE)
    fireEvent.click(cell(page, "c4"))
    expect(tab(cell(page, "c4"))).toBe(true)
    fireEvent.click(cell(page, "h1"))
    expect(tab(cell(page, "h1"), true)).toBe(true)
  })

  it("moves cells only with a collapsed caret; with a selection, focus leaves the page", () => {
    const { page } = pane("document.html", TABLE)
    fireEvent.click(cell(page, "c1"))
    const text = cell(page, "c1").firstChild!
    let range = new StaticRange({ startContainer: text, startOffset: 1, endContainer: text, endOffset: 4 })
    vi.spyOn(document, "getSelection").mockReturnValue({
      rangeCount: 1,
      getComposedRanges: () => [range],
      getRangeAt: () => null,
      selectAllChildren: () => {},
      collapseToEnd: () => {},
    } as unknown as Selection)

    expect(tab(cell(page, "c1"))).toBe(true)
    expect(cell(page, "c2")).not.toHaveAttribute("contenteditable")

    range = new StaticRange({ startContainer: text, startOffset: 4, endContainer: text, endOffset: 4 })
    expect(tab(cell(page, "c1"))).toBe(false)
    expect(page.activeElement).toBe(cell(page, "c2"))
  })

  it("scrolls the page to the caret at the end of a cell past the pane's edge", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 0, top: 0 })
    // A caret at a cell's end has no box; the last line of the cell's text stands in.
    Range.prototype.getClientRects = function (this: Range) {
      if (this.collapsed) return [] as unknown as DOMRectList
      return [
        { left: 20, right: 380, top: 120, bottom: 138, width: 360, height: 18 },
        { left: 20, right: 500, top: 138, bottom: 156, width: 480, height: 18 },
      ] as unknown as DOMRectList
    }
    fireEvent.click(cell(page, "c1"))
    tab(cell(page, "c1"))
    expect(page.activeElement).toBe(cell(page, "c2"))
    expect(scrollBy).toHaveBeenCalledExactlyOnceWith({ left: 99, top: 0, behavior: "instant" })
  })

  it("leaves the page where it is when the caret at a cell's end is in view on a line wider than the pane", () => {
    const { host, page } = pane("document.html", TABLE)
    const scrollBy = layout(host, () => 400, { left: 0, top: 0 })
    // The line runs from 320 px left of the box to the caret at 380, inside it.
    Range.prototype.getClientRects = function (this: Range) {
      if (this.collapsed) return [] as unknown as DOMRectList
      return [{ left: -320, right: 380, top: 120, bottom: 138, width: 700, height: 18 }] as unknown as DOMRectList
    }
    fireEvent.click(cell(page, "c1"))
    tab(cell(page, "c1"))
    tab(cell(page, "c2"), true)
    tab(cell(page, "c1"))
    expect(page.activeElement).toBe(cell(page, "c2"))
    expect(scrollBy).not.toHaveBeenCalled()
  })

  it("keeps today's behaviour outside a table", () => {
    const { page } = pane("email.html")
    fireEvent.click(cell(page, "p1"))
    expect(tab(cell(page, "p1"))).toBe(true)
    expect(tab(cell(page, "p1"), true)).toBe(true)
  })
})
