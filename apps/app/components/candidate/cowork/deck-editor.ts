// The deck's in-place editor: plain DOM, no React. The draft is a live copy of
// the saved deck body that the canvas mounts; edits change it directly, and
// deckOperations diffs it against the saved body into deck_transaction_v1 ops.
// The editor only ever writes text and the marks strong, em, a[href] and br.

import type { CandidateWorkspaceDeckOperation } from "@/lib/aiw/types"

import { copyDeckMarks, readDeck, readFontStyle, writeDeckElement, type DeckMarks, type SanitizedDeck } from "./deck-sanitize"
import { flattenDeckText } from "./deck-selection"
import { inlineHtml, normalizeEditable } from "./inline-edit"

// The deck's own users and tests read these from here.
export { inlineHtml, insertPlainText, normalizeEditable, rangeHasMark, removeLink, setLink, toggleMark } from "./inline-edit"

const ELEMENT_NODE = 1
export const MAX_DECK_OPS = 200
const TEXT_ELEMENTS = "h1[data-id],h2[data-id],h3[data-id],p[data-id],li[data-id],td[data-id],th[data-id],figcaption[data-id],aside[data-notes][data-id]"
const SIBLING_TAGS = new Set(["li", "p"])
// Attributes only the editor sets; never part of the deck.
const EDITOR_ATTRIBUTES = ["contenteditable", "spellcheck", "data-deck-current", "data-deck-highlight"]

export const FONT_FIELDS = { family: "font-family", size: "font-size", weight: "font-weight" } as const
export type FontField = keyof typeof FONT_FIELDS

// The deck_transaction_v1 ops, from the generated API schema.
export type DeckOp = CandidateWorkspaceDeckOperation

// ---- The draft --------------------------------------------------------------

/**
 * The live copy of one saved deck. The canvas mounts body itself, so the
 * draft survives the canvas leaving (another tab) and coming back. It is
 * changed only through the functions in this module, which React code calls
 * from event handlers; version counts the changes.
 */
export type DeckDraft = {
  readonly deck: SanitizedDeck
  readonly source: string
  readonly body: HTMLElement
  readonly main: Element
  readonly savedMain: Element
  // The source's bare attributes and added tbody elements, per draft element,
  // so the draft is written as the API stores it.
  readonly marks: DeckMarks
  editingId: string | null
  version: number
  cache: { version: number; plan: OpPlan }
}

export function createDeckDraft(deck: SanitizedDeck, source: string): DeckDraft {
  const body = deck.body.cloneNode(true) as HTMLElement
  return {
    deck,
    source,
    body,
    main: body.querySelector("main[data-deck]")!,
    savedMain: deck.body.querySelector("main[data-deck]")!,
    marks: copyDeckMarks(deck.body, body, deck.marks),
    editingId: null,
    version: 0,
    cache: { version: -1, plan: { ops: [], unplaced: [] } },
  }
}

function byId(root: Element, id: string): Element | null {
  return Array.from(root.querySelectorAll("[data-id]")).find((node) => node.getAttribute("data-id") === id) ?? null
}

export function draftElement(draft: DeckDraft, id: string): Element | null {
  return byId(draft.main, id)
}

function savedDraftElement(draft: DeckDraft, id: string): Element | null {
  return byId(draft.savedMain, id)
}

function draftPlan(draft: DeckDraft): OpPlan {
  if (draft.cache.version !== draft.version) draft.cache = { version: draft.version, plan: planOperations(draft.savedMain, draft.main) }
  return draft.cache.plan
}

export function draftOps(draft: DeckDraft): DeckOp[] {
  return draftPlan(draft).ops
}

export function isDraftDirty(draft: DeckDraft): boolean {
  const plan = draftPlan(draft)
  return plan.ops.length > 0 || plan.unplaced.length > 0
}

/** Records a change the browser made (typing). */
export function touchDraft(draft: DeckDraft): void {
  draft.version += 1
}

