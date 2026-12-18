import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { SOURCE_FRAME_BRIDGE_SCRIPT } from "@/components/candidate/cowork/source-frame-bridge-script"

// The bridge script's table tab stops and arrow keys, in a jsdom child frame
// as in source-frame-bridge-script.test.ts. jsdom stand-ins (marked below)
// replace layout and scrolling; tests/document-scroll-bar.e2e.ts covers the
// same table in Chromium and WebKit.
type FrameWindow = Window & typeof globalThis & { eval: (code: string) => unknown }

describe("source frame bridge script: a table that scrolls in its own box", () => {
  let iframe: HTMLIFrameElement
  let frame: FrameWindow
  let widthObservers: { measure: () => void }[]

  beforeEach(() => {
    iframe = document.createElement("iframe")
    document.body.append(iframe)
    frame = iframe.contentWindow as FrameWindow
    vi.spyOn(frame.parent, "postMessage").mockImplementation(() => {})
    // jsdom stand-in: jsdom has no ResizeObserver; the test runs the callback
    // where a browser would after a size change.
    widthObservers = []
    Object.defineProperty(frame, "ResizeObserver", {
      configurable: true,
      writable: true,
      value: class {
        constructor(measure: () => void) { widthObservers.push({ measure }) }
        observe() {}
        disconnect() {}
      },
    })
    Object.defineProperty(frame, "RTCPeerConnection", { configurable: true, writable: true, value: function RTCPeerConnection() {} })
    frame.eval(SOURCE_FRAME_BRIDGE_SCRIPT)
  })

  afterEach(() => {
    iframe.remove()
    vi.restoreAllMocks()
  })

  it("gives a source table a tab stop and the table region's name only while it scrolls in its own box", async () => {
    const doc = frame.document
    const table = (html: string, overflowX: string) => {
      const element = doc.createElement("table")
      element.innerHTML = html
      // jsdom stand-in: the document profile makes a source table a scroll
      // box (overflow-x:auto); a table outside the profile stays visible.
      element.style.overflowX = overflowX
      doc.body.append(element)
      return element
    }
    const plain = table("<tbody><tr><td>Region</td></tr></tbody>", "auto")
    const captioned = table("<caption>Q3 totals</caption><tbody><tr><td>Region</td></tr></tbody>", "auto")
    const visible = table("<tbody><tr><td>Region</td></tr></tbody>", "visible")
    // jsdom stand-in for layout: each table's content and box widths.
    let sizes: [number, number] = [0, 0]
    for (const element of [plain, captioned, visible]) {
      for (const [index, name] of ["scrollWidth", "clientWidth"].entries()) {
        Object.defineProperty(element, name, { configurable: true, get: () => sizes[index] })
      }
    }
    const measure = async (scrollWidth: number, clientWidth: number) => {
      sizes = [scrollWidth, clientWidth]
      widthObservers[0].measure()
      await new Promise((resolve) => frame.requestAnimationFrame(resolve))
      return [plain, captioned, visible].map((element) => [element.getAttribute("tabindex"), element.getAttribute("aria-label")])
    }
    expect(await measure(542, 403)).toEqual([["0", "Scrollable table"], ["0", null], [null, null]])
    // Its table roles stay: the bridge sets no role.
    expect(plain.hasAttribute("role")).toBe(false)
    // jsdom stand-in for scrolling: the box keeps the position it is given.
    let left = 0
    Object.defineProperty(plain, "scrollLeft", { configurable: true, get: () => left, set: (value: number) => { left = value } })
    const key = (target: Element, name: string) => target.dispatchEvent(new frame.KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }))
    expect([key(plain, "ArrowRight"), key(plain, "ArrowRight"), key(plain, "ArrowLeft"), left]).toEqual([false, false, false, 80])
    // A table that fits keeps the browser's keys.
    expect(key(visible, "ArrowRight")).toBe(true)
    // 1 px over is a fit, as for the page.
    expect(await measure(404, 403)).toEqual([[null, null], [null, null], [null, null]])
  })

  it("leaves an author's title, tab stop and handled keys to the author", async () => {
    const doc = frame.document
    const table = (attributes: Record<string, string>, html: string) => {
      const element = doc.createElement("table")
      for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value)
      element.innerHTML = html
      // jsdom stand-in: the document profile makes a source table a scroll box.
      element.style.overflowX = "auto"
      // jsdom stand-in for layout: content wider than the box.
      Object.defineProperty(element, "scrollWidth", { configurable: true, get: () => 542 })
      Object.defineProperty(element, "clientWidth", { configurable: true, get: () => 403 })
      // jsdom stand-in for scrolling: the box keeps the position it is given.
      let left = 0
      Object.defineProperty(element, "scrollLeft", { configurable: true, get: () => left, set: (value: number) => { left = value } })
      doc.body.append(element)
      return element
    }
    const titled = table({ title: "Q3 totals" }, "<tbody><tr><td>Region</td></tr></tbody>")
    const handled = table({}, "<tbody><tr><td>Region</td></tr></tbody>")
    const authored = table({ tabindex: "0" }, "<caption>Q3 totals</caption><tbody><tr><td>Region</td></tr></tbody>")
    handled.addEventListener("keydown", (event) => event.preventDefault())
    widthObservers[0].measure()
    await new Promise((resolve) => frame.requestAnimationFrame(resolve))
    // A title names the table, so the bridge adds only the tab stop.
    expect([titled.getAttribute("tabindex"), titled.getAttribute("aria-label")]).toEqual(["0", null])
    const key = (target: Element) => target.dispatchEvent(new frame.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }))
    // A key the author's code already handled does not move the box again.
    expect([key(handled), handled.scrollLeft]).toEqual([false, 0])
    // A table with its own tab stop and name gets nothing from the bridge, so
    // its keys stay the browser's.
    expect([key(authored), authored.scrollLeft, authored.getAttribute("aria-label")]).toEqual([true, 0, null])
  })
})
