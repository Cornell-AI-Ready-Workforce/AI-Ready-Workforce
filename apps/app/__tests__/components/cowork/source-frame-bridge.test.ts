import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  clipFrameRect,
  createSourceFrameBridge,
  parseFrameMessage,
  type SourceFrameHost,
} from "@/components/candidate/cowork/source-frame-bridge"

const rect = { x: 10, y: 20, width: 100, height: 36 }
const firstLine = { x: 40, y: 20, width: 70, height: 18 }
const lastLine = { x: 10, y: 38, width: 50, height: 18 }
const lines = { first_line: firstLine, last_line: lastLine }

describe("parseFrameMessage", () => {
  it("accepts each frame message with exactly its fields", () => {
    for (const message of [
      { type: "aiw:ready", nonce: "n" },
      { type: "aiw:selection", nonce: "n", quote: "West is $1.42M", rect, ...lines },
      { type: "aiw:selection-cleared", nonce: "n" },
      { type: "aiw:error", nonce: "n", kind: "promise" },
    ]) {
      expect(parseFrameMessage(message)).toEqual(message)
    }
  })

  it("drops unknown types, missing or extra fields, wrong types and non-plain objects", () => {
    const selection = { type: "aiw:selection", nonce: "n", quote: "x", rect, ...lines }
    for (const data of [
      null,
      "aiw:ready",
      ["aiw:ready", "n"],
      new Date(),
      { type: "aiw:hello", nonce: "n" },
      { type: "aiw:theme", theme: "dark" },
      { type: "aiw:ready" },
      { type: "aiw:ready", nonce: 1 },
      { type: "aiw:ready", nonce: "n", extra: true },
      { type: "aiw:selection-cleared", nonce: "n", quote: "x" },
      { type: "aiw:selection", nonce: "n", quote: "x", rect },
      { ...selection, last_line: undefined },
      { ...selection, rect: { ...rect, z: 0 } },
      { ...selection, rect: { x: 0, y: 0, width: 1 } },
      { ...selection, rect: { ...rect, width: Number.NaN } },
      { ...selection, first_line: { ...firstLine, height: Number.POSITIVE_INFINITY } },
      { ...selection, last_line: { ...lastLine, x: "10" } },
      { type: "aiw:error", nonce: "n", kind: "syntax" },
      { type: "aiw:error", nonce: "n", kind: "runtime", message: "TypeError: secret" },
    ]) {
      expect(parseFrameMessage(data)).toBeNull()
    }
  })

  it("bounds the quote at 1 to 4,000 characters, counted as code points", () => {
    const message = (quote: string) => ({ type: "aiw:selection", nonce: "n", quote, rect, ...lines })
    expect(parseFrameMessage(message(""))).toBeNull()
    expect(parseFrameMessage(message("a".repeat(4000)))).not.toBeNull()
    expect(parseFrameMessage(message("a".repeat(4001)))).toBeNull()
    // Each emoji is one character and two UTF-16 units.
    expect(parseFrameMessage(message("a".repeat(3990) + "😀".repeat(10)))).not.toBeNull()
    expect(parseFrameMessage(message("a".repeat(3991) + "😀".repeat(10)))).toBeNull()
  })

  it("accepts a 4,000-character quote in a non-Latin script and drops a message over 20 KB", () => {
    // 12,000 bytes in UTF-8: over the old 8 KB cap.
    expect(parseFrameMessage({ type: "aiw:selection", nonce: "n", quote: "中".repeat(4000), rect, ...lines })).not.toBeNull()
    expect(parseFrameMessage({ type: "aiw:ready", nonce: "n".repeat(20 * 1024) })).toBeNull()
  })
})

describe("clipFrameRect", () => {
  const area = { origin: { left: 100, top: 50 }, visible: { left: 100, top: 80, right: 500, bottom: 400 } }

  it("moves a frame rect into viewport pixels", () => {
    expect(clipFrameRect({ x: 20, y: 100, width: 50, height: 20 }, area)).toEqual({ left: 120, top: 150, right: 170, bottom: 170 })
  })

  it("clips to the visible area and returns null when nothing remains", () => {
    expect(clipFrameRect({ x: 10, y: 20, width: 100, height: 18 }, area)).toEqual({ left: 110, top: 80, right: 210, bottom: 88 })
    expect(clipFrameRect({ x: 350, y: 300, width: 200, height: 100 }, area)).toEqual({ left: 450, top: 350, right: 500, bottom: 400 })
    expect(clipFrameRect({ x: 0, y: 0, width: 300, height: 30 }, area)).toBeNull()
    expect(clipFrameRect({ x: 500, y: 100, width: 40, height: 20 }, area)).toBeNull()
    expect(clipFrameRect({ x: 20, y: 100, width: -50, height: 20 }, area)).toBeNull()
  })
})

