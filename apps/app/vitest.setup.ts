import "@testing-library/jest-dom/vitest"
import { cleanup } from "@testing-library/react"
import { clearTimeout as realClearTimeout, setTimeout as realSetTimeout } from "node:timers"
import { afterAll, afterEach, vi } from "vitest"

// Files share a worker without isolation. Testing Library registers its own
// cleanup only when its module first loads, so register it for every file.
afterEach(() => {
  cleanup()
})

// The jsdom document outlives each file; reset the state tests change.
const url = window.location.href
afterAll(() => {
  localStorage.clear()
  sessionStorage.clear()
  for (const cookie of document.cookie.split(";")) {
    const name = cookie.split("=")[0].trim()
    if (name) document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`
  }
  for (const { name } of [...document.documentElement.attributes]) document.documentElement.removeAttribute(name)
  // react-dom remembers each hoisted <style precedence> per document and never
  // inserts it again, so those stay for the next file.
  document.head.replaceChildren(...document.head.querySelectorAll("style[data-precedence]"))
  document.body.replaceChildren()
  document.title = ""
  window.history.replaceState(null, "", url)
})

// Page-unit tests invoke Server Components without Next's request async store.
// Production builds exercise the real connection() boundary; unit tests only
// need the request-time marker to resolve before testing page behavior.
vi.mock("next/server", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next/server")>()
  return {
    ...actual,
    connection: vi.fn(async () => undefined),
  }
})

// jsdom does not provide ResizeObserver — needed by react-resizable-panels
globalThis.ResizeObserver ??= class ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
} as unknown as typeof globalThis.ResizeObserver

// jsdom 31 runs animation frames from one internal timer that it creates
// through the global setTimeout. When a file with fake timers ends with that
// timer pending, jsdom keeps the dead handle and never runs another frame in
// the shared worker; Base UI popups, which open in a frame, then never open.
// Node's own timers are out of the fake clock's reach.
const frames = new Map<number, ReturnType<typeof realSetTimeout>>()
globalThis.requestAnimationFrame = window.requestAnimationFrame = (callback) => {
  const timer = realSetTimeout(() => {
    frames.delete(handle)
    callback(performance.now())
  }, 1000 / 60)
  // Base UI keeps its last handle across files and cancels it later. A count that
  // restarts per file would let it cancel a live frame, so use the timer's own id.
  const handle = Number(timer)
  frames.set(handle, timer)
  return handle
}
globalThis.cancelAnimationFrame = window.cancelAnimationFrame = (handle) => {
  realClearTimeout(frames.get(handle))
  frames.delete(handle)
}
// Iframes keep jsdom's own frames but share the page's timer, so each file starts
// with a new scheduler in case the last one left that timer on a fake clock.
type FrameScheduler = { constructor: new (root: unknown) => FrameScheduler }
const { window: jsdomWindow } = (globalThis as unknown as {
  jsdom: { window: { _document: unknown; _renderingScheduler: FrameScheduler } }
}).jsdom
afterAll(() => {
  for (const timer of frames.values()) realClearTimeout(timer)
  frames.clear()
  jsdomWindow._renderingScheduler = new jsdomWindow._renderingScheduler.constructor(jsdomWindow._document)
})

// jsdom does not implement canvas rendering and logs a "Not implemented" error
// for every getContext call — the scoring-wait ThinkingOrb asks for a 2d
// context. Return the same null jsdom would, quietly; the orb then skips
// drawing, exactly as it does during SSR.
HTMLCanvasElement.prototype.getContext = () => null

// jsdom does not implement scrollIntoView — the cowork workspace scrolls
// progress and proposal links to their conversation targets.
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {}
}

// jsdom's matchMedia reports no reduced motion; default to
// prefers-reduced-motion=true so number-tween hooks settle synchronously
// inside tests and nothing calls Element.animate, which jsdom does not have.
if (typeof window !== "undefined") {
  window.matchMedia = (query: string) =>
    ({
      matches: query.includes("prefers-reduced-motion"),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList
}
