// Return to editor for the output_html_v1 editor: the draft's ops replayed,
// as the server applies them, on a newer saved file, as the deck editor does
// (deck-editor.ts rebaseDraft). Plain DOM, no React.

import { flattenDeckText } from "@/components/candidate/cowork/deck-selection"

import { OUTPUT_TEXT_ELEMENTS, type OutputDocument } from "./output-document"
import {
  bodyRowOf,
  byId,
  canAddSibling,
  canDeleteRow,
  createOutputDraft,
  newOutputId,
  outputElement,
  type OutputOp,
  outputOps,
  type OutputDraft,
} from "./output-editor"

/**
 * An element both sides changed (the draft keeps the candidate's version), or
 * a change with no place in the newer file (kept outside the draft until
 * Cancel). key is the row's own identity: an element id can come back.
 */
export type OutputParallelEdit = { key: string; id: string; slide: number | null; mine: string | null; latest: string | null }

export type RebasedOutput = { draft: OutputDraft; parallel: OutputParallelEdit[]; unresolved: OutputParallelEdit[] }

function slideOf(element: Element | null): number | null {
  const slide = element?.closest("section[data-slide]")?.getAttribute("data-slide")
  return slide ? Number(slide) : null
}

function sameSaved(before: Element | null, after: Element | null): boolean {
  return Boolean(before && after && before.innerHTML === after.innerHTML && before.getAttribute("style") === after.getAttribute("style"))
}

function lastOfKind(target: Element): boolean {
  if (target.localName === "li") return Array.from(target.parentElement?.children ?? []).filter((child) => child.localName === "li").length <= 1
  return target.localName === "tr" && !canDeleteRow(target)
}

// The op still applies, as the server applies it (output_html_operations.py
// _apply), to the element it names in the newer file, whose kind may have
// changed there: a paragraph the Assistant made a heading takes no delete.
function applies(op: OutputOp, target: Element, mine: Element | null): boolean {
  if (op.kind === "set_text" || op.kind === "set_font") return target.matches(OUTPUT_TEXT_ELEMENTS)
  if (op.kind === "delete_element" || op.kind === "insert_sibling") return canAddSibling(target) && (!mine || mine.localName === target.localName)
  if (bodyRowOf(target) !== target) return false
  if (op.kind === "delete_row" || !mine) return true
  // A new row has one cell per column of the newer table, each the tag of the cell above it.
  const columns = Math.max(...Array.from(target.closest("table")!.querySelectorAll("tr"), (row) => row.children.length))
  return mine.children.length === columns &&
    Array.from(mine.children).every((cell, index) => cell.localName === (target.children[index]?.localName ?? "td"))
}

const FONT_PROPERTIES = { family: "font-family", size: "font-size", weight: "font-weight" } as const

/**
 * Return to editor: the newer file becomes the new draft's saved file and the
 * draft's ops are replayed on it. set_text takes the candidate's text; set_font
 * only the fields it names. An element the newer file changed too keeps the
 * candidate's version and is reported. A new element whose id the newer file
 * took gets the next free one. A change whose element or anchor is gone or no
 * longer takes it, or a delete of the last item or row, is left out of the
 * draft and reported as unresolved.
 */
export function rebaseOutputDraft(
  draft: OutputDraft,
  latest: OutputDocument,
  source: string,
  reserved: ReadonlySet<string> = new Set(),
): RebasedOutput {
  const next = createOutputDraft(latest, source)
  const parallel = new Map<string, OutputParallelEdit>()
  const unresolved = new Map<string, OutputParallelEdit>()
  const renamed = new Map<string, string>()
  const report = (into: Map<string, OutputParallelEdit>, id: string, mine: Element | null, after: Element | null) => {
    if (parallel.has(id) || unresolved.has(id)) return
    into.set(id, {
      key: crypto.randomUUID(),
      id,
      slide: slideOf(mine ?? after ?? byId(draft.savedMain, id)),
      mine: mine ? flattenDeckText(mine) : null,
      latest: after ? flattenDeckText(after) : null,
    })
  }
  // A new element never takes the id of a change kept outside the draft, or
  // one given out earlier in this replay: a row's cells are named before the
  // row reaches the draft.
  const given = new Set<string>()
  const fresh = (id: string) => {
    const taken = new Set([...reserved, ...unresolved.keys(), ...given])
    const free = !byId(next.main, id) && !byId(next.savedMain, id) && !taken.has(id) ? id : newOutputId(next, taken)
    if (free !== id) renamed.set(id, free)
    given.add(free)
    return free
  }
  for (const op of outputOps(draft)) {
    if (op.kind === "insert_sibling" || op.kind === "insert_row") {
      const mine = outputElement(draft, op.id)!
      const anchorId = renamed.get(op.after_id) ?? op.after_id
      const anchor = byId(next.main, anchorId)
      if (!anchor || !applies(op, anchor, mine)) {
        report(unresolved, op.id, mine, null)
        continue
      }
      const copy = mine.cloneNode(true) as Element
      // A cell of the copy can be the one being edited; the rebased draft edits nothing.
      for (const node of [copy, ...copy.querySelectorAll("*")]) {
        node.removeAttribute("contenteditable")
        node.removeAttribute("spellcheck")
      }
      copy.setAttribute("data-id", fresh(op.id))
      for (const cell of copy.querySelectorAll("[data-id]")) cell.setAttribute("data-id", fresh(cell.getAttribute("data-id")!))
      anchor.after(copy)
      next.inserted = [...next.inserted, { id: copy.getAttribute("data-id")!, after: anchorId }]
      continue
    }
    const before = byId(draft.savedMain, op.id)
    const target = byId(next.main, op.id)
    const mine = op.kind === "delete_element" || op.kind === "delete_row" ? null : outputElement(draft, op.id)
    // Deleted on both sides is no conflict.
    if (!target && !mine) continue
    if (!target || !applies(op, target, mine) || (!mine && lastOfKind(target))) {
      report(unresolved, op.id, mine, target)
      continue
    }
    if (!sameSaved(before, byId(next.savedMain, op.id))) report(parallel, op.id, mine, target)
    if (op.kind === "delete_element" || op.kind === "delete_row") {
      target.remove()
    } else if (op.kind === "set_text") {
      target.replaceChildren(...Array.from(mine!.cloneNode(true).childNodes))
    } else if (op.kind === "set_font" && target instanceof HTMLElement) {
      for (const [field, property] of Object.entries(FONT_PROPERTIES) as Array<[keyof typeof FONT_PROPERTIES, string]>) {
        if (!(field in op)) continue
        const value = op[field]
        if (value === null || value === undefined) target.style.removeProperty(property)
        else target.style.setProperty(property, typeof value === "number" && field === "size" ? `${value}px` : String(value))
      }
      if (!target.getAttribute("style")) target.removeAttribute("style")
    }
  }
  next.version += 1
  return { draft: next, parallel: [...parallel.values()], unresolved: [...unresolved.values()] }
}