describe("createSourceFrameBridge", () => {
  let frameWindow: { postMessage: ReturnType<typeof vi.fn> }
  let host: { [K in keyof SourceFrameHost]: ReturnType<typeof vi.fn> }

  const posted = () => frameWindow.postMessage.mock.calls.map(([message]) => message as Record<string, string>)
  const hellos = () => posted().filter((message) => message.type === "aiw:hello")
  const lastHello = () => hellos().at(-1)!.nonce
  const themes = () => posted().filter((message) => message.type === "aiw:theme").map((message) => message.theme)
  // A browser delivers a structured clone of what the frame posted.
  const from = (data: unknown, overrides: Partial<{ source: unknown; origin: string }> = {}) =>
    ({ source: frameWindow, origin: "null", data: structuredClone(data), ...overrides }) as unknown as MessageEvent
  const asHost = (value: typeof host) => value as unknown as SourceFrameHost

  function readyBridge() {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    bridge.load()
    bridge.receive(from({ type: "aiw:ready", nonce: lastHello() }))
    return bridge
  }

  beforeEach(() => {
    vi.useFakeTimers()
    frameWindow = { postMessage: vi.fn() }
    host = {
      frameWindow: vi.fn(() => frameWindow),
      theme: vi.fn(() => "light"),
      reset: vi.fn(),
      unavailable: vi.fn(),
      selection: vi.fn(),
      error: vi.fn(),
    }
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it("challenges each load with a new nonce and sends the theme after aiw:ready", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    bridge.load()
    const first = lastHello()
    expect(frameWindow.postMessage).toHaveBeenCalledWith({ type: "aiw:hello", nonce: first }, "*")
    expect(host.selection).toHaveBeenCalledWith(null)

    bridge.receive(from({ type: "aiw:selection", nonce: first, quote: "x", rect, ...lines }))
    bridge.receive(from({ type: "aiw:ready", nonce: "guess" }))
    expect(posted().map((message) => message.type)).toEqual(["aiw:hello"])
    bridge.receive(from({ type: "aiw:ready", nonce: first }))
    expect(frameWindow.postMessage).toHaveBeenLastCalledWith({ type: "aiw:theme", theme: "light" }, "*")

    bridge.load()
    const second = lastHello()
    expect(second).not.toBe(first)
    bridge.receive(from({ type: "aiw:ready", nonce: first }))
    expect(posted().at(-1)?.type).toBe("aiw:hello")
    bridge.receive(from({ type: "aiw:ready", nonce: second }))
    expect(posted().at(-1)).toEqual({ type: "aiw:theme", theme: "light" })
  })

  it("accepts frame messages only from the frame's window, with origin null and the current nonce", () => {
    const bridge = readyBridge()
    const nonce = lastHello()
    const selection = { type: "aiw:selection", nonce, quote: "West", rect, ...lines }
    bridge.receive(from(selection, { source: {} }))
    bridge.receive(from(selection, { origin: "https://app.example" }))
    bridge.receive(from({ ...selection, nonce: "other" }))
    expect(host.selection).not.toHaveBeenCalledWith(expect.objectContaining({ quote: "West" }))

    bridge.receive(from(selection))
    expect(host.selection).toHaveBeenLastCalledWith({ quote: "West", rect, firstLine, lastLine })
    bridge.receive(from({ type: "aiw:selection-cleared", nonce }))
    expect(host.selection).toHaveBeenLastCalledWith(null)
  })

  it("resets srcdoc 2 seconds after a load without aiw:ready and shows unavailable after two failed resets", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    bridge.load()
    vi.advanceTimersByTime(1999)
    expect(host.reset).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(host.reset).toHaveBeenCalledTimes(1)

    bridge.load()
    vi.advanceTimersByTime(2000)
    expect(host.reset).toHaveBeenCalledTimes(2)
    expect(host.unavailable).not.toHaveBeenCalled()

    bridge.load()
    vi.advanceTimersByTime(2000)
    expect(host.reset).toHaveBeenCalledTimes(2)
    expect(host.unavailable).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)

    bridge.load()
    vi.advanceTimersByTime(10_000)
    expect(hellos()).toHaveLength(3)
  })

  it("resets a frame that never loads 10 seconds after insertion and after each reset", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    vi.advanceTimersByTime(9999)
    expect(host.reset).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(host.reset).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(10_000)
    expect(host.reset).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(10_000)
    expect(host.unavailable).toHaveBeenCalledTimes(1)
    expect(hellos()).toHaveLength(0)
    expect(vi.getTimerCount()).toBe(0)
  })

  it("gives a load within 10 seconds its own 2 seconds for aiw:ready", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    vi.advanceTimersByTime(9500)
    bridge.load()
    vi.advanceTimersByTime(1999)
    expect(host.reset).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(host.reset).toHaveBeenCalledTimes(1)
  })

  it("keeps counting failed resets after an accepted aiw:ready", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    for (let load = 0; load < 2; load += 1) {
      bridge.load()
      vi.advanceTimersByTime(2000)
    }
    bridge.load()
    bridge.receive(from({ type: "aiw:ready", nonce: lastHello() }))
    vi.advanceTimersByTime(2000)
    expect(host.unavailable).not.toHaveBeenCalled()
    // A navigation then lands on a page without the bridge: the third failure.
    bridge.load()
    vi.advanceTimersByTime(2000)
    expect(host.reset).toHaveBeenCalledTimes(2)
    expect(host.unavailable).toHaveBeenCalledTimes(1)
  })

  it("shows unavailable after two resets for a source that answers and then navigates away", () => {
    const bridge = createSourceFrameBridge()
    bridge.attach(asHost(host))
    // Each load of the source answers the challenge, then runs
    // setTimeout(() => location.href = "https://x.example/", 200): that page
    // loads in the frame and never answers.
    const sourceLoads = () => {
      bridge.load()
      bridge.receive(from({ type: "aiw:ready", nonce: lastHello() }))
      setTimeout(() => bridge.load(), 200)
    }
    host.reset.mockImplementation(() => setTimeout(sourceLoads, 50))
    sourceLoads()
    vi.advanceTimersByTime(60_000)
    expect(host.reset).toHaveBeenCalledTimes(2)
    expect(host.unavailable).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)
  })

  it("counts nothing when the browser cancels the navigation and the source keeps answering", () => {
    // WebKit cancels a blocked frame navigation: no new load, the bridge stays ready.
    const bridge = readyBridge()
    vi.advanceTimersByTime(60_000)
    bridge.receive(from({ type: "aiw:selection", nonce: lastHello(), quote: "West", rect, ...lines }))
    expect(host.selection).toHaveBeenLastCalledWith({ quote: "West", rect, firstLine, lastLine })
    expect(host.reset).not.toHaveBeenCalled()
    expect(host.unavailable).not.toHaveBeenCalled()
  })

  it("keeps the nonce and the absolute deadline when the host changes", () => {
    const bridge = createSourceFrameBridge()
    let detach = bridge.attach(asHost(host))
    bridge.load()
    const nonce = lastHello()
    // A new host every 500 ms, as a parent with new callbacks on each render.
    for (let step = 0; step < 3; step += 1) {
      vi.advanceTimersByTime(500)
      detach()
      detach = bridge.attach(asHost({ ...host }))
    }
    expect(new Set(hellos().map((hello) => hello.nonce))).toEqual(new Set([nonce]))
    vi.advanceTimersByTime(499)
    expect(host.reset).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(host.reset).toHaveBeenCalledTimes(1)
  })

  it("accepts aiw:ready for the same nonce after a detach and leaves no timer while detached", () => {
    const bridge = createSourceFrameBridge()
    const detach = bridge.attach(asHost(host))
    bridge.load()
    const nonce = lastHello()
    detach()
    expect(vi.getTimerCount()).toBe(0)
    bridge.attach(asHost(host))
    bridge.receive(from({ type: "aiw:ready", nonce }))
    expect(themes()).toEqual(["light"])
    vi.advanceTimersByTime(5000)
    expect(host.reset).not.toHaveBeenCalled()
  })

  it("sends the current theme when a ready frame attaches again after a theme change", () => {
    const bridge = createSourceFrameBridge()
    const detach = bridge.attach(asHost(host))
    bridge.load()
    bridge.receive(from({ type: "aiw:ready", nonce: lastHello() }))
    detach()
    host.theme.mockReturnValue("dark")
    bridge.themeChanged()
    const again = bridge.attach(asHost(host))
    expect(themes()).toEqual(["light", "dark"])
    again()
    bridge.attach(asHost(host))
    expect(themes()).toEqual(["light", "dark"])
  })

  it("drops messages over 30 per second", () => {
    const bridge = readyBridge()
    const nonce = lastHello()
    // aiw:ready was the first message of this second.
    for (let index = 0; index < 40; index += 1) {
      bridge.receive(from({ type: "aiw:selection", nonce, quote: `q${index}`, rect, ...lines }))
    }
    const quotes = () => host.selection.mock.calls.flatMap(([selection]) => (selection ? [selection.quote] : []))
    expect(quotes()).toHaveLength(29)
    vi.advanceTimersByTime(1000)
    bridge.receive(from({ type: "aiw:selection", nonce, quote: "later", rect, ...lines }))
    expect(quotes().at(-1)).toBe("later")
  })

  it("passes at most 12 errors per load, as kinds and counts", () => {
    const bridge = readyBridge()
    for (let index = 0; index < 13; index += 1) {
      bridge.receive(from({ type: "aiw:error", nonce: lastHello(), kind: "runtime" }))
    }
    expect(host.error).toHaveBeenCalledTimes(12)
    expect(host.error).toHaveBeenLastCalledWith("runtime", 12)

    vi.advanceTimersByTime(1000)
    bridge.load()
    bridge.receive(from({ type: "aiw:ready", nonce: lastHello() }))
    bridge.receive(from({ type: "aiw:error", nonce: lastHello(), kind: "blank" }))
    expect(host.error).toHaveBeenLastCalledWith("blank", 1)
  })

  it("sends a theme change once and removes the toolbar", () => {
    const bridge = readyBridge()
    host.selection.mockClear()
    host.theme.mockReturnValue("dark")
    bridge.themeChanged()
    bridge.themeChanged()
    expect(themes()).toEqual(["light", "dark"])
    expect(host.selection).toHaveBeenCalledTimes(1)
    expect(host.selection).toHaveBeenCalledWith(null)
  })
})
