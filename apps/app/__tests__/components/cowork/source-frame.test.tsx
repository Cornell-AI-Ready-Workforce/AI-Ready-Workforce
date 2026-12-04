import { act, fireEvent, render, screen } from "@testing-library/react"
import { Activity, type ComponentProps } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { SourceFrame } from "@/components/candidate/cowork/source-frame"
import { buildSourceSrcdoc, SOURCE_FRAME_CSP } from "@/components/candidate/cowork/source-frame-document"
import { setThemePreference, THEME_STORAGE_KEY } from "@/lib/theme"

const META = '<meta charset="utf-8">'
const BODY = `<!DOCTYPE html>
<html lang="en">
<head>
${META}
<title>Q3 regional sales</title>
<script>document.title = "drawn"</script>
</head>
<body><p>West closed Q3 at $1.42M.</p></body>
</html>`
const OTHER = BODY.replace("$1.42M", "$1.40M")
const FAILED = "This source didn’t open, please reload."

// architecture/output-html-v1.md § Styles (H10).
const TOKENS = [
  "--doc-bg", "--doc-fg", "--doc-muted", "--doc-rule", "--doc-surface", "--doc-accent", "--doc-accent-fill",
  "--doc-on-accent", "--chart-1", "--chart-2", "--chart-3", "--chart-4", "--chart-5", "--chart-6",
]

const parse = (html: string) => new DOMParser().parseFromString(html, "text/html")

describe("buildSourceSrcdoc", () => {
  it("adds the CSP meta, the token stylesheet and the bridge directly after meta[charset], in that order", () => {
    const srcdoc = buildSourceSrcdoc(BODY, null, "dark")!
    const authored = BODY.slice(BODY.indexOf(META) + META.length)
    expect(srcdoc.startsWith(`<!DOCTYPE html>\n<html data-theme="dark" lang="en">\n<head>\n${META}<meta http-equiv=`)).toBe(true)
    expect(srcdoc.endsWith(authored)).toBe(true)

    const parsed = parse(srcdoc)
    expect(parsed.documentElement.getAttribute("data-theme")).toBe("dark")
    const [charset, csp, style, bridge, title, script] = Array.from(parsed.head.children)
    expect(charset.outerHTML).toBe(META)
    expect(csp.getAttribute("http-equiv")).toBe("Content-Security-Policy")
    expect(csp.getAttribute("content")).toBe(SOURCE_FRAME_CSP)
    expect(SOURCE_FRAME_CSP).toContain("webrtc 'block'")
    expect(style.tagName).toBe("STYLE")
    expect(bridge.tagName).toBe("SCRIPT")
    expect(bridge.textContent).toContain("aiw:hello")
    expect(title.tagName).toBe("TITLE")
    expect(script.textContent).toBe('document.title = "drawn"')
  })

  it("defines every output_html_v1 token for the light and the dark theme", () => {
    const style = parse(buildSourceSrcdoc(BODY, null, "light")!).querySelector("style")!.textContent!
    const [light, dark] = style.split(':root[data-theme="dark"]')
    for (const token of TOKENS) {
      expect(light).toMatch(new RegExp(`${token}:#[0-9a-f]{6}[;}]`))
      expect(dark).toMatch(new RegExp(`${token}:#[0-9a-f]{6}[;}]`))
    }
  })

  // Attacks beyond the shared corpus (source-frame-head-prefix.test.ts).
  it("refuses tag names cut by non-ASCII whitespace, quotes outside values and charset outside its own attribute", () => {
    const start = (head: string, meta = META) => `<!DOCTYPE html><html lang="en">${head}${meta}<title>t</title>`
    for (const body of [
      // U+00A0 and U+2028 are part of a tag name in HTML: "<head\u00a0>" is not head.
      start("<head\u00a0>"),
      start("<head\u2028>"),
      start("<head>", '<meta\u00a0charset="utf-8">'),
      // A quote outside a value would hide a script from a naive scanner.
      start(`<head a"b><script>steal()</script><x y=">`),
      start("<head>", '<meta content="charset=utf-8">'),
      start("<head>", '<meta data-charset="utf-8">'),
      // An unquoted value runs to "/", so the charset is "utf-8/".
      start("<head>", "<meta charset=utf-8/>"),
      start("<header>"),
      start("<head/>"),
    ]) {
      expect(buildSourceSrcdoc(body, null, "light"), JSON.stringify(body.slice(0, 80))).toBeNull()
    }
  })
})

