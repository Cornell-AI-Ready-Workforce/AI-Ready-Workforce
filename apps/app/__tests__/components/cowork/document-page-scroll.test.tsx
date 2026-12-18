/**
 * L628: a document page wider than its pane keeps its scroll bars drawn (the
 * source frame's document and an output's host), and History's Before and
 * After panes keep the table cell wrap of before L626. jsdom draws no scroll
 * bars and has no layout: the rule text, where it applies and the data-wide
 * measurement from stand-in sizes are the checks here, and the browser look
 * checks the bar and the widths. The frame's measurement is in
 * source-frame-bridge-script.test.ts.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"

afterEach(cleanup)

const FRAME_PAGE = 'html[data-profile="document"][data-wide]:not([data-output-root])'
const bar = (part: string) => `${FRAME_PAGE}::-webkit-scrollbar${part},:host([data-wide])::-webkit-scrollbar${part}`

describe("the document page's scroll bar", () => {
  it("is drawn on a wide source frame's document and a wide output's host, thin and in the document tokens", () => {
    const css = profileStylesheet("document")
    expect(css).toContain(`${bar("")}{width:8px;height:8px}`)
    expect(css).toContain(`${bar("-thumb")}{border-radius:4px;background:color-mix(in srgb,var(--doc-muted) 55%,var(--doc-bg))}`)
    expect(css).toContain(`${bar("-thumb:hover")}{background:var(--doc-muted)}`)
    expect(css).toContain(`${bar("-track")}{background:transparent}`)
    expect(css).toContain(`${bar("-corner")}{background:transparent}`)
  })

  it("reaches a document source's frame and a document output's shadow root, and no other profile", () => {
    const body = '<!DOCTYPE html><html lang="en" data-profile="document"><head><meta charset="utf-8"><title>Policy</title></head><body><h1>Policy</h1></body></html>'
    expect(buildSourceSrcdoc(body, "document", "light")).toContain(`${bar("")}{width:8px;height:8px}`)
    for (const profile of ["email", "spreadsheet", "deck"] as const) expect(profileStylesheet(profile)).not.toContain("::-webkit-scrollbar")

    const output = (name: string) => {
      render(<FileViewerPane artifact={outputTemplateArtifact(name)} requestedTitle={name} loading={false} error={null} onClose={vi.fn()} />)
      const styles = Array.from(screen.getByTestId("output-page").shadowRoot!.querySelectorAll("style"), (node) => node.textContent).join("\n")
      cleanup()
      return styles
    }
    expect(output("document.html")).toContain(`${bar("")}{width:8px;height:8px}`)
    expect(output("email.html")).not.toContain("::-webkit-scrollbar")
  })
})

describe("a table in a source document", () => {
  // jsdom has no layout: the computed rules are the check here.
  // document-scroll-bar.e2e.ts checks the widths, the bar and the tab stop.
  const table = (root: "source" | "output") => {
    const html = document.documentElement
    html.setAttribute("data-profile", "document")
    html.toggleAttribute("data-output-root", root === "output")
    const style = document.createElement("style")
    style.textContent = profileStylesheet("document")
    const element = document.createElement("table")
    document.head.append(style)
    document.body.append(element)
    onTestFinished(() => {
      style.remove()
      element.remove()
      html.removeAttribute("data-profile")
      html.removeAttribute("data-output-root")
    })
    return getComputedStyle(element)
  }

  it("scrolls sideways in its own box, as wide as its columns up to the page", () => {
    const style = table("source")
    expect([style.display, style.width, style.maxWidth, style.overflowX]).toEqual(["block", "fit-content", "100%", "auto"])
  })

  it("keeps an output's table as a table: its page scrolls sideways", () => {
    expect(table("output").display).toBe("table")
  })
})

describe("an output host's data-wide", () => {
  type Observer = { measure: () => void; targets: Element[]; disconnected: boolean }
  let observers: Observer[]
  beforeEach(() => {
    observers = []
    // jsdom stand-in: jsdom has no ResizeObserver; the test runs the callback
    // where a browser would after a size change.
    vi.stubGlobal("ResizeObserver", class {
      observer: Observer
      constructor(measure: () => void) {
        this.observer = { measure, targets: [], disconnected: false }
        observers.push(this.observer)
      }
      observe(target: Element) { this.observer.targets.push(target) }
      unobserve() {}
      disconnect() { this.observer.disconnected = true }
    })
  })
  afterEach(() => vi.unstubAllGlobals())

  const mount = (name: string) => {
    render(<FileViewerPane artifact={outputTemplateArtifact(name)} requestedTitle={name} loading={false} error={null} onClose={vi.fn()} />)
    const host = screen.getByTestId("output-page")
    // The selection toolbar watches the host too; this one also watches the page.
    const page = host.shadowRoot!.querySelector("[data-output-root]")
    return { host, observer: observers.find((observer) => observer.targets.includes(page!)) }
  }
  // jsdom stand-in for layout: scrollWidth, clientWidth and offsetWidth as the
  // browser gives them with data-wide off and on (on draws the 8 px bar).
  // Each frame runs the observer again, as a size change would, and the
  // attribute is read after the host's frame callback.
  type Sizes = [scrollWidth: number, clientWidth: number, offsetWidth: number]
  const frames = async (host: HTMLElement, observer: Observer, off: Sizes, on: Sizes) => {
    for (const [index, name] of ["scrollWidth", "clientWidth", "offsetWidth"].entries()) {
      Object.defineProperty(host, name, { configurable: true, get: () => (host.hasAttribute("data-wide") ? on : off)[index] })
    }
    const states = []
    for (let frame = 0; frame < 4; frame += 1) {
      observer.measure()
      await new Promise((resolve) => requestAnimationFrame(resolve))
      states.push(host.hasAttribute("data-wide"))
    }
    return states
  }

  it("watches a document output's host and page, and is set only while the page is wider than the host", async () => {
    const { host, observer } = mount("document.html")
    expect(observer?.targets).toEqual([host, host.shadowRoot!.querySelector("[data-output-root]")])
    expect(host.hasAttribute("data-wide")).toBe(false)
    // At CSS zoom 0.9 the 1 px border computes to 0.5556 px: a page that fits
    // measures 770 against 769.89 px inside the borders. It never turns on.
    host.style.border = "0.5556px solid"
    expect(await frames(host, observer!, [770, 770, 771], [762, 762, 771])).toEqual([false, false, false, false])
    expect(await frames(host, observer!, [771, 770, 771], [771, 762, 771])).toEqual([false, false, false, false])
    expect(await frames(host, observer!, [1200, 770, 771], [1200, 762, 771])).toEqual([true, true, true, true])
    // A wider pane takes the attribute off.
    expect(await frames(host, observer!, [1300, 1300, 1301], [1300, 1292, 1301])).toEqual([false, false, false, false])
  })

  // jsdom stand-in for scrolling: a host scrolled to (left, 50). Dropping
  // data-wide drops the 8 px bars, so the browser clamps left to the smaller
  // off-state maximum; scrollTo clamps to the current state's maximum.
  const scrolled = (host: HTMLElement, off: Sizes, on: Sizes, start: number) => {
    let left = start
    const max = () => (host.hasAttribute("data-wide") ? on : off)
    for (const [index, name] of ["scrollWidth", "clientWidth", "offsetWidth"].entries()) {
      Object.defineProperty(host, name, { configurable: true, get: () => max()[index] })
    }
    Object.defineProperty(host, "scrollLeft", { configurable: true, get: () => left })
    Object.defineProperty(host, "scrollTop", { configurable: true, get: () => 50 })
    const remove = host.removeAttribute.bind(host)
    host.removeAttribute = (name: string) => {
      remove(name)
      left = Math.min(left, max()[0] - max()[1])
    }
    const scrollTo = vi.fn((options: ScrollToOptions) => { left = Math.min(options.left!, max()[0] - max()[1]) })
    host.scrollTo = scrollTo as unknown as HTMLElement["scrollTo"]
    return { scrollTo, left: () => left }
  }
  const measured = async (host: HTMLElement, observer: Observer) => {
    observer.measure()
    await new Promise((resolve) => requestAnimationFrame(resolve))
  }

  it("keeps the host's scroll position across a measure", async () => {
    const { host, observer } = mount("document.html")
    host.setAttribute("data-wide", "")
    // Scrolled to the right edge of a wide page: on max 438, off max 430.
    const edge = scrolled(host, [1200, 770, 771], [1200, 762, 771], 438)
    await measured(host, observer!)
    expect(host.hasAttribute("data-wide")).toBe(true)
    expect(edge.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 438, top: 50, behavior: "instant" })
    expect(edge.left()).toBe(438)
    // No clamp, no write.
    const middle = scrolled(host, [1200, 770, 771], [1200, 762, 771], 100)
    await measured(host, observer!)
    expect(middle.scrollTo).not.toHaveBeenCalled()
    expect(middle.left()).toBe(100)
    // The page now fits: the attribute ends off and the browser clamps the
    // restored position to the page's maximum.
    const fits = scrolled(host, [770, 770, 771], [770, 762, 771], 8)
    await measured(host, observer!)
    expect(host.hasAttribute("data-wide")).toBe(false)
    expect(fits.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 8, top: 50, behavior: "instant" })
    expect(fits.left()).toBe(0)
  })

  // WebKit keeps a box's native bars when the bar rule starts to match after
  // they are drawn. When data-wide comes on, the measure hides the overflow
  // for one layout, so the bars are drawn again with the rule. The restore
  // comes after it, so a position the step moves is put back.
  it("redraws the host's bars once when data-wide comes on, before the scroll restore", async () => {
    const { host, observer } = mount("document.html")
    const steps: string[] = []
    // jsdom stand-in: a host scrolled to (start, 50); a layout read with the
    // overflow hidden counts as the redraw and sends the position to 0.
    const watch = (off: Sizes, on: Sizes, start: number) => {
      let left = start
      const sizes = () => (host.hasAttribute("data-wide") ? on : off)
      Object.defineProperty(host, "scrollWidth", { configurable: true, get: () => sizes()[0] })
      Object.defineProperty(host, "clientWidth", { configurable: true, get: () => sizes()[1] })
      Object.defineProperty(host, "offsetWidth", {
        configurable: true,
        get: () => {
          if (host.style.overflow === "hidden") { steps.push("redraw"); left = 0 }
          return sizes()[2]
        },
      })
      Object.defineProperty(host, "scrollLeft", { configurable: true, get: () => left })
      Object.defineProperty(host, "scrollTop", { configurable: true, get: () => 50 })
      const scrollTo = vi.fn((options: ScrollToOptions) => { steps.push("restore"); left = options.left! })
      host.scrollTo = scrollTo as unknown as HTMLElement["scrollTo"]
      return { scrollTo, left: () => left }
    }
    // An inline longhand with its priority, which the shorthand does not hold.
    host.style.cssText = "overflow-y: scroll !important"
    const widened = watch([1200, 770, 771], [1200, 762, 771], 300)
    await measured(host, observer!)
    expect(host.hasAttribute("data-wide")).toBe(true)
    expect(steps).toEqual(["redraw", "restore"])
    expect(widened.scrollTo).toHaveBeenCalledExactlyOnceWith({ left: 300, top: 50, behavior: "instant" })
    expect(widened.left()).toBe(300)
    expect([host.style.getPropertyValue("overflow-y"), host.style.getPropertyPriority("overflow-y"), host.style.overflowX]).toEqual(["scroll", "important", ""])
    // A measure that keeps data-wide on, and one that takes it off, redraw nothing.
    steps.length = 0
    watch([1200, 770, 771], [1200, 762, 771], 100)
    await measured(host, observer!)
    watch([770, 770, 771], [770, 762, 771], 0)
    await measured(host, observer!)
    expect(host.hasAttribute("data-wide")).toBe(false)
    expect(steps).toEqual([])
  })

  it("disconnects on unmount and leaves other profiles unwatched", () => {
    const { observer } = mount("document.html")
    cleanup()
    expect(observer?.disconnected).toBe(true)
    expect(mount("email.html").observer).toBeUndefined()
  })
})

describe("History's compare panes", () => {
  const TABLE = '<table><thead><tr data-id="t-1"><th data-id="t-1h1">Owner</th><th data-id="t-1h2">Systems</th></tr></thead><tbody><tr data-id="t-2"><td data-id="t-2c1">Renee Calloway</td><td data-id="t-2c2">ServiceNow</td></tr></tbody></table>'
  const history = () => {
    const template = outputTemplateArtifact("document.html")
    const content = (text: string) => String(template.latest_revision!.content).replace("</main>", `<p data-id="note">${text}</p>${TABLE}</main>`)
    const first = { ...template.latest_revision!, revision_id: "revision-1", revision_number: 1, content: content("Draft one") }
    const second = { ...first, revision_id: "revision-2", revision_number: 2, parent_revision_id: "revision-1", content: content("Draft two") }
    render(
      <FileViewerPane
        artifact={{ ...template, latest_revision_id: "revision-2", latest_revision: second }}
        revisions={[first, second]}
        initialMode="history"
        requestedTitle="document.html"
        loading={false}
        error={null}
        onClose={vi.fn()}
      />,
    )
    for (const trigger of ["View revision", "View changes"]) fireEvent.click(screen.getByRole("button", { name: trigger }))
    const pages = (name: string) => Array.from(screen.getByRole("region", { name }).querySelectorAll('[data-testid="output-page"]'), (host) => host.shadowRoot!)
    return { compare: pages("Revision 2 changes"), single: pages("Revision 1 changes") }
  }
  const wraps = (shadow: ShadowRoot) => Array.from(shadow.querySelectorAll("th,td"), (cell) => getComputedStyle(cell).overflowWrap)

  it("keep the old cell wrap in Before and After; View revision keeps whole words", () => {
    const { compare, single } = history()
    expect(compare).toHaveLength(2)
    for (const shadow of compare) expect(wraps(shadow)).toEqual(["anywhere", "anywhere", "anywhere", "anywhere"])
    expect(single).toHaveLength(1)
    expect(wraps(single[0])).toEqual(["break-word", "break-word", "break-word", "break-word"])
  })

  it("keep a numeric cell whole: the profile's numeric rule still wins in the panes", () => {
    const [before] = history().compare
    const cell = before.querySelector('[data-id="t-2c2"]')!
    cell.setAttribute("data-numeric", "")
    expect(getComputedStyle(cell).overflowWrap).toBe("normal")
  })
})