/** Back to the saved deck, on the slide the canvas shows. */
export function resetDraft(draft: DeckDraft): void {
  // The saved clones carry no current-slide marker, and the canvas sets it
  // only when it mounts or changes slide, so the marker moves to the clone.
  const current = Array.from(draft.main.children).findIndex((slide) => slide.hasAttribute("data-deck-current"))
  const saved = draft.savedMain.cloneNode(true) as Element
  copyDeckMarks(draft.savedMain, saved, draft.deck.marks, draft.marks)
  draft.main.replaceChildren(...Array.from(saved.childNodes))
  draft.main.children[current]?.setAttribute("data-deck-current", "")
  draft.editingId = null
  draft.version += 1
}

function stripEditorAttributes(root: Element): void {
  for (const element of [root, ...Array.from(root.querySelectorAll("*"))]) {
    for (const name of EDITOR_ATTRIBUTES) element.removeAttribute(name)
  }
}

function slideOf(element: Element): number {
  return Number(element.closest("section[data-slide]")?.getAttribute("data-slide")) || 1
}

/** Marks the element a save refusal names (null clears the mark). Answers its slide. */
export function markDraftElement(draft: DeckDraft, id: string | null): number | null {
  for (const marked of Array.from(draft.main.querySelectorAll("[data-deck-highlight]"))) marked.removeAttribute("data-deck-highlight")
  const element = id === null ? null : draftElement(draft, id)
  element?.setAttribute("data-deck-highlight", "")
  return element ? slideOf(element) : null
}

/** An element both sides changed: the candidate's text and the newer saved text (null where it is gone). */
// key is the report row's own identity: an element id can come back (a new
// element, or one the Assistant adds again) while an earlier row still holds it.
export type ParallelEdit = { key: string; id: string; slide: number; mine: string | null; latest: string | null }

function sameSaved(before: Element | null, after: Element | null): boolean {
  return Boolean(
    before && after && inlineHtml(before) === inlineHtml(after) && before.getAttribute("style") === after.getAttribute("style"),
  )
}

function copyElement(target: Element, from: Element): void {
  target.replaceChildren(...Array.from(from.cloneNode(true).childNodes))
  const style = from.getAttribute("style")
  if (style === null) target.removeAttribute("style")
  else target.setAttribute("style", style)
}

export type RebasedDraft = {
  draft: DeckDraft
  // Elements both sides changed; the draft holds the candidate's version.
  parallel: ParallelEdit[]
  // Changes with nowhere to go in the newer deck (their element or anchor is
  // gone): not in the draft, so they are kept here until discarded.
  unresolved: ParallelEdit[]
}

/**
 * Return to editor: the draft's ops replayed, as the API applies them, on a
 * newer saved deck, which becomes the new draft's saved deck. An element the
 * newer deck changed too keeps the candidate's version and is reported. A
 * change with nowhere to go is left out of the draft and kept as unresolved.
 */
export function rebaseDraft(
  draft: DeckDraft,
  latest: SanitizedDeck,
  source: string,
  reserved: ReadonlySet<string> = new Set(),
): RebasedDraft {
  const next = createDeckDraft(latest, source)
  const parallel = new Map<string, ParallelEdit>()
  const unresolved = new Map<string, ParallelEdit>()
  // A new element whose id the newer deck took gets the next free one.
  const renamed = new Map<string, string>()
  const report = (into: Map<string, ParallelEdit>, id: string, mine: Element | null, after: Element | null, before: Element) => {
    if (parallel.has(id) || unresolved.has(id)) return
    into.set(id, {
      key: crypto.randomUUID(),
      id,
      slide: slideOf(mine ?? after ?? before),
      mine: mine ? flattenDeckText(mine) : null,
      latest: after ? flattenDeckText(after) : null,
    })
  }
  for (const op of draftOps(draft)) {
    if (op.kind === "insert_sibling") {
      const mine = draftElement(draft, op.new_id)!
      const anchor = byId(next.main, renamed.get(op.after_id) ?? op.after_id)
      if (!anchor || anchor.localName !== mine.localName) {
        report(unresolved, op.new_id, mine, null, mine)
        continue
      }
      const copy = mine.cloneNode(true) as Element
      stripEditorAttributes(copy)
      if (byId(next.main, op.new_id) || byId(next.savedMain, op.new_id)) {
        renamed.set(op.new_id, newElementId(next, slideOf(anchor), reserved))
        copy.setAttribute("data-id", renamed.get(op.new_id)!)
      }
      anchor.after(copy)
      continue
    }
    const before = savedDraftElement(draft, op.id)
    // A new element's font came with its insert.
    if (!before) continue
    const target = byId(next.main, op.id)
    const mine = op.kind === "delete_element" ? null : draftElement(draft, op.id)
    const lastItem = op.kind === "delete_element" && target?.localName === "li" &&
      Array.from(target.parentElement?.children ?? []).filter((child) => child.localName === "li").length <= 1
    // Deleted on both sides is no conflict.
    if (!target && !mine) continue
    if (!target || lastItem) {
      report(unresolved, op.id, mine, target, before)
      continue
    }
    if (!sameSaved(before, byId(next.savedMain, op.id))) report(parallel, op.id, mine, target, before)
    if (op.kind === "delete_element") target.remove()
    else copyElement(target, mine!)
  }
  return { draft: next, parallel: [...parallel.values()], unresolved: [...unresolved.values()] }
}