describe("SourceFrame", () => {
  const frame = () => screen.getByTitle("Q3 regional sales") as HTMLIFrameElement
  type Props = Partial<ComponentProps<typeof SourceFrame>>

  function controls(element: HTMLIFrameElement) {
    const postMessage = vi.spyOn(element.contentWindow!, "postMessage").mockImplementation(() => {})
    const posted = () => postMessage.mock.calls.map(([message]) => message as Record<string, string>)
    const nonce = () => posted().filter((message) => message.type === "aiw:hello").at(-1)!.nonce
    const send = (data: unknown) =>
      act(() => {
        // A browser delivers a structured clone of what the frame posted.
        window.dispatchEvent(new MessageEvent("message", { data: structuredClone(data), origin: "null", source: element.contentWindow }))
      })
    const ready = () => {
      fireEvent.load(element)
      send({ type: "aiw:ready", nonce: nonce() })
    }
    return { posted, nonce, send, ready }
  }

  // jsdom fires an iframe's own load on a real setImmediate. Settling it right
  // after the render keeps it from landing in the middle of a test.
  const settle = () => act(() => new Promise<void>((resolve) => setImmediate(resolve)))

  async function mount(props: Props = {}) {
    const view = render(<SourceFrame title="Q3 regional sales" profile={null} body={BODY} {...props} />)
    const element = frame()
    const frameControls = controls(element)
    await settle()
    return { ...view, element, ...frameControls }
  }

  // jsdom has no layout: a 600 x 400 frame at (100, 600).
  function size(element: HTMLIFrameElement) {
    vi.spyOn(element, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ x: 100, y: 600, width: 600, height: 400 }))
    Object.defineProperties(element, { clientWidth: { value: 600 }, clientHeight: { value: 400 } })
  }

  const selection = (nonce: string, quote = "West closed Q3") => ({
    type: "aiw:selection",
    nonce,
    quote,
    rect: { x: 20, y: 130, width: 200, height: 60 },
    first_line: { x: 120, y: 130, width: 100, height: 20 },
    last_line: { x: 20, y: 170, width: 80, height: 20 },
  })

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] })
  })

  afterEach(() => {
    vi.useRealTimers()
    window.localStorage.removeItem(THEME_STORAGE_KEY)
  })

  it("renders the stored body in a scripts-only sandbox with the current theme", async () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark")
    const { element } = await mount()
    expect(element.getAttribute("sandbox")).toBe("allow-scripts")
    expect(element.getAttribute("srcdoc")).toBe(buildSourceSrcdoc(BODY, null, "dark"))
  })

  it("leaves the frame out of server HTML, so no load can come before hydration", () => {
    const html = renderToString(<SourceFrame title="Q3 regional sales" profile={null} body={BODY} />)
    expect(html).not.toContain("<iframe")
    expect(html).not.toContain("West closed Q3")
  })

  it("reports a selection's box and first and last lines clipped to the frame's visible area", async () => {
    const onSelectionChange = vi.fn()
    const { element, posted, nonce, send, ready } = await mount({ onSelectionChange })
    size(element)

    ready()
    expect(posted().at(-1)).toEqual({ type: "aiw:theme", theme: "light" })
    // The window is 768 px tall: the frame shows its top 168 px, so the last line is out of view.
    send(selection(nonce()))
    const placed = () => onSelectionChange.mock.lastCall?.[0]?.place()
    expect(placed()).toEqual({
      quote: "West closed Q3",
      rect: { left: 120, top: 730, right: 320, bottom: 768 },
      firstLine: { left: 220, top: 730, right: 320, bottom: 750 },
      lastLine: null,
      frame: { left: 100, top: 600, right: 700, bottom: 768 },
    })
    send({ ...selection(nonce(), "Below the fold"), rect: { x: 20, y: 300, width: 200, height: 20 } })
    expect(onSelectionChange).toHaveBeenLastCalledWith(expect.objectContaining({ quote: "Below the fold" }))
    expect(placed()).toBeNull()
  })

  it("keeps a selection through new callbacks and clears it when the frame goes or its source changes", async () => {
    const first = vi.fn()
    const { element, nonce, send, ready, rerender, unmount } = await mount({ onSelectionChange: first })
    size(element)
    ready()
    send(selection(nonce()))
    expect(first).toHaveBeenLastCalledWith(expect.objectContaining({ quote: "West closed Q3" }))
    const second = vi.fn()
    rerender(<SourceFrame title="Q3 regional sales" profile={null} body={BODY} onSelectionChange={second} />)
    await act(async () => {})
    expect(first).toHaveBeenLastCalledWith(expect.objectContaining({ quote: "West closed Q3" }))
    expect(second).not.toHaveBeenCalled()
    send(selection(nonce(), "Plan"))
    expect(second).toHaveBeenLastCalledWith(expect.objectContaining({ quote: "Plan" }))
    expect(frame()).toBe(element)

    rerender(<SourceFrame title="Q3 regional sales" profile={null} body={BODY.replace("$1.42M", "$1.40M")} onSelectionChange={second} />)
    expect(second).toHaveBeenCalledWith(null)

    second.mockClear()
    unmount()
    await act(async () => {})
    expect(second).toHaveBeenCalledWith(null)
  })

  it("starts a fresh lifecycle when a ready source changes to one that never loads", async () => {
    const { element, ready, rerender } = await mount()
    ready()
    // React sets srcdoc as an attribute; only the bridge's reset uses the property.
    const reset = vi.spyOn(element, "srcdoc", "set")
    rerender(<SourceFrame title="Q3 regional sales" profile={null} body={OTHER} />)
    act(() => vi.advanceTimersByTime(9999))
    expect(reset).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1))
    expect(reset).toHaveBeenCalledWith(buildSourceSrcdoc(OTHER, null, "light"))
  })

  it("gives a new source its own retry count after the old source failed twice", async () => {
    const { element, rerender } = await mount()
    const reset = vi.spyOn(element, "srcdoc", "set")
    for (let attempt = 0; attempt < 2; attempt += 1) {
      fireEvent.load(element)
      act(() => vi.advanceTimersByTime(2000))
    }
    expect(reset).toHaveBeenCalledTimes(2)
    rerender(<SourceFrame title="Q3 regional sales" profile={null} body={OTHER} />)
    fireEvent.load(element)
    act(() => vi.advanceTimersByTime(2000))
    expect(reset).toHaveBeenCalledTimes(3)
    expect(screen.queryByText(FAILED)).toBeNull()
  })

  it("drops messages the old source sent after the source changed", async () => {
    const onSelectionChange = vi.fn()
    const { element, posted, nonce, send, ready, rerender } = await mount({ onSelectionChange })
    size(element)
    ready()
    const old = nonce()
    rerender(<SourceFrame title="Q3 regional sales" profile={null} body={OTHER} onSelectionChange={onSelectionChange} />)
    expect(onSelectionChange).toHaveBeenLastCalledWith(null)
    const themes = () => posted().filter((message) => message.type === "aiw:theme").length
    send(selection(old))
    send({ type: "aiw:ready", nonce: old })
    fireEvent.load(element)
    send(selection(old))
    send({ type: "aiw:ready", nonce: old })
    expect(onSelectionChange).not.toHaveBeenCalledWith(expect.objectContaining({ quote: "West closed Q3" }))
    expect(themes()).toBe(1)
    send({ type: "aiw:ready", nonce: nonce() })
    expect(themes()).toBe(2)
  })

  it("sends a theme change to a ready frame and removes the toolbar", async () => {
    const onSelectionChange = vi.fn()
    const { element, posted, ready } = await mount({ onSelectionChange })
    ready()
    onSelectionChange.mockClear()

    act(() => setThemePreference("dark"))
    expect(posted().at(-1)).toEqual({ type: "aiw:theme", theme: "dark" })
    expect(onSelectionChange).toHaveBeenCalledWith(null)
    // The srcdoc keeps its first theme: a theme change never reloads the source.
    expect(element.getAttribute("srcdoc")).toBe(buildSourceSrcdoc(BODY, null, "light"))
  })

  it("sends a theme changed while hidden in an Activity when the frame shows again", async () => {
    const onSelectionChange = vi.fn()
    const tree = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <SourceFrame title="Q3 regional sales" profile={null} body={BODY} onSelectionChange={onSelectionChange} />
      </Activity>
    )
    const { rerender } = render(tree("visible"))
    const { posted, ready } = controls(frame())
    await settle()
    ready()
    rerender(tree("hidden"))
    await act(async () => {})
    expect(onSelectionChange).toHaveBeenLastCalledWith(null)
    act(() => setThemePreference("dark"))
    expect(posted().filter((message) => message.type === "aiw:theme").map((message) => message.theme)).toEqual(["light"])
    rerender(tree("visible"))
    expect(posted().at(-1)).toEqual({ type: "aiw:theme", theme: "dark" })
  })

  it("resets a frame that never loads, then after two failed resets offers Reload, which starts a fresh frame", () => {
    // No await before the timers run, so jsdom's own load never arrives.
    render(<SourceFrame title="Q3 regional sales" profile={null} body={BODY} />)
    const element = frame()
    const srcdoc = vi.spyOn(element, "srcdoc", "set")
    act(() => vi.advanceTimersByTime(9999))
    expect(srcdoc).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(1))
    expect(srcdoc).toHaveBeenCalledTimes(1)
    expect(srcdoc).toHaveBeenLastCalledWith(buildSourceSrcdoc(BODY, null, "light"))
    fireEvent.load(element)
    act(() => vi.advanceTimersByTime(2000))
    expect(srcdoc).toHaveBeenCalledTimes(2)
    fireEvent.load(element)
    act(() => vi.advanceTimersByTime(2000))

    expect(screen.queryByTitle("Q3 regional sales")).toBeNull()
    expect(screen.getByRole("status")).toHaveTextContent(FAILED)
    fireEvent.click(screen.getByRole("button", { name: "Reload" }))

    const fresh = frame()
    expect(fresh).not.toBe(element)
    const { nonce, send } = controls(fresh)
    fireEvent.load(fresh)
    send({ type: "aiw:ready", nonce: nonce() })
    act(() => vi.advanceTimersByTime(10_000))
    expect(screen.queryByText(FAILED)).toBeNull()
  })

  it("shows a body without the required head order as failed to open", () => {
    render(<SourceFrame title="Broken" profile={null} body="<p>Not a document</p>" />)
    expect(screen.queryByTitle("Broken")).toBeNull()
    expect(screen.getByRole("status")).toHaveTextContent(FAILED)
  })
})
