"use client"

import type { ClipboardEvent, KeyboardEvent, MouseEvent } from "react"

import { deckCaret, flattenDeckText } from "@/components/candidate/cowork/deck-selection"
import { insertPlainText, normalizeEditable, toggleMark } from "@/components/candidate/cowork/inline-edit"

import {
  beginEdit,
  bodyRowOf,
  canAddSibling,
  canDeleteSibling,
  deleteRow,
  deleteSibling,
  insertRowAfter,
  insertSiblingAfter,
  outputEditableOf,
  outputElement,
  type OutputDraft,
  recordUndo,
  redoOutput,
  restoreElement,
  touchOutput,
  undoOutput,
} from "./output-editor"
import { OUTPUT_TEXT_ELEMENTS } from "./output-document"
import type { OutputToolbarAction } from "./output-toolbar"

// Events from the page reach the host retargeted; the composed path names the node inside the shadow root.
function pathTarget(event: { nativeEvent: Event }): Node | null {
  const [first] = event.nativeEvent.composedPath()
  return first instanceof Node ? first : null
}

type CaretBox = { left: number; right: number; top: number; bottom: number }

// A caret's box. A caret after a node (a line break, or a cell's last text)
// has no box of its own; a zero-width box at the right end of the node's last
// line stands in for it, as that line can be wider than the pane.
function caretLine(caret: Range): CaretBox | undefined {
  const [line] = caret.getClientRects()
  const before = caret.startContainer.childNodes[caret.startOffset - 1]
  if (line || !before) return line
  const around = caret.cloneRange()
  around.selectNode(before)
  const last = Array.from(around.getClientRects()).at(-1)
  return last && { left: last.right, right: last.right, top: last.top, bottom: last.bottom }
}

/**
 * Scrolls the page host so a caret is inside its box, as the browser does
 * after it types: a paste writes its text itself, and the browser scrolls
 * nothing for a caret a script places.
 */
export function revealCaret(host: Element, caret: Range): void {
  const line = caretLine(caret)
  if (!line) return
  const frame = host.getBoundingClientRect()
  const left = frame.left + host.clientLeft
  const top = frame.top + host.clientTop
  const past = (start: number, end: number, from: number, size: number) =>
    start < from ? start - from : end > from + size ? end - from - size : 0
  const x = past(line.left, line.right, left, host.clientWidth)
  const y = past(line.top, line.bottom, top, host.clientHeight)
  if (x || y) host.scrollBy({ left: x, top: y, behavior: "instant" })
}

// The caret in the element being edited, if the selection is one.
export function editingCaret(root: ShadowRoot): Range | null {
  const caret = deckCaret(root, root.ownerDocument.getSelection())
  return caret?.collapsed && outputEditableOf(caret.startContainer)?.getAttribute("contenteditable") === "true" ? caret : null
}

// The cell before or after a table cell, in reading order across the rows.
function neighborCell(element: Element, step: 1 | -1): Element | null {
  const table = element.matches("td,th") ? element.closest("table") : null
  if (!table) return null
  const cells = Array.from(table.querySelectorAll("td,th")).filter((cell) => cell.closest("table") === table && outputEditableOf(cell) === cell)
  return cells[cells.indexOf(element) + step] ?? null
}

export function focusEnd(element: Element | null): void {
  if (!(element instanceof HTMLElement)) return
  element.focus()
  const selection = element.ownerDocument.getSelection()
  selection?.selectAllChildren(element)
  selection?.collapseToEnd()
}

/**
 * The editor's handlers on the page: each changes the draft through
 * output-editor and then reports the edit. Every change, typing included, is
 * recorded first, so Undo and Redo (the keys, or the browser's Edit menu) step
 * through typing and the editor's own changes together; the browser's own
 * undo never runs, as it knows nothing of the editor's changes.
 */