// A refused save names its rule; the candidate reads one sentence per rule, never the code.
export const DECK_REFUSAL_FALLBACK = "This change can’t be saved. Cancel it and try again."
export const DECK_REFUSAL_MESSAGES: Record<string, string> = {
  charset: "The deck must stay in UTF-8. Cancel the change and try again.",
  color_token: "The deck color must be a plain color code, such as #1f6f5c. Cancel the change and try again.",
  content_model: "This change puts an element where the deck doesn’t allow it.",
  control_character: "This change contains hidden control characters. Delete the pasted text and type it instead.",
  css_attr: "This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.",
  css_content: "This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.",
  css_counter: "This change adds text through a style, which the deck doesn’t allow. Cancel the change and try again.",
  css_declaration: "This change adds a style the deck can’t read.",
  css_display_none: "This change hides text on the slide. Cancel the change and try again.",
  css_font_size_zero: "This change shrinks text to zero size. Cancel the change and try again.",
  css_off_canvas: "This change moves text off the slide. Cancel the change and try again.",
  css_same_color: "This change makes text the same color as its background. Cancel the change and try again.",
  css_visibility_hidden: "This change hides text on the slide. Cancel the change and try again.",
  css_zero_size: "This change shrinks text to zero size. Cancel the change and try again.",
  deck_root: "The deck’s frame is missing. Cancel the change and try again.",
  deck_version: "This deck’s version isn’t one the editor can save.",
  document_siblings: "This change adds content outside the deck.",
  document_structure: "This change breaks the deck’s page structure. Cancel the change and try again.",
  duplicate_attribute: "An element in this change repeats a setting.",
  duplicate_id: "Two elements in this change share the same id.",
  element_placement: "This change places text outside a text element.",
  element_scope: "The assistant’s change edits text outside the part you selected. Ask again about that part only.",
  event_attribute: "This change adds a script trigger, which the deck doesn’t allow.",
  expected_text: "The text you edited no longer matches the saved deck. Cancel the change, then edit it again.",
  external_source: "This change loads an external file, which the deck doesn’t allow.",
  file_size: "The deck is larger than the allowed size of 32 KB. Shorten the text.",
  font_style: "This change sets a font the deck’s controls don’t offer. Use the font controls.",
  forbidden_attribute: "This change adds a setting the deck doesn’t allow.",
  forbidden_element: "This change adds an element the deck doesn’t allow.",
  head_structure: "This change alters the deck’s header. Cancel the change and try again.",
  html_input: "This change contains characters the deck can’t store. Delete the pasted text and type it instead.",
  inline_markup: "This change adds formatting other than bold, italic, links and line breaks.",
  insert_anchor: "A new paragraph or list item can only follow an existing one. Cancel the change and add it after one.",
  invalid_id: "An element in this change has an id the deck doesn’t allow.",
  last_list_item: "A list needs at least one item. Edit the item instead of deleting it.",
  link_href: "A link must use http, https or mailto.",
  missing_id: "An element in this change has no id.",
  missing_target: "The element you changed is no longer in the deck. Cancel the change and try again.",
  nested_anchor: "This change puts a link inside another link. Cancel the change and try again.",
  notes_count: "A slide can have only one notes block.",
  notes_marker: "This change adds a notes block the deck doesn’t recognize.",
  notes_visibility: "Notes must stay hidden on the slide.",
  op_count: "This change is too large to save at once. Save in smaller steps.",
  op_shape: "This change couldn’t be read. Cancel the change and try again.",
  root_tokens: "The deck’s font tokens are missing. Cancel the change and try again.",
  sibling_target: "Only list items and paragraphs can be added or deleted.",
  slide_aspect_ratio: "The slide size setting is missing. Cancel the change and try again.",
  slide_layout: "This change gives a slide a layout the deck doesn’t have.",
  slide_sequence: "The slides are out of order. Cancel the change and try again.",
  slide_structure: "This change breaks a slide’s structure. Cancel the change and try again.",
  source_repaired: "The browser repaired this change’s markup, so it can’t be saved as written. Cancel the change and try again.",
  structural_id: "This change gives an id to a container element.",
  style_count: "The deck must have exactly one style block.",
  style_on_non_text: "Font settings are allowed only on text elements.",
  stylesheet_template: "This change alters the deck’s styles, which must match its template. Cancel the change and try again.",
  text_target: "Text and font changes apply only to text elements.",
  undeclared_token: "This change uses a font setting the deck doesn’t define.",
  unsafe_css: "This change adds a style the deck doesn’t allow.",
  utf8: "This change contains characters the deck can’t store.",
}
export function deckRefusalMessage(rule: string): string {
  return DECK_REFUSAL_MESSAGES[rule] ?? DECK_REFUSAL_FALLBACK
}

