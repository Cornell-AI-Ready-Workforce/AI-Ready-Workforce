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

// jsdom 31 runs animation frames from one internal interval that it creates
// through the global setInterval. When a file with fake timers ends with that
// interval pending, jsdom keeps the dead handle and never runs another frame in
// the shared worker; Base UI popups, which open in a frame, then never open.
// Node's own timers are out of the fake clock's reach.
const frames = new Map<number, ReturnType<typeof realSetTimeout>>()
let lastFrame = 0
globalThis.requestAnimationFrame = window.requestAnimationFrame = (callback) => {
  const handle = ++lastFrame
  frames.set(handle, realSetTimeout(() => {
    frames.delete(handle)
    callback(performance.now())
  }, 1000 / 60))
  return handle
}
globalThis.cancelAnimationFrame = window.cancelAnimationFrame = (handle) => {
  realClearTimeout(frames.get(handle))
  frames.delete(handle)
}
afterAll(() => {
  for (const timer of frames.values()) realClearTimeout(timer)
  frames.clear()
})

// jsdom does not provide Element.getAnimations — needed by @base-ui/react scroll-area
if (!Element.prototype.getAnimations) {
  Element.prototype.getAnimations = () => []
}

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

// jsdom's matchMedia is undefined; default to prefers-reduced-motion=true so
// number-tween hooks settle synchronously inside tests.
if (typeof window !== "undefined" && !window.matchMedia) {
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
