import { parse } from "acorn"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, describe, expect, it } from "vitest"

import { UnsupportedBrowserNotice } from "@/components/unsupported-browser-notice"

// Owner lock L319: the exact line an unsupported browser shows.
const MESSAGE =
  "Your browser is too old for the study. Please use the latest version of Chrome, Edge, Firefox, or Safari, and try again."

interface Engine {
  cssSupports: boolean
  cssTrig: boolean
  lookbehind: boolean
  translate: boolean
}

// First version with each probed feature (MDN browser-compat-data).
const FIRST_VERSION = {
  Chrome: { cssTrig: 111, lookbehind: 62, translate: 19 },
  Firefox: { cssTrig: 108, lookbehind: 78, translate: 111 },
  Safari: { cssTrig: 15.4, lookbehind: 16.4, translate: 6 },
}

function engineAt(browser: keyof typeof FIRST_VERSION, version: number): Engine {
  const first = FIRST_VERSION[browser]
  return {
    cssSupports: true,
    cssTrig: version >= first.cssTrig,
    lookbehind: version >= first.lookbehind,
    translate: version >= first.translate,
  }
}

function legacyRegExp(pattern: string, flags?: string): RegExp {
  if (pattern.includes("(?<=")) throw new SyntaxError("Invalid regular expression: invalid group")
  return new RegExp(pattern, flags)
}

// Answers only the exact trigonometric query, so a typo in the script fails.
function cssFor(engine: Engine) {
  if (!engine.cssSupports) return undefined
  return {
    supports: (property: string, value: string) =>
      engine.cssTrig && property === "width" && value === "calc(1px * sin(0))",
  }
}

// Server-render the notice into <body> with no app stylesheet, then run its
// inline script the way the browser does during parsing, with the engine's
// missing features removed.
function loadPage(engine: Engine) {
  document.body.innerHTML = renderToStaticMarkup(<UnsupportedBrowserNotice />)
  const notice = document.getElementById("aiw-unsupported-browser")!
  const script = document.querySelector("script")!.textContent!
  const before = document.documentElement.outerHTML
  const translate = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "translate")!
  if (!engine.translate) Reflect.deleteProperty(HTMLElement.prototype, "translate")
  try {
    Function("CSS", "RegExp", script)(cssFor(engine), engine.lookbehind ? RegExp : legacyRegExp)
  } finally {
    Object.defineProperty(HTMLElement.prototype, "translate", translate)
  }
  return { notice, script, before }
}

function appendStudyPage(): HTMLElement {
  const main = document.createElement("main")
  main.textContent = "Study page"
  document.body.append(main)
  return main
}

afterEach(() => {
  // react-dom never inserts a hoisted <style precedence> twice; keep it for later files.
  document.head.replaceChildren(...document.head.querySelectorAll("style[data-precedence]"))
  document.body.innerHTML = ""
  document.documentElement.classList.remove("dark")
})

describe("unsupported browser notice", () => {
  it.each([
    ["Chrome 111", engineAt("Chrome", 111)],
  ])("leaves the server-rendered page unchanged on %s, the Next.js minimum", (_name, engine) => {
    const { notice, before } = loadPage(engine)

    expect(document.documentElement.outerHTML).toBe(before)
    expect(getComputedStyle(notice).display).toBe("none")
    expect(getComputedStyle(appendStudyPage()).display).not.toBe("none")
  })

  it.each([
    ["Chrome 110", engineAt("Chrome", 110)],
    ["Firefox 110", engineAt("Firefox", 110)],
    ["Safari 16.3", engineAt("Safari", 16.3)],
    ["an engine without CSS.supports", { ...engineAt("Chrome", 111), cssSupports: false }],
  ])("shows only the message on %s", (_name, engine) => {
    const { notice } = loadPage(engine)
    // The study page streams in after the script has run.
    const main = appendStudyPage()
    const heading = notice.querySelector("h1")!.textContent
    const body = notice.querySelector("p")!.textContent

    expect(getComputedStyle(notice).display).not.toBe("none")
    expect(`${heading} ${body}`).toBe(MESSAGE)
    expect(getComputedStyle(main).display).toBe("none")
  })

  it("is ES5 so an old browser can parse it", () => {
    const { script } = loadPage(engineAt("Chrome", 111))
    expect(() => parse(script, { ecmaVersion: 5, sourceType: "script" })).not.toThrow()
  })
})
