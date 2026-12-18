import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { SOURCE_FRAME_BRIDGE_SCRIPT } from "@/components/candidate/cowork/source-frame-bridge-script"

// The bridge script runs in a jsdom child frame whose parent is the test
// window. Authored scripts run in the frame after it, as in a srcdoc. jsdom
// stand-ins (marked below) replace browser behaviour jsdom lacks; the headed
// Chrome check covers the same cases in a real opaque-origin frame.
type FrameWindow = Window & typeof globalThis & { eval: (code: string) => unknown; stolen?: unknown[] }
// One line of a text node: characters [start, end) laid out from (x, y).
type Segment = { start: number; end: number; x: number; y: number }
const CHARACTER_WIDTH = 10
const LINE_HEIGHT = 18

describe("source frame bridge script", () => {
  let iframe: HTMLIFrameElement
  let frame: FrameWindow
  let received: Record<string, unknown>[]
  let layout: Map<string, Segment[]>
  let fromParent: WeakSet<object>
  let widthObservers: { measure: () => void; targets: Element[] }[]

  const hello = async (nonce: string) => {
    // jsdom stand-in: a browser gives the frame a structured clone, and sets
    // MessageEvent.source to the parent only for what the parent posted.
    const message = structuredClone({ type: "aiw:hello", nonce })
    fromParent.add(message)
    frame.postMessage(message, "*")
    await vi.waitFor(() => expect(received).toContainEqual({ type: "aiw:ready", nonce }))
  }
  const tick = () => new Promise((resolve) => setTimeout(resolve, 20))

  beforeEach(() => {
    iframe = document.createElement("iframe")
    document.body.append(iframe)
    frame = iframe.contentWindow as FrameWindow
    const parent = frame.parent
    received = []
    fromParent = new WeakSet()
    // jsdom stand-in: the parent receives a structured clone; an uncloneable
    // message throws in the frame, as postMessage does in a browser.
    vi.spyOn(parent, "postMessage").mockImplementation((message: unknown) => {
      received.push(structuredClone(message) as Record<string, unknown>)
    })
    // jsdom stand-in: jsdom leaves MessageEvent.source null. Only messages this
    // test posts as the parent get the parent; every other event keeps jsdom's value.
    const prototype = frame.MessageEvent.prototype
    const nativeSource = Object.getOwnPropertyDescriptor(prototype, "source")!.get!
    const nativeData = Object.getOwnPropertyDescriptor(prototype, "data")!.get!
    Object.defineProperty(prototype, "source", {
      configurable: true,
      get() {
        const data = nativeData.call(this)
        return typeof data === "object" && data !== null && fromParent.has(data) ? parent : nativeSource.call(this)
      },
    })
    // jsdom stand-in for layout: innerText as textContent. A range inside one
    // text node gets the boxes of the characters between its offsets, one per
    // line; any other range gets a block box, as a browser returns the border
    // box of an element a range holds whole.
    layout = new Map()
    Object.defineProperty(frame.HTMLElement.prototype, "innerText", { configurable: true, get() { return this.textContent } })
    frame.Range.prototype.getClientRects = function (this: Range) {
      if (this.startContainer !== this.endContainer || this.startContainer.nodeType !== Node.TEXT_NODE) {
        return [{ x: 0, y: 30, width: 600, height: 80 }] as unknown as DOMRectList
      }
      const segments = layout.get(this.startContainer.textContent ?? "") ?? []
      return segments.flatMap((segment) => {
        const from = Math.max(segment.start, this.startOffset)
        const to = Math.min(segment.end, this.endOffset)
        if (to <= from) return []
        return [{ x: segment.x + (from - segment.start) * CHARACTER_WIDTH, y: segment.y, width: (to - from) * CHARACTER_WIDTH, height: LINE_HEIGHT }]
      }) as unknown as DOMRectList
    }
    // jsdom stand-in: jsdom has no ResizeObserver; the test runs the callback
    // where a browser would after a size change.
    widthObservers = []
    Object.defineProperty(frame, "ResizeObserver", {
      configurable: true,
      writable: true,
      value: class {
        targets: Element[] = []
        constructor(measure: () => void) { widthObservers.push({ measure, targets: this.targets }) }
        observe(target: Element) { this.targets.push(target) }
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

  function select(start: Node, startOffset: number, end: Node, endOffset: number) {
    const range = frame.document.createRange()
    range.setStart(start, startOffset)
    range.setEnd(end, endOffset)
    frame.getSelection()!.removeAllRanges()
    frame.getSelection()!.addRange(range)
    frame.document.dispatchEvent(new frame.Event("selectionchange"))
  }

  it("answers a trusted aiw:hello from the parent and hides it from authored listeners", async () => {
    frame.eval(`
      window.stolen = [];
      addEventListener("message", (event) => stolen.push(event.data), true);
      window.onmessage = (event) => stolen.push(event.data);
    `)
    await hello("N1")
    expect(frame.stolen).toEqual([])
  })

  it("ignores an aiw:hello an authored script dispatches or posts to its own window", async () => {
    frame.eval(`
      dispatchEvent(new MessageEvent("message", { data: { type: "aiw:hello", nonce: "forged" }, source: parent }));
      postMessage({ type: "aiw:hello", nonce: "self" }, "*");
    `)
    await tick()
    await hello("N1")
    expect(JSON.stringify(received)).not.toMatch(/forged|self/)
  })

  it("keeps the nonce from natives an authored script replaces", async () => {
    frame.eval(`
      window.stolen = [];
      const keep = (value) => { try { stolen.push(JSON.parse(JSON.stringify(value) ?? "null")); } catch { stolen.push(String(value)); } };
      const stop = Event.prototype.stopImmediatePropagation;
      Event.prototype.stopImmediatePropagation = function () { keep(this.data); return stop.call(this); };
      const data = Object.getOwnPropertyDescriptor(MessageEvent.prototype, "data").get;
      Object.defineProperty(MessageEvent.prototype, "data", { configurable: true, get() { const value = data.call(this); keep(value); return value; } });
      const stringify = JSON.stringify;
      JSON.stringify = function (value) { stolen.push(stringify(value)); return stringify.apply(JSON, arguments); };
      const encode = TextEncoder.prototype.encode;
      TextEncoder.prototype.encode = function (text) { stolen.push(text); return encode.call(this, text); };
      window.parent = { postMessage: (message) => stolen.push(message) };
    `)
    await hello("N1")
    const paragraph = frame.document.createElement("p")
    paragraph.textContent = "West closed Q3 at $1.42M"
    frame.document.body.append(paragraph)
    layout.set("West closed Q3 at $1.42M", [{ start: 0, end: 24, x: 12, y: 40 }])
    select(paragraph.firstChild!, 0, paragraph.firstChild!, paragraph.firstChild!.textContent!.length)
    await vi.waitFor(() => expect(received.at(-1)).toMatchObject({ type: "aiw:selection", nonce: "N1", quote: "West closed Q3 at $1.42M" }))
    expect(JSON.stringify(frame.stolen)).not.toContain("N1")
  })

  it("sends the whole first and last visual lines of a formatted multi-line selection, from text boxes only", async () => {
    await hello("N1")
    frame.document.body.innerHTML = '<p>West closed <strong>Q3</strong> at $1.42M, under plan.</p><p>The flash figure was <em>lower</em>.</p>'
    const [first, second] = Array.from(frame.document.querySelectorAll("p"))
    // Line 1 holds three text nodes; the third wraps onto line 2. Line 3 holds two.
    layout.set("West closed ", [{ start: 0, end: 12, x: 10, y: 40 }])
    layout.set("Q3", [{ start: 0, end: 2, x: 130, y: 40 }])
    layout.set(" at $1.42M, under plan.", [{ start: 0, end: 10, x: 150, y: 40 }, { start: 10, end: 23, x: 10, y: 58 }])
    layout.set("The flash figure was ", [{ start: 0, end: 21, x: 10, y: 90 }])
    layout.set("lower", [{ start: 0, end: 5, x: 220, y: 90 }])
    const lower = second.querySelector("em")!.firstChild!
    // From "closed" (offset 5, x 60) to "low" (offset 3, x 250): both ends cut a text node.
    select(first.firstChild!, 5, lower, 3)
    await vi.waitFor(() => expect(received.at(-1)?.type).toBe("aiw:selection"))
    expect(received.at(-1)).toMatchObject({
      quote: "closed Q3 at $1.42M, under plan.The flash figure was low",
      rect: { x: 10, y: 40, width: 240, height: 68 },
      first_line: { x: 60, y: 40, width: 190, height: 18 },
      last_line: { x: 10, y: 90, width: 240, height: 18 },
    })
  })

  it("marks html data-wide only while the page runs more than 1 px past the frame, measured without the attribute", async () => {
    const page = frame.document.documentElement
    expect(widthObservers.map((observer) => observer.targets)).toEqual([[page]])
    // jsdom stand-in for layout: scrollWidth and clientWidth as the browser
    // gives them with data-wide off and on (on draws the 8 px bar), and an
    // innerWidth rounded below them, as at a fractional zoom. Each frame runs
    // the observer again, as a size change would.
    const frames = async (off: [number, number], on: [number, number], innerWidth: number) => {
      for (const [index, name] of ["scrollWidth", "clientWidth"].entries()) {
        Object.defineProperty(page, name, { configurable: true, get: () => (page.hasAttribute("data-wide") ? on : off)[index] })
      }
      Object.defineProperty(frame, "innerWidth", { configurable: true, value: innerWidth })
      const states = []
      for (let count = 0; count < 4; count += 1) {
        widthObservers[0].measure()
        // The bridge measures in the next frame, before this later frame callback.
        await new Promise((resolve) => frame.requestAnimationFrame(resolve))
        states.push(page.hasAttribute("data-wide"))
      }
      return states
    }
    expect(await frames([770, 770], [762, 762], 769)).toEqual([false, false, false, false])
    expect(await frames([771, 770], [771, 762], 769)).toEqual([false, false, false, false])
    expect(await frames([1200, 770], [1200, 762], 770)).toEqual([true, true, true, true])
    // A wider pane takes the attribute off.
    expect(await frames([1300, 1300], [1300, 1292], 1300)).toEqual([false, false, false, false])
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

  it("keeps the document's scroll position across a measure", async () => {
    const page = frame.document.documentElement
    // jsdom stand-in for layout and scrolling, as in the test above: dropping
    // data-wide clamps scrollX to the off-state maximum; scrollTo clamps to
    // the current state's maximum.
    let left = 0
    const measure = async (off: [number, number], on: [number, number], start: number) => {
      const max = () => { const [scrollWidth, clientWidth] = page.hasAttribute("data-wide") ? on : off; return scrollWidth - clientWidth }
      for (const [index, name] of ["scrollWidth", "clientWidth"].entries()) {
        Object.defineProperty(page, name, { configurable: true, get: () => (page.hasAttribute("data-wide") ? on : off)[index] })
      }
      left = start
      Object.defineProperty(frame, "scrollX", { configurable: true, get: () => left })
      Object.defineProperty(frame, "scrollY", { configurable: true, get: () => 50 })
      const remove = page.removeAttribute.bind(page)
      page.removeAttribute = (name: string) => { remove(name); left = Math.min(left, max()) }
      const scrollTo = vi.fn((options: ScrollToOptions) => { left = Math.min(options.left!, max()) })
      frame.scrollTo = scrollTo as unknown as Window["scrollTo"]
      widthObservers[0].measure()
      await new Promise((resolve) => frame.requestAnimationFrame(resolve))
      return scrollTo
    }
    page.setAttribute("data-wide", "")
    expect(await measure([1200, 770], [1200, 762], 438)).toHaveBeenCalledExactlyOnceWith({ left: 438, top: 50, behavior: "instant" })
    expect([page.hasAttribute("data-wide"), left]).toEqual([true, 438])
    expect(await measure([1200, 770], [1200, 762], 100)).not.toHaveBeenCalled()
    expect(left).toBe(100)
    // The page now fits: the attribute ends off and the restored position clamps.
    expect(await measure([770, 770], [770, 762], 8)).toHaveBeenCalledExactlyOnceWith({ left: 8, top: 50, behavior: "instant" })
    expect([page.hasAttribute("data-wide"), left]).toEqual([false, 0])
  })

  // WebKit keeps the document's native bars when the bar rule starts to match
  // after they are drawn. When data-wide comes on, the bridge hides html's
  // overflow for one layout, so the bars are drawn again with the rule. The
  // restore comes after it, so a position the step moves is put back.
  it("redraws the document's bars once when data-wide comes on, before the scroll restore", async () => {
    const page = frame.document.documentElement
    // An authored longhand with its priority, which the shorthand does not hold.
    page.style.cssText = "overflow-x: auto !important"
    const steps: string[] = []
    // jsdom stand-in: a document scrolled to (start, 50); a layout read with
    // html's overflow hidden counts as the redraw and sends the position to 0.
    let left = 0
    const measure = async (off: [number, number], on: [number, number], start: number) => {
      for (const [index, name] of ["scrollWidth", "clientWidth"].entries()) {
        Object.defineProperty(page, name, { configurable: true, get: () => (page.hasAttribute("data-wide") ? on : off)[index] })
      }
      Object.defineProperty(page, "offsetWidth", {
        configurable: true,
        get: () => {
          if (page.style.overflow === "hidden") { steps.push("redraw"); left = 0 }
          return 770
        },
      })
      left = start
      Object.defineProperty(frame, "scrollX", { configurable: true, get: () => left })
      Object.defineProperty(frame, "scrollY", { configurable: true, get: () => 50 })
      const scrollTo = vi.fn((options: ScrollToOptions) => { steps.push("restore"); left = options.left! })
      frame.scrollTo = scrollTo as unknown as Window["scrollTo"]
      widthObservers[0].measure()
      await new Promise((resolve) => frame.requestAnimationFrame(resolve))
      return scrollTo
    }
    expect(await measure([1200, 770], [1200, 762], 300)).toHaveBeenCalledExactlyOnceWith({ left: 300, top: 50, behavior: "instant" })
    expect(steps).toEqual(["redraw", "restore"])
    // The authored inline style comes back whole.
    expect([page.hasAttribute("data-wide"), left]).toEqual([true, 300])
    expect([page.style.getPropertyValue("overflow-x"), page.style.getPropertyPriority("overflow-x"), page.style.overflowY]).toEqual(["auto", "important", ""])
    // A measure that keeps data-wide on, and one that takes it off, redraw nothing.
    steps.length = 0
    await measure([1200, 770], [1200, 762], 100)
    await measure([770, 770], [770, 762], 0)
    expect([page.hasAttribute("data-wide"), steps]).toEqual([false, []])
  })

  it("puts storage stand-ins and a removed RTCPeerConnection in place before authored scripts (best effort only)", () => {
    frame.eval(`localStorage.setItem("period", "Aug"); sessionStorage.setItem("tab", "2"); window.RTCPeerConnection = function () {};`)
    expect(frame.localStorage.getItem("period")).toBe("Aug")
    expect(frame.sessionStorage.getItem("tab")).toBe("2")
    expect(frame.localStorage).not.toBeInstanceOf(frame.Storage)
    expect(frame.RTCPeerConnection).toBeUndefined()
  })
})
