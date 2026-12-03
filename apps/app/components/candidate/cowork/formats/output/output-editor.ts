// The output_html_v1 type-on-page editor (architecture/output-html-v1.md
// § Edits): plain DOM, no React. The draft is a live copy of the saved body
// that the view mounts; edits change it directly, and outputOps diffs it
// against the saved main into output_transaction_v1 ops. The editor writes
// only text and the marks strong, em, a[href] and br; the marks the file
// already has keep their style and class. It generalizes the deck editor
// (deck-editor.ts) to every profile.

import type { CandidateWorkspaceOutputOperation } from "@/lib/aiw/workspace-artifact-types"

import { flattenDeckText } from "@/components/candidate/cowork/deck-selection"
import { inlineHtml, type MarkPolicy, normalizeEditable, outputMarks } from "@/components/candidate/cowork/inline-edit"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"

import { OUTPUT_TEXT_ELEMENTS, type OutputDocument } from "./output-document"

export type OutputOp = CandidateWorkspaceOutputOperation

const SIBLING_TAGS = new Set(["p", "li", "blockquote"])
// The elements that come and go: paragraphs, list items, quotes and rows.
const PLACED = "p[data-id],li[data-id],blockquote[data-id],tr[data-id]"
const UNDO_LIMIT = 100
const FONT_FIELDS = { family: "fontFamily", size: "fontSize", weight: "fontWeight" } as const

type OutputPlan = { ops: OutputOp[]; unplaced: string[] }

/** A new element and the element it was inserted directly after. */
export type Insertion = { id: string; after: string }

type Snapshot = { main: Element; inserted: Insertion[] }

export type OutputDraft = {
  readonly document: OutputDocument
  // The stored HTML the draft was made from.
  readonly source: string
  // The live copy of the validated tree's wrapper and body, which the page mounts.
  readonly root: HTMLElement
  readonly body: HTMLElement
  readonly main: Element
  readonly savedMain: Element
  // The marks a text element may hold, with the file's own attribute values.
  readonly marks: MarkPolicy
  // Every insertion, in order: the ops place each new element as it was placed.
  inserted: Insertion[]
  // Undo and redo for typing and the editor's own changes; burst groups typing in one element.
  history: { undo: Snapshot[]; redo: Snapshot[]; burst: string | null }
  editingId: string | null
  version: number
  cache: { version: number; plan: OutputPlan }
}

export function createOutputDraft(document: OutputDocument, source: string): OutputDraft {
  const root = document.root.cloneNode(true) as HTMLElement
  const body = root.querySelector("body")!
  const savedMain = document.body.querySelector("main")!
  return {
    document,
    source,
    root,
    body,
    main: body.querySelector("main")!,
    savedMain,
    marks: outputMarks(savedMain),
    inserted: [],
    history: { undo: [], redo: [], burst: null },
    editingId: null,
    version: 0,
    cache: { version: -1, plan: { ops: [], unplaced: [] } },
  }
}

export function byId(root: Element, id: string): Element | null {
  return Array.from(root.querySelectorAll("[data-id]")).find((node) => node.getAttribute("data-id") === id) ?? null
}

export function outputElement(draft: OutputDraft, id: string): Element | null {
  return byId(draft.main, id)
}

function plan(draft: OutputDraft): OutputPlan {
  if (draft.cache.version !== draft.version) {
    draft.cache = { version: draft.version, plan: planOperations(draft.savedMain, draft.main, draft.inserted, draft.marks) }
  }
  return draft.cache.plan
}

export function outputOps(draft: OutputDraft): OutputOp[] {
  return plan(draft).ops
}

export function isOutputDirty(draft: OutputDraft): boolean {
  const current = plan(draft)
  return current.ops.length > 0 || current.unplaced.length > 0
}

/** Records a change the browser made (typing). */
export function touchOutput(draft: OutputDraft): void {
  draft.version += 1
}

function stripEditing(main: Element): void {
  for (const node of main.querySelectorAll("[contenteditable]")) {
    node.removeAttribute("contenteditable")
    node.removeAttribute("spellcheck")
  }
}

// Puts main's children back from a copy, on the slide the canvas shows.
function replaceMain(draft: OutputDraft, from: Element): void {
  const current = Array.from(draft.main.children).findIndex((child) => child.hasAttribute("data-deck-current"))
  draft.main.replaceChildren(...Array.from(from.cloneNode(true).childNodes))
  for (const child of draft.main.children) child.removeAttribute("data-deck-current")
  draft.main.children[current]?.setAttribute("data-deck-current", "")
  stripEditing(draft.main)
  draft.editingId = null
  draft.version += 1
}

