import { readFileSync } from "node:fs"

import { describe, expect, it } from "vitest"

import {
  createDeckDraft,
  type DeckDraft,
  type DeckOp,
  deleteIfEmpty,
  draftElement,
  draftOps,
  FONT_FIELDS,
  inlineHtml,
  insertSiblingAfter,
  rebaseDraft,
  setFont,
  toggleMark,
  touchDraft,
  validateDraft,
} from "@/components/candidate/cowork/deck-editor"
import { readFontStyle, sanitizeDeck } from "@/components/candidate/cowork/deck-sanitize"
import { DECK_TEXT_ELEMENTS, flattenDeckText } from "@/components/candidate/cowork/deck-selection"
import { appPath } from "@/__tests__/test-paths"

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")

function openDraft(source = SAMPLE): DeckDraft {
  return createDeckDraft(sanitizeDeck(source)!, source)
}

function byId(root: Element, id: string): Element | null {
  return Array.from(root.querySelectorAll("[data-id]")).find((node) => node.getAttribute("data-id") === id) ?? null
}

// The API's apply_ops (apps/api/app/core/deck_html_operations.py) on a DOM copy:
// ops apply in order and each refusal throws. It stays apart from the
// editor's rebaseDraft on purpose: that one skips what it cannot apply.
function applyOps(saved: Element, ops: DeckOp[]): Element {
  const root = saved.cloneNode(true) as Element
  const used = new Set(Array.from(root.querySelectorAll("[data-id]"), (node) => node.getAttribute("data-id")))
  for (const op of ops) {
    const targetId = op.kind === "insert_sibling" ? op.after_id : op.id
    const target = byId(root, targetId)
    if (!target) throw new Error(`missing_target ${targetId}`)
    if (op.kind === "set_text") {
      if (flattenDeckText(target) !== op.expected_text) throw new Error(`expected_text ${targetId}`)
      target.innerHTML = op.html
    } else if (op.kind === "set_font") {
      const fonts = readFontStyle(target)
      for (const [field, property] of Object.entries(FONT_FIELDS)) {
        if (!(field in op)) continue
        const token = op[field as keyof typeof FONT_FIELDS]
        if (token === null || token === undefined) fonts.delete(property)
        else fonts.set(property, token)
      }
      if (fonts.size === 0) target.removeAttribute("style")
      else target.setAttribute("style", [...fonts].map(([property, token]) => `${property}:var(${token})`).join(";"))
    } else if (op.kind === "insert_sibling") {
      if (!["li", "p"].includes(target.localName)) throw new Error(`sibling_target ${targetId}`)
      if (used.has(op.new_id)) throw new Error(`duplicate_id ${op.new_id}`)
      const added = root.ownerDocument.createElement(target.localName)
      added.setAttribute("data-id", op.new_id)
      added.innerHTML = op.html
      target.after(added)
      used.add(op.new_id)
    } else {
      if (!["li", "p"].includes(target.localName)) throw new Error(`sibling_target ${targetId}`)
      const items = Array.from(target.parentElement!.children).filter((child) => child.localName === "li")
      if (target.localName === "li" && items.length === 1) throw new Error(`last_list_item ${targetId}`)
      target.remove()
    }
  }
  return root
}

// What a saved deck shows: each id'd element in document order, under its
// parent, with its fonts and its inline markup.
function shape(main: Element): string[] {
  return Array.from(main.querySelectorAll("[data-id]"), (element) => {
    const fonts = [...readFontStyle(element)].map((entry) => entry.join("=")).sort().join(",")
    const html = element.matches(DECK_TEXT_ELEMENTS) ? inlineHtml(element) : ""
    return `${element.parentElement!.localName}>${element.localName}#${element.getAttribute("data-id")} {${fonts}} ${html}`
  })
}

function caret(element: Element, at: "start" | "end"): Range {
  const range = element.ownerDocument.createRange()
  range.setStart(element, at === "start" ? 0 : element.childNodes.length)
  return range
}

function enter(draft: DeckDraft, id: string, at: "start" | "end"): string {
  const element = draftElement(draft, id)!
  const slide = Number(element.closest("section")!.getAttribute("data-slide"))
  return insertSiblingAfter(draft, element, slide, caret(element, at))!.getAttribute("data-id")!
}

function type(draft: DeckDraft, id: string, text: string) {
  draftElement(draft, id)!.append(text)
  touchDraft(draft)
}

// Empties the element and presses Backspace in it.
function remove(draft: DeckDraft, id: string) {
  const element = draftElement(draft, id)!
  element.replaceChildren()
  touchDraft(draft)
  deleteIfEmpty(draft, element)
  expect(element.isConnected).toBe(false)
}