/**
 * The edited deck as the file the API stores (the saved canonical file with
 * its main element written again), checked with the sanitizer's rules, size
 * included, before any op is built. Null when it passes; otherwise the
 * refusal rule.
 */
export function validateDraft(draft: DeckDraft): string | null {
  const edited = draft.main.cloneNode(true) as Element
  const marks = copyDeckMarks(draft.main, edited, draft.marks)
  stripEditorAttributes(edited)
  const [start, end] = draft.deck.canonicalMain
  const rule = readDeck(draft.deck.canonical.slice(0, start) + writeDeckElement(edited, marks) + draft.deck.canonical.slice(end)).rule
  if (rule) return rule
  // An element no insert_sibling can place is never left out silently.
  return draftPlan(draft).unplaced.length > 0 ? "insert_anchor" : null
}

// ---- Ops --------------------------------------------------------------------

function textElements(main: Element): Element[] {
  return Array.from(main.querySelectorAll(TEXT_ELEMENTS))
}

function fontOp(id: string, before: Element | null, after: Element): DeckOp | null {
  const was = before ? readFontStyle(before) : new Map<string, string>()
  const now = readFontStyle(after)
  const op: Extract<DeckOp, { kind: "set_font" }> = { kind: "set_font", id }
  for (const [field, property] of Object.entries(FONT_FIELDS) as Array<[FontField, string]>) {
    const value = now.get(property) ?? null
    if (value !== (was.get(property) ?? null)) op[field] = value
  }
  return Object.keys(op).length > 2 ? op : null
}

// The ops, and the new elements no insert_sibling can place (validateDraft refuses those).
type OpPlan = { ops: DeckOp[]; unplaced: string[] }

/**
 * insert_sibling for the new li and p under one parent, then under its
 * children, in document order. The API inserts after an li or p of the same
 * tag and deletes last, so a new element follows the element before it in
 * the draft, or else a saved element of its tag deleted from the same place:
 * that one still stands when the insert runs.
 */
