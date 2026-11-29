import { readFileSync } from "node:fs"

import { afterEach, describe, expect, it, vi } from "vitest"

import { DECK_TEMPLATE_CSS, sanitizeDeck } from "@/components/candidate/cowork/deck-sanitize"
import {
  deckRange,
  flattenDeckText,
  gotoDeckSlide,
  highlightDeckElement,
  readDeckSelection,
} from "@/components/candidate/cowork/deck-selection"
import { appPath } from "@/__tests__/test-paths"

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")
const SAMPLE_TEXT = JSON.parse(readFileSync(appPath("__tests__/fixtures/deck_v1/sample.deck_text_v1.json"), "utf8"))

afterEach(() => {
  document.body.replaceChildren()
})

function mount(html: string): ShadowRoot {
  const host = document.createElement("div")
  document.body.append(host)
  const root = host.attachShadow({ mode: "open" })
  root.append(document.importNode(sanitizeDeck(html)!.body, true))
  return root
}

function smallDeck(slide: string): string {
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><title>T</title><style>${DECK_TEMPLATE_CSS}</style></head><body><main data-deck><section data-slide="1" data-id="s1">${slide}</section></main></body></html>`
}

const TEXT_ELEMENTS = "h1, h2, h3, p, li, td, th, figcaption"

// deck_text_v1 derived from the mounted deck with this module's flattening.
function deckText(root: ShadowRoot, title: string) {
  return {
    version: "deck_text_v1",
    title,
    slides: Array.from(root.querySelectorAll("main[data-deck] > section[data-slide]"), (section) => {
      const heading = section.querySelector("h1, h2, h3")
      const notes = section.querySelector("aside[data-notes]")
      return {
        number: Number(section.getAttribute("data-slide")),
        id: section.getAttribute("data-id"),
        layout: section.getAttribute("data-layout"),
        title: heading ? flattenDeckText(heading) : null,
        elements: Array.from(section.querySelectorAll(TEXT_ELEMENTS), (element) => ({
          id: element.getAttribute("data-id"),
          tag: element.localName,
          text: flattenDeckText(element),
        })),
        notes: notes ? flattenDeckText(notes) : null,
      }
    }),
  }
}

function element(root: ShadowRoot, id: string): Element {
  return root.querySelector(`[data-id="${id}"]`)!
}

// jsdom keeps no selection inside a shadow root, so the browser's
// getComposedRanges answer is stood in for.
function selectionOf(range: AbstractRange): Selection {
  return {
    rangeCount: 1,
    getComposedRanges: vi.fn(() => [range]),
    getRangeAt: vi.fn(),
  } as unknown as Selection
}

function rangeIn(root: ShadowRoot, start: [Node, number], end: [Node, number]): StaticRange {
  return new StaticRange({ startContainer: start[0], startOffset: start[1], endContainer: end[0], endOffset: end[1] })
}

describe("deck flattening", () => {
  it("keeps the fixtures byte-identical to the API copies", () => {
    for (const name of ["sample.html", "template.html", "sample.deck_text_v1.json"]) {
      expect(readFileSync(appPath(`__tests__/fixtures/deck_v1/${name}`)), name)
        .toEqual(readFileSync(appPath(`../api/fixtures/deck_v1/${name}`)))
    }
  })

  it("derives the API's deck_text_v1 for every text element of the sample", () => {
    const title = new DOMParser().parseFromString(SAMPLE, "text/html").title

    expect(deckText(mount(SAMPLE), title)).toEqual(SAMPLE_TEXT)
  })

  it("reads a br as a newline and keeps whitespace as written", () => {
    const root = mount(smallDeck('<p data-id="p">One<br>Two  <em> three </em></p>'))

    expect(flattenDeckText(element(root, "p"))).toBe("One\nTwo   three ")
  })
})

describe("readDeckSelection", () => {
  it("answers one element id, its slide and UTF-16 offsets across inline marks", () => {
    const root = mount(SAMPLE)
    const bullet = element(root, "s3-b1")
    const [lead, strong, tail] = Array.from(bullet.childNodes)
    const selection = selectionOf(rangeIn(root, [lead, 5], [tail, 4]))

    expect(readDeckSelection(root, selection)).toEqual({
      elementId: "s3-b1",
      slide: 3,
      startUtf16: 5,
      endUtf16: 19,
      quote: "hange: +21 FTE",
    })
    expect(strong.textContent).toBe("+21")
    expect(selection.getComposedRanges).toHaveBeenCalledWith({ shadowRoots: [root] })
  })

  it("counts a br and an astral character in UTF-16 units", () => {
    const root = mount(smallDeck('<p data-id="p">One<br>Hi 😀 plan</p>'))
    const paragraph = element(root, "p")
    const after = paragraph.childNodes[2]

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [paragraph.firstChild!, 1], [after, 5])))).toMatchObject({
      startUtf16: 1,
      endUtf16: 9,
      quote: "ne\nHi 😀",
    })
  })

  it("answers null for a selection across two elements", () => {
    const root = mount(SAMPLE)
    const first = element(root, "s3-b1").firstChild!
    const second = element(root, "s3-b2").firstChild!

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [first, 2], [second, 4])))).toBeNull()
  })

  it("answers null for a selection outside a text element", () => {
    const root = mount(SAMPLE)
    const list = element(root, "s2-b1").parentElement!

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [list, 0], [list, 1])))).toBeNull()
  })

  it("keeps a triple-click that runs on to the next element's start to the element it selects", () => {
    const root = mount(SAMPLE)
    const bullet = element(root, "s3-b2")

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [bullet.firstChild!, 0], [element(root, "s3-b3"), 0])))).toEqual({
      elementId: "s3-b2",
      slide: 3,
      startUtf16: 0,
      endUtf16: 43,
      quote: "Backfills: 6 roles open longer than 60 days",
    })
  })

  it("answers null for a whitespace-only selection and for a range outside the shadow root", () => {
    const root = mount(smallDeck('<p data-id="p">A  B</p>'))
    const text = element(root, "p").firstChild!
    const outside = document.createElement("p")
    outside.textContent = "Outside"
    document.body.append(outside)

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [text, 1], [text, 3])))).toBeNull()
    expect(deckRange(root, selectionOf(rangeIn(root, [outside.firstChild!, 0], [outside.firstChild!, 3])))).toBeNull()
    expect(readDeckSelection(root, null)).toBeNull()
  })
})

describe("the draft rule", () => {
  it("reads a selection inside the element being edited, as the draft holds it", () => {
    const root = mount(SAMPLE)
    const bullet = element(root, "s3-b2")
    bullet.setAttribute("contenteditable", "true")
    ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
    const tail = bullet.lastChild!

    expect(readDeckSelection(root, selectionOf(rangeIn(root, [tail, 24], [tail, 31])))).toEqual({
      elementId: "s3-b2",
      slide: 3,
      startUtf16: 36,
      endUtf16: 43,
      quote: "90 days",
    })
  })
})

describe("deck navigation", () => {
  it("shows one slide", () => {
    const root = mount(SAMPLE)

    gotoDeckSlide(root, 3)
    expect(Array.from(root.querySelectorAll("[data-deck-current]"), (section) => section.getAttribute("data-id"))).toEqual(["s3"])
    gotoDeckSlide(root, 5)
    expect(Array.from(root.querySelectorAll("[data-deck-current]"), (section) => section.getAttribute("data-id"))).toEqual(["s5"])
  })

  it("marks one element and answers its slide, and clears the mark", () => {
    const root = mount(SAMPLE)

    expect(highlightDeckElement(root, "s5-r2")).toBe(5)
    expect(Array.from(root.querySelectorAll("[data-deck-highlight]"), (marked) => marked.getAttribute("data-id"))).toEqual(["s5-r2"])
    expect(highlightDeckElement(root, "s4-r1c1")).toBe(4)
    expect(Array.from(root.querySelectorAll("[data-deck-highlight]"), (marked) => marked.getAttribute("data-id"))).toEqual(["s4-r1c1"])
    expect(highlightDeckElement(root, null)).toBeNull()
    expect(root.querySelector("[data-deck-highlight]")).toBeNull()
  })
})