/** Back to the saved file, on the slide the canvas shows. */
export function resetOutputDraft(draft: OutputDraft): void {
  replaceMain(draft, draft.savedMain)
  draft.inserted = []
  draft.history = { undo: [], redo: [], burst: null }
}

// ---- Undo -------------------------------------------------------------------

function snapshot(draft: OutputDraft): Snapshot {
  return { main: draft.main.cloneNode(true) as Element, inserted: [...draft.inserted] }
}

/**
 * Records the draft before a change. Typing passes its element's burst: the
 * typing in one element between other changes undoes as one step. Every other
 * change (Enter, paste, marks, items, rows, notes) is a step of its own.
 */
export function recordUndo(draft: OutputDraft, burst: string | null = null): void {
  if (burst !== null && draft.history.burst === burst) return
  draft.history.undo = [...draft.history.undo, snapshot(draft)].slice(-UNDO_LIMIT)
  draft.history.redo = []
  draft.history.burst = burst
}

// Moves one step from one stack to the other. Answers the id of the element
// that was being edited in the restored state, or null (or false: no step).
function travel(draft: OutputDraft, from: "undo" | "redo"): string | null | false {
  const step = draft.history[from].at(-1)
  if (!step) return false
  const to = from === "undo" ? "redo" : "undo"
  draft.history[to] = [...draft.history[to], snapshot(draft)]
  draft.history[from] = draft.history[from].slice(0, -1)
  const editing = step.main.querySelector("[contenteditable]")?.getAttribute("data-id") ?? null
  replaceMain(draft, step.main)
  draft.inserted = [...step.inserted]
  draft.history.burst = null
  return editing
}

export function undoOutput(draft: OutputDraft): string | null | false {
  return travel(draft, "undo")
}

export function redoOutput(draft: OutputDraft): string | null | false {
  return travel(draft, "redo")
}

// ---- Ops --------------------------------------------------------------------

function fontValue(element: Element, field: keyof typeof FONT_FIELDS): string | number | null {
  const raw = element instanceof HTMLElement ? element.style[FONT_FIELDS[field]] : ""
  if (!raw) return null
  if (field === "family") return raw
  const number = Number.parseInt(raw, 10)
  return Number.isFinite(number) ? number : null
}

function fontOp(id: string, before: Element, after: Element): OutputOp | null {
  const op: Extract<OutputOp, { kind: "set_font" }> = { kind: "set_font", id }
  for (const field of Object.keys(FONT_FIELDS) as Array<keyof typeof FONT_FIELDS>) {
    const value = fontValue(after, field)
    if (value !== fontValue(before, field)) Object.assign(op, { [field]: value })
  }
  return Object.keys(op).length > 2 ? op : null
}

export function dataId(element: Element): string {
  return element.getAttribute("data-id") ?? ""
}

/**
 * The order the server builds: the saved elements that come and go, with each
 * insertion replayed directly after the element it followed. Deletes run last
 * on the server, so a deleted saved element still stands here; a new element
 * deleted again is left out. Null marks a new element with nowhere to go.
 */
function placedOrder(savedIds: ReadonlySet<string>, draftIds: ReadonlySet<string>, inserted: readonly Insertion[]): { order: string[]; lost: Set<string> } {
  const order = [...savedIds]
  const placedIds = new Set(savedIds)
  const lost = new Set<string>()
  for (const { id, after } of inserted) {
    const index = order.indexOf(after)
    if (index < 0 || placedIds.has(id)) lost.add(id)
    else {
      order.splice(index + 1, 0, id)
      placedIds.add(id)
    }
  }
  return { order: order.filter((id) => savedIds.has(id) || draftIds.has(id)), lost }
}

/**
 * The op list from the saved main to the draft: set_text (and set_font) per
 * changed element, then insert_sibling and insert_row in the order the server
 * builds, each after the element it directly follows there, then
 * delete_element and delete_row.
 */