describe("deck ops replayed as the API applies them", () => {
  it.each([
    ...[
      { place: "a paragraph after a heading", id: "s1-sub" },
      { place: "a paragraph after a table", id: "s4-note" },
      { place: "a list's first item", id: "s3-b1" },
    ].map(({ place, id }) => ({
      name: `Enter at the start of ${place}, then the emptied original deleted`,
      edit: (draft: DeckDraft) => {
        enter(draft, id, "start")
        remove(draft, id)
      },
    })),
    {
      name: "two Enters at the end of one item: the newer item comes first",
      edit: (draft: DeckDraft) => {
        type(draft, enter(draft, "s3-b1", "end"), "first")
        type(draft, enter(draft, "s3-b1", "end"), "second")
      },
    },
    {
      name: "a new item after a new item, with the one between deleted",
      edit: (draft: DeckDraft) => {
        const between = enter(draft, "s3-b2", "end")
        type(draft, between, "x")
        type(draft, enter(draft, between, "end"), "y")
        remove(draft, between)
      },
    },
    {
      name: "every saved item of a list replaced by a new one",
      edit: (draft: DeckDraft) => {
        for (const id of ["s2-b1", "s2-b2", "s2-b3"]) remove(draft, id)
        enter(draft, "s2-b4", "start")
        remove(draft, "s2-b4")
      },
    },
    {
      name: "text, font, insert and delete edits on several slides",
      edit: (draft: DeckDraft) => {
        type(draft, "s2-b1", " and Q4")
        setFont(draft, draftElement(draft, "s6-b1")!, "family", "--deck-font-serif")
        type(draft, enter(draft, "s5-m3", "end"), "Agency cover for payroll")
        remove(draft, "s5-r3")
      },
    },
  ])("$name", ({ edit }) => {
    const draft = openDraft()
    edit(draft)

    expect(validateDraft(draft)).toBeNull()
    expect(shape(applyOps(draft.savedMain, draftOps(draft)))).toEqual(shape(draft.main))
  })

  it("inserts a moved paragraph after its deleted original, before deleting the original", () => {
    const draft = openDraft()
    const added = enter(draft, "s1-sub", "start")
    remove(draft, "s1-sub")

    expect(draftOps(draft)).toEqual([
      { kind: "insert_sibling", after_id: "s1-sub", new_id: added, html: "HR and Finance leadership review" },
      { kind: "delete_element", id: "s1-sub" },
    ])
  })

  it("refuses to save an element no insert can place", () => {
    const draft = openDraft()
    const stray = draft.main.ownerDocument.createElement("p")
    stray.setAttribute("data-id", "s1-e1")
    stray.textContent = "Before the title"
    draftElement(draft, "s1-title")!.before(stray)
    touchDraft(draft)

    expect(validateDraft(draft)).toBe("insert_anchor")
  })
})

describe("Bold and Italic off a part of a mark", () => {
  function select(node: Node, start: number, end: number): Range {
    const range = node.ownerDocument!.createRange()
    range.setStart(node, start)
    range.setEnd(node, end)
    return range
  }

  it("takes Bold off the selected text only", () => {
    const draft = openDraft()
    const element = draftElement(draft, "s3-b1")!
    const strong = element.querySelector("strong")!

    toggleMark(draft, element, select(strong.firstChild!, 1, 2), "strong")

    expect(inlineHtml(element)).toBe("Net change: <strong>+</strong>2<strong>1</strong> FTE since 30 June (58 hires, 37 exits)")
  })

  it("takes Italic off the selected text only", () => {
    const draft = openDraft()
    const element = draftElement(draft, "s5-r2")!
    const em = element.querySelector("em")!

    toggleMark(draft, element, select(em.firstChild!, 0, 3), "em")

    expect(inlineHtml(element)).toBe("Dispatch turnover is 4.1% a quarter, twi<em>ce</em> the company rate")
  })

  it("keeps a mark inside the bold text on both sides of the selection", () => {
    const draft = openDraft()
    const element = draftElement(draft, "s3-b2")!
    element.innerHTML = "<strong>Alpha <em>Beta</em> Gamma</strong>"
    const beta = element.querySelector("em")!.firstChild!

    toggleMark(draft, element, select(beta, 2, 4), "strong")

    expect(inlineHtml(element)).toBe("<strong>Alpha <em>Be</em></strong><em>ta</em><strong> Gamma</strong>")
  })
})

describe("Return to editor's rebase", () => {
  it("keeps the candidate's new item when the newer deck took its id", () => {
    const draft = openDraft()
    const added = enter(draft, "s3-b4", "end")
    type(draft, added, "Agency staff: 40 from November")
    const latestSource = SAMPLE.replace(
      '<li data-id="s3-b4">',
      `<li data-id="${added}">Assistant item</li><li data-id="s3-b4">`,
    )

    const { draft: rebased, parallel } = rebaseDraft(draft, sanitizeDeck(latestSource)!, latestSource)

    expect(parallel).toEqual([])
    expect(validateDraft(rebased)).toBeNull()
    expect(Array.from(byId(rebased.main, "s3-b4")!.parentElement!.children, (item) => item.textContent)).toEqual([
      "Net change: +21 FTE since 30 June (58 hires, 37 exits)",
      "Backfills: 6 roles open longer than 60 days",
      "Voluntary turnover: 2.9% for the quarter, against a 3.0% target",
      "Assistant item",
      "Contractors: 84 FTE, down 12 from Q2",
      "Agency staff: 40 from November",
    ])
    expect(shape(applyOps(rebased.savedMain, draftOps(rebased)))).toEqual(shape(rebased.main))
  })
})