function planInserts(saved: Element, draft: Element, savedIds: ReadonlySet<string>, draftIds: ReadonlySet<string>, plan: OpPlan): void {
  // Kept: in both trees. Only li and p come and go; everything else is kept.
  const kept = (element: Element) => {
    const id = element.getAttribute("data-id")
    return !SIBLING_TAGS.has(element.localName) || id === null || (savedIds.has(id) && draftIds.has(id))
  }
  // The saved elements deleted from each gap between two kept elements.
  const deletedIn: Element[][] = [[]]
  const keptSaved: Element[] = []
  for (const child of saved.children) {
    if (kept(child)) {
      keptSaved.push(child)
      deletedIn.push([])
    } else {
      deletedIn.at(-1)!.push(child)
    }
  }
  let gap = 0
  let previous: Element | null = null
  for (const child of draft.children) {
    if (kept(child)) {
      const match = keptSaved[gap]
      gap += 1
      if (match && !child.matches(TEXT_ELEMENTS)) planInserts(match, child, savedIds, draftIds, plan)
      previous = child
      continue
    }
    const id = child.getAttribute("data-id")!
    const anchor: Element | undefined = previous?.localName === child.localName
      ? previous
      : deletedIn[gap].find((element) => element.localName === child.localName)
    // An unplaced element anchors nothing.
    previous = anchor ? child : null
    if (!anchor) {
      plan.unplaced.push(id)
      continue
    }
    plan.ops.push({ kind: "insert_sibling", after_id: anchor.getAttribute("data-id")!, new_id: id, html: inlineHtml(child) })
    const font = fontOp(id, null, child)
    if (font) plan.ops.push(font)
  }
}

function planOperations(saved: Element, draft: Element): OpPlan {
  const savedById = new Map(textElements(saved).map((element) => [element.getAttribute("data-id")!, element]))
  const draftIds = new Set(textElements(draft).map((element) => element.getAttribute("data-id")!))
  const edits: DeckOp[] = []
  for (const element of textElements(draft)) {
    const id = element.getAttribute("data-id")!
    const before = savedById.get(id)
    if (!before) continue
    const html = inlineHtml(element)
    if (html !== inlineHtml(before)) edits.push({ kind: "set_text", id, html, expected_text: flattenDeckText(before) })
    const font = fontOp(id, before, element)
    if (font) edits.push(font)
  }
  const inserts: OpPlan = { ops: [], unplaced: [] }
  planInserts(saved, draft, new Set(savedById.keys()), draftIds, inserts)
  const deletes: DeckOp[] = [...savedById.keys()]
    .filter((id) => !draftIds.has(id))
    .map((id) => ({ kind: "delete_element", id }))
  return { ops: [...edits, ...inserts.ops, ...deletes], unplaced: inserts.unplaced }
}

/**
 * The smallest op list from the saved deck to the draft: one set_text per
 * changed element (expected_text from the saved deck), set_font for font
 * changes, insert_sibling for new li and p in document order, then
 * delete_element for removed ones.
 */
export function deckOperations(saved: Element, draft: Element): DeckOp[] {
  return planOperations(saved, draft).ops
}

// ---- Edits ------------------------------------------------------------------

/** The text element an event or a node belongs to; notes are not edited on the canvas. */
export function editableElementOf(node: Node | null): Element | null {
  const element = node?.nodeType === ELEMENT_NODE ? (node as Element) : node?.parentElement
  const text = element?.closest(TEXT_ELEMENTS) ?? null
  return text && text.localName !== "aside" ? text : null
}

export function beginEdit(draft: DeckDraft, element: Element): void {
  const id = element.getAttribute("data-id")
  if (!id || draft.editingId === id) return
  endEdit(draft)
  element.setAttribute("contenteditable", "true")
  element.setAttribute("spellcheck", "false")
  draft.editingId = id
}

export function endEdit(draft: DeckDraft): void {
  if (draft.editingId === null) return
  const element = draftElement(draft, draft.editingId)
  element?.removeAttribute("contenteditable")
  element?.removeAttribute("spellcheck")
  draft.editingId = null
}