export function planOperations(saved: Element, draft: Element, inserted: readonly Insertion[], marks: MarkPolicy): OutputPlan {
  const savedText = new Map(Array.from(saved.querySelectorAll(OUTPUT_TEXT_ELEMENTS), (element) => [dataId(element), element]))
  const draftIds = new Set(Array.from(draft.querySelectorAll("[data-id]"), dataId))
  const edits: OutputOp[] = []
  for (const element of draft.querySelectorAll(OUTPUT_TEXT_ELEMENTS)) {
    const id = dataId(element)
    const before = savedText.get(id)
    if (!before || element.isEqualNode(before)) continue
    const html = inlineHtml(element, marks)
    if (html !== inlineHtml(before, marks)) edits.push({ kind: "set_text", id, expected_text: flattenDeckText(before), html })
    const font = fontOp(id, before, element)
    if (font) edits.push(font)
  }
  const savedElements = saved.querySelectorAll(PLACED)
  const savedPlaced = new Set(Array.from(savedElements, dataId))
  const { order, lost } = placedOrder(savedPlaced, draftIds, inserted)
  const inserts: OutputOp[] = []
  order.forEach((id, index) => {
    if (savedPlaced.has(id)) return
    const element = draft.querySelector(`[data-id="${id}"]`)!
    const anchor = order[index - 1]
    const anchorElement = anchor ? saved.querySelector(`[data-id="${anchor}"]`) ?? draft.querySelector(`[data-id="${anchor}"]`) : null
    // The server gives a new element its anchor's tag.
    if (!anchorElement || anchorElement.localName !== element.localName) {
      lost.add(id)
      return
    }
    inserts.push(element.localName === "tr"
      ? { kind: "insert_row", after_id: anchor, id, cells: Array.from(element.children, (cell) => ({ id: dataId(cell), html: inlineHtml(cell, marks) })) }
      : { kind: "insert_sibling", after_id: anchor, id, html: inlineHtml(element, marks) })
  })
  const orderedIds = new Set(order)
  const unplaced = Array.from(draft.querySelectorAll(PLACED), dataId).filter((id) => !savedPlaced.has(id) && (lost.has(id) || !orderedIds.has(id)))
  const deletes: OutputOp[] = []
  for (const element of savedElements) {
    const id = dataId(element)
    if (!draftIds.has(id)) deletes.push(element.localName === "tr" ? { kind: "delete_row", id } : { kind: "delete_element", id })
  }
  return { ops: [...edits, ...inserts, ...deletes], unplaced }
}

/**
 * The draft's ops applied to the saved file by the browser mirror of the
 * server's apply_ops, before any op is sent; null when they pass, otherwise
 * the server's first failing rule. A new element with nowhere to go is
 * refused here (insert_anchor), as the ops leave it out.
 */
export function validateOutputDraft(draft: OutputDraft): string | null {
  if (plan(draft).unplaced.length > 0) return "insert_anchor"
  return applyOutputOps(draft.document.canonical, plan(draft).ops).rule
}

// ---- Edits ------------------------------------------------------------------

/** The text element a node belongs to; notes are edited under the filmstrip, not on the slide. */
export function outputEditableOf(node: Node | null): Element | null {
  const element = node?.nodeType === 1 ? (node as Element) : node?.parentElement
  const text = element?.closest(OUTPUT_TEXT_ELEMENTS) ?? null
  return text && text.localName !== "aside" ? text : null
}

export function beginEdit(draft: OutputDraft, element: Element): void {
  const id = element.getAttribute("data-id")
  if (!id || draft.editingId === id) return
  endEdit(draft)
  element.setAttribute("contenteditable", "true")
  element.setAttribute("spellcheck", "false")
  draft.editingId = id
}

export function endEdit(draft: OutputDraft): void {
  if (draft.editingId === null) return
  const element = outputElement(draft, draft.editingId)
  element?.removeAttribute("contenteditable")
  element?.removeAttribute("spellcheck")
  draft.editingId = null
}

/** Esc: the element as last saved; a new one goes. */
export function restoreElement(draft: OutputDraft, element: Element): void {
  const id = element.getAttribute("data-id")
  endEdit(draft)
  const saved = id ? byId(draft.savedMain, id) : null
  if (!saved) element.remove()
  else element.replaceChildren(...Array.from(saved.cloneNode(true).childNodes))
  draft.version += 1
}

/**
 * n{k}: the first k unused in the saved main and the draft, never taken by an
 * earlier insertion (an insertion is placed by its id), and not reserved.
 */
export function newOutputId(draft: OutputDraft, reserved: ReadonlySet<string> = new Set()): string {
  const used = new Set([
    ...[...draft.savedMain.querySelectorAll("[data-id]"), ...draft.main.querySelectorAll("[data-id]")].map(dataId),
    ...draft.inserted.map((insertion) => insertion.id),
  ])
  let index = 1
  while (used.has(`n${index}`) || reserved.has(`n${index}`)) index += 1
  return `n${index}`
}