export function useOutputEditing(
  draft: OutputDraft,
  root: ShadowRoot | null,
  editable: boolean,
  edited: () => void,
  reserved: ReadonlySet<string>,
  // The tour shows this page: Escape ends the tour, not the element's edit.
  tourDemo: boolean,
) {
  const editing = () => (draft.editingId ? outputElement(draft, draft.editingId) : null)
  const fromEditing = (event: { nativeEvent: Event }) => {
    const element = editing()
    const target = pathTarget(event)
    return Boolean(element && target && element.contains(target))
  }
  const inPage = (event: Event) => Boolean(root && event.composedPath().includes(root.host))
  const caret = () => (root ? deckCaret(root, root.ownerDocument.getSelection()) : null)
  // A deck's page never scrolls; its slide box is fixed.
  const reveal = (range: Range) => {
    if (root && draft.document.profile !== "deck") revealCaret(root.host, range)
  }
  // How the edit in progress began (DESIGN.md §5, L743). A click and the
  // tour's edit step show the caret alone. A start from the keyboard (Tab
  // between cells, Escape from the toolbar) also outlines the element in edit. Enter,
  // Backspace, Undo, Redo and the toolbar's actions continue the edit and keep its mark.
  const startedBy = (keyboard: boolean) => root?.host.toggleAttribute("data-output-keyboard", keyboard)
  // The text line a click off every text element of a document or an email
  // puts the caret in (DESIGN.md, L743): under the body, its last element;
  // elsewhere the nearest line, above or below first, then beside. An email's
  // lines are its subject and its body; a click in its header starts no edit.
  const lineNear = (target: Node | null, clientX: number, clientY: number) => {
    const { profile } = draft.document
    if (profile === "deck") return null
    const element = target?.nodeType === 1 ? (target as Element) : target?.parentElement
    if (element?.closest("header[data-email]")) return null
    const body = profile === "email" ? draft.main.querySelector("section[data-body]") : draft.main
    const textOf = (scope: Element | null) => (scope ? Array.from(scope.querySelectorAll(OUTPUT_TEXT_ELEMENTS)).filter((text) => outputEditableOf(text) === text) : [])
    const last = textOf(body).at(-1)
    if (last && clientY > last.getBoundingClientRect().bottom) return last
    const lines = [...(profile === "email" ? textOf(draft.main.querySelector("header[data-email]")).filter((text) => text.getAttribute("data-field") === "subject") : []), ...textOf(body)]
    const gap = (point: number, start: number, end: number) => (point < start ? start - point : point > end ? point - end : 0)
    let nearest: { line: Element; y: number; x: number } | null = null
    for (const line of lines) {
      const box = line.getBoundingClientRect()
      const y = gap(clientY, box.top, box.bottom)
      const x = gap(clientX, box.left, box.right)
      if (!nearest || y < nearest.y || (y === nearest.y && x < nearest.x)) nearest = { line, y, x }
    }
    return nearest?.line ?? null
  }

  // One step back or forward; the caret returns to the element being edited then.
  const travel = (direction: "undo" | "redo") => {
    const editingId = direction === "undo" ? undoOutput(draft) : redoOutput(draft)
    if (editingId === false) return
    edited()
    const element = editingId ? outputElement(draft, editingId) : null
    if (element) {
      beginEdit(draft, element)
      focusEnd(element)
    }
  }

  return {
    fromEditing,
    onClick: (event: MouseEvent<HTMLDivElement>) => {
      // A link in the file never navigates the workspace away.
      event.preventDefault()
      if (!editable) return
      // Any click is a pointer start, a drag that ends off the text included:
      // a toolbar action on its selection then edits with the caret alone.
      startedBy(false)
      const element = outputEditableOf(pathTarget(event))
      if (!element) {
        // A click off the text puts the caret at the end of the line it finds.
        // A drag that selects text and ends there keeps its selection.
        if (caret()?.collapsed === false) return
        const line = lineNear(pathTarget(event), event.clientX, event.clientY)
        if (line) {
          beginEdit(draft, line)
          focusEnd(line)
        }
        return
      }
      if (element.getAttribute("data-id") === draft.editingId) return
      beginEdit(draft, element)
      if (element instanceof HTMLElement) element.focus()
    },
    onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => {
      const key = event.key.toLowerCase()
      const command = event.metaKey || event.ctrlKey
      if (editable && command && (key === "z" || (key === "y" && !event.metaKey)) && inPage(event.nativeEvent)) {
        event.preventDefault()
        travel(key === "y" || event.shiftKey ? "redo" : "undo")
        return
      }
      if (editable && event.altKey && event.key === "F10" && inPage(event.nativeEvent)) {
        // Alt+F10 moves focus to the selection toolbar of an editable page, when it shows.
        const first = root?.host.closest("[data-output-preview]")?.querySelector<HTMLElement>('[data-output-toolbar=""] button:not(:disabled)')
        if (!first) return
        event.preventDefault()
        first.focus()
        return
      }
      const element = editing()
      if (!editable || !element || !fromEditing(event) || event.nativeEvent.isComposing) return
      if (event.key === "Escape") {
        // During the tour, Escape passes on to the tour, which ends.
        if (tourDemo) return
        // Esc restores this element; the file stays open.
        event.preventDefault()
        event.stopPropagation()
        recordUndo(draft)
        restoreElement(draft, element)
        edited()
      } else if (event.key === "Enter" && !event.shiftKey) {
        // Enter adds a paragraph, list item or quote; elsewhere it adds nothing.
        event.preventDefault()
        if (!canAddSibling(element)) return
        recordUndo(draft)
        const sibling = insertSiblingAfter(draft, element, caret(), reserved)
        if (sibling instanceof HTMLElement) sibling.focus()
        edited()
      } else if (event.key === "Backspace" && !event.shiftKey && flattenDeckText(element) === "" && canDeleteSibling(element)) {
        event.preventDefault()
        recordUndo(draft)
        focusEnd(deleteSibling(draft, element))
        edited()
      } else if (event.key === "Tab" && !command && !event.altKey && caret()?.collapsed !== false) {
        // Tab and Shift+Tab move a caret between a table's cells; from the
        // last or first cell, or with a selection, focus leaves the page as
        // the browser moves it.
        const next = neighborCell(element, event.shiftKey ? -1 : 1)
        if (!next) return
        event.preventDefault()
        startedBy(true)
        beginEdit(draft, next)
        focusEnd(next)
        const end = next.ownerDocument.createRange()
        end.selectNodeContents(next)
        end.collapse(false)
        reveal(end)
      } else if (command && ["b", "i", "u"].includes(key)) {
        // The browser's own formatting writes tags outside the contract.
        event.preventDefault()
        const range = caret()
        if (range && !range.collapsed && key !== "u") {
          recordUndo(draft)
          toggleMark(draft, element, range, key === "b" ? "strong" : "em", draft.marks)
          edited()
        }
      }
    },
    // The native beforeinput: typing is recorded before the browser changes the
    // element, and the Edit menu's Undo and Redo run the editor's history.
    onBeforeInput: (event: InputEvent) => {
      if (!editable || !inPage(event)) return
      if (event.inputType === "historyUndo" || event.inputType === "historyRedo") {
        event.preventDefault()
        travel(event.inputType === "historyUndo" ? "undo" : "redo")
        return
      }
      if (draft.editingId) recordUndo(draft, `type:${draft.editingId}`)
    },
    onInput: (event: { nativeEvent: Event }) => {
      const element = editing()
      if (!element || !fromEditing(event)) return
      normalizeEditable(element, draft.marks)
      touchOutput(draft)
      edited()
    },
    onPaste: (event: ClipboardEvent<HTMLDivElement>) => {
      const element = editing()
      if (!element || !fromEditing(event)) return
      event.preventDefault()
      recordUndo(draft)
      const selection = element.ownerDocument.getSelection()
      const after = insertPlainText(draft, element, caret(), event.clipboardData.getData("text/plain"), draft.marks)
      selection?.collapse(after.startContainer, after.startOffset)
      reveal(after)
      edited()
    },
    onDrop: (event: { preventDefault: () => void }) => {
      if (editable) event.preventDefault()
    },
    // The tour's edit step (output-body.ts focusOutputBodyEnd): the caret goes to
    // the end of the last body element, an email's in section[data-body], a
    // document's in main. A deck's last element may sit on a hidden slide.
    focusBodyEnd: () => {
      if (!editable || draft.document.profile === "deck") return
      const body = draft.document.profile === "email" ? draft.main.querySelector("section[data-body]") : draft.main
      const last = body ? Array.from(body.querySelectorAll(OUTPUT_TEXT_ELEMENTS)).filter((element) => outputEditableOf(element) === element).at(-1) : undefined
      if (!last) return
      startedBy(false)
      beginEdit(draft, last)
      focusEnd(last)
    },
    // Escape in the toolbar: focus returns to the element being edited, with its caret or selection.
    resume: () => {
      const element = editing()
      if (!(element instanceof HTMLElement)) return
      startedBy(true)
      const range = caret()
      if (!range || !element.contains(range.commonAncestorContainer)) {
        focusEnd(element)
        return
      }
      const { startContainer, startOffset, endContainer, endOffset } = range
      element.focus()
      element.ownerDocument.getSelection()?.setBaseAndExtent(startContainer, startOffset, endContainer, endOffset)
    },
    // A toolbar action on the element it names.
    act: (action: OutputToolbarAction, elementId: string) => {
      const element = outputElement(draft, elementId)
      const row = element ? bodyRowOf(element) : null
      if (!element || (action.startsWith("row-") && !row)) return
      beginEdit(draft, element)
      const range = caret()
      if ((action === "strong" || action === "em") && (!range || range.collapsed)) return
      recordUndo(draft)
      if (action === "strong" || action === "em") toggleMark(draft, element, range!, action, draft.marks)
      else if (action === "item-add") focusEnd(insertSiblingAfter(draft, element, null, reserved))
      else if (action === "item-delete") focusEnd(deleteSibling(draft, element))
      else if (action === "row-add") {
        const first = insertRowAfter(draft, row!, reserved).firstElementChild
        if (first) {
          beginEdit(draft, first)
          focusEnd(first)
        }
      } else {
        // The caret moves to the row before (or after), so Undo still reaches the page.
        const neighbor = (row!.previousElementSibling ?? row!.nextElementSibling)?.firstElementChild ?? null
        deleteRow(draft, row!)
        if (neighbor && outputEditableOf(neighbor)) {
          beginEdit(draft, neighbor)
          focusEnd(neighbor)
        }
      }
      edited()
    },
  }
}