/** Esc: the element as last saved; a new one goes. */
export function restoreElement(draft: DeckDraft, element: Element): void {
  const id = element.getAttribute("data-id")
  endEdit(draft)
  const saved = id ? savedDraftElement(draft, id) : null
  if (!saved) {
    element.remove()
  } else {
    element.replaceChildren(...Array.from(saved.cloneNode(true).childNodes))
    const style = saved.getAttribute("style")
    if (style === null) element.removeAttribute("style")
    else element.setAttribute("style", style)
  }
  draft.version += 1
}

/**
 * s{slide}-e{k}: the first k unused in the saved deck and the draft, and not
 * reserved (the ids of unresolved changes kept outside the draft).
 */
export function newElementId(draft: DeckDraft, slide: number, reserved: ReadonlySet<string> = new Set()): string {
  const used = new Set(
    [...draft.savedMain.querySelectorAll("[data-id]"), ...draft.main.querySelectorAll("[data-id]")]
      .map((node) => node.getAttribute("data-id")),
  )
  let index = 1
  while (used.has(`s${slide}-e${index}`) || reserved.has(`s${slide}-e${index}`)) index += 1
  return `s${slide}-e${index}`
}

/**
 * Enter on an li or p: a sibling after it with a fresh id, holding what
 * followed the caret (marks included). Answers the new element.
 */
export function insertSiblingAfter(
  draft: DeckDraft,
  element: Element,
  slide: number,
  caret: Range | null,
  reserved: ReadonlySet<string> = new Set(),
): Element | null {
  if (!SIBLING_TAGS.has(element.localName)) return null
  const sibling = element.ownerDocument.createElement(element.localName)
  sibling.setAttribute("data-id", newElementId(draft, slide, reserved))
  if (caret && element.contains(caret.startContainer)) {
    const rest = element.ownerDocument.createRange()
    rest.setStart(caret.startContainer, caret.startOffset)
    rest.setEnd(element, element.childNodes.length)
    sibling.append(rest.extractContents())
    normalizeEditable(sibling)
  }
  element.after(sibling)
  beginEdit(draft, sibling)
  draft.version += 1
  return sibling
}

/**
 * Backspace on an empty li or p removes it, never the last li of its list.
 * Answers the element that takes the caret, or null when nothing was removed.
 */
export function deleteIfEmpty(draft: DeckDraft, element: Element): Element | null {
  if (!SIBLING_TAGS.has(element.localName) || flattenDeckText(element) !== "") return null
  const parent = element.parentElement
  if (element.localName === "li" && parent && Array.from(parent.children).filter((child) => child.localName === "li").length <= 1) {
    return null
  }
  const next = element.previousElementSibling ?? element.nextElementSibling
  endEdit(draft)
  element.remove()
  draft.version += 1
  const target = editableElementOf(next)
  if (target) beginEdit(draft, target)
  return target
}

/** Family, Size and Weight: var(--deck-…) on the whole element; null clears it. */
export function setFont(draft: DeckDraft, element: Element, field: FontField, token: string | null): void {
  const fonts = readFontStyle(element)
  if (token === null) fonts.delete(FONT_FIELDS[field])
  else fonts.set(FONT_FIELDS[field], token)
  if (fonts.size === 0) element.removeAttribute("style")
  else element.setAttribute("style", [...fonts].map(([property, value]) => `${property}:var(${value})`).join(";"))
  draft.version += 1
}

export type FontOption = { token: string; label: string }

function words(suffix: string): string {
  return suffix.split("-").map((word) => word.charAt(0).toUpperCase() + word.slice(1)).join(" ")
}

/** The deck's own tokens for each font field, named from the deck: Sans, 16 px, Bold. */
export function fontOptions(tokens: ReadonlyMap<string, string>): Record<FontField, FontOption[]> {
  const options: Record<FontField, FontOption[]> = { family: [], size: [], weight: [] }
  for (const [token, value] of tokens) {
    if (token.startsWith("--deck-font-")) options.family.push({ token, label: words(token.slice("--deck-font-".length)) })
    else if (token.startsWith("--deck-size-")) options.size.push({ token, label: value.replace(/^(\d+(?:\.\d+)?)px$/, "$1 px") })
    else if (token.startsWith("--deck-weight-")) options.weight.push({ token, label: words(token.slice("--deck-weight-".length)) })
  }
  return options
}