export function canAddSibling(element: Element): boolean {
  return SIBLING_TAGS.has(element.localName) && !element.hasAttribute("data-field")
}

function lastListItem(element: Element): boolean {
  return element.localName === "li" && Array.from(element.parentElement?.children ?? []).filter((child) => child.localName === "li").length <= 1
}

export function canDeleteSibling(element: Element): boolean {
  return canAddSibling(element) && !lastListItem(element)
}

/**
 * Enter, or Add item: a sibling after a p, li or blockquote with a fresh id,
 * holding what followed the caret (marks included). A selection is deleted
 * first. Answers the new element.
 */
export function insertSiblingAfter(draft: OutputDraft, element: Element, caret: Range | null, reserved?: ReadonlySet<string>): Element | null {
  if (!canAddSibling(element)) return null
  const sibling = element.ownerDocument.createElement(element.localName)
  sibling.setAttribute("data-id", newOutputId(draft, reserved))
  if (caret && element.contains(caret.startContainer) && element.contains(caret.endContainer)) {
    caret.deleteContents()
    const rest = element.ownerDocument.createRange()
    rest.setStart(caret.startContainer, caret.startOffset)
    rest.setEnd(element, element.childNodes.length)
    sibling.append(rest.extractContents())
    normalizeEditable(sibling, draft.marks)
    normalizeEditable(element, draft.marks)
  }
  element.after(sibling)
  draft.inserted = [...draft.inserted, { id: sibling.getAttribute("data-id")!, after: element.getAttribute("data-id")! }]
  beginEdit(draft, sibling)
  draft.version += 1
  return sibling
}

/** Delete item, or Backspace on an empty one. Answers the element that takes the caret. */
export function deleteSibling(draft: OutputDraft, element: Element): Element | null {
  if (!canDeleteSibling(element)) return null
  const next = outputEditableOf(element.previousElementSibling) ?? outputEditableOf(element.nextElementSibling)
  endEdit(draft)
  element.remove()
  draft.version += 1
  if (next) beginEdit(draft, next)
  return next
}

export function deleteIfEmpty(draft: OutputDraft, element: Element): Element | null {
  return flattenDeckText(element) === "" ? deleteSibling(draft, element) : null
}

// ---- Rows -------------------------------------------------------------------

/** The body row a cell sits in, when its table takes row operations (no spans). */
export function bodyRowOf(element: Element): Element | null {
  const row = element.closest("tr[data-id]")
  const table = row?.closest("table")
  if (!row || !table || row.parentElement?.localName === "thead") return null
  return table.querySelector("[colspan],[rowspan]") ? null : row
}

// The rows a delete must leave one of, as the server counts them (output_html_operations.py
// last_row): the rows of this row's tbody, or the body rows of a table without one.
function bodyRows(row: Element): Element[] {
  const parent = row.parentElement
  if (parent?.localName === "tbody") return Array.from(parent.children).filter((each) => each.localName === "tr")
  return Array.from(row.closest("table")?.querySelectorAll("tr") ?? []).filter((each) => each.parentElement?.localName !== "thead")
}

export function canDeleteRow(row: Element): boolean {
  return bodyRows(row).length > 1
}

/**
 * Add row: an empty row after this one with one cell per column of the
 * table (its widest row), each cell the tag of the cell above it.
 */
export function insertRowAfter(draft: OutputDraft, row: Element, reserved?: ReadonlySet<string>): Element {
  const ownerDocument = row.ownerDocument
  const taken = new Set(reserved)
  const id = () => {
    const next = newOutputId(draft, taken)
    taken.add(next)
    return next
  }
  const columns = Math.max(...Array.from(row.closest("table")?.querySelectorAll("tr") ?? [row], (each) => each.children.length))
  const added = ownerDocument.createElement("tr")
  added.setAttribute("data-id", id())
  for (let column = 0; column < columns; column += 1) {
    const cell = ownerDocument.createElement(row.children[column]?.localName ?? "td")
    cell.setAttribute("data-id", id())
    added.append(cell)
  }
  row.after(added)
  draft.inserted = [...draft.inserted, { id: added.getAttribute("data-id")!, after: row.getAttribute("data-id")! }]
  draft.version += 1
  return added
}

export function deleteRow(draft: OutputDraft, row: Element): void {
  if (!canDeleteRow(row)) return
  if (draft.editingId && row.contains(outputElement(draft, draft.editingId))) endEdit(draft)
  row.remove()
  draft.version += 1
}
