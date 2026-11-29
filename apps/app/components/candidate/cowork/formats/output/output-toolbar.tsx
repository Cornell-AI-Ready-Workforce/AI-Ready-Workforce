"use client"

import { type FocusEvent, type ReactNode, useCallback, useState, useSyncExternalStore } from "react"
import { BoldIcon, ItalicIcon, ListMinusIcon, ListPlusIcon, Rows3Icon, Trash2Icon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

import { type PreparedContextSelection } from "@/components/candidate/cowork/context-selection"
import { deckCaret, deckRangeLines, type DeckSelection, resolveDeckRange } from "@/components/candidate/cowork/deck-selection"
import { rangeHasMark } from "@/components/candidate/cowork/inline-edit"
import {
  ASSUMED_BUBBLE_SIZE,
  type Box,
  type BubbleSize,
  placeBubble,
  plainLine,
  type SelectionLine,
  visiblePane,
} from "@/components/candidate/cowork/selection-toolbar"
import { OUTPUT_TEXT_ELEMENTS } from "./output-document"
import { bodyRowOf, canAddSibling, canDeleteRow, canDeleteSibling, outputEditableOf } from "./output-editor"

/** What the toolbar shows for the caret or selection, read from the DOM. */
export type OutputBubble = {
  elementId: string
  // A selection of text in one element: Add to chat, Bold and Italic.
  selection: DeckSelection | null
  lines: SelectionLine[]
  visible: Box
  marks: { strong: boolean; em: boolean }
  // Add item and Delete item, in a list item; Add row and Delete row, in a body row.
  item: { remove: boolean } | null
  row: { remove: boolean } | null
}

function intersect(a: Box, b: Box): Box {
  return { left: Math.max(a.left, b.left), right: Math.min(a.right, b.right), top: Math.max(a.top, b.top), bottom: Math.min(a.bottom, b.bottom) }
}

function inside(line: SelectionLine, box: DOMRect): boolean {
  return line.bottom > box.top && line.top < box.bottom && line.left + line.width > box.left && line.left < box.right
}

// Serialized so useSyncExternalStore compares snapshots by value.
function readBubble(root: ShadowRoot | null, editable: boolean, slide: number | null): string {
  if (!root) return ""
  const selection = root.ownerDocument.getSelection()
  const caret = deckCaret(root, selection)
  const preview = root.host.closest("[data-output-preview]")
  const view = root.ownerDocument.defaultView
  if (!caret || !preview || !view) return ""
  // A selection of text in one element, or a caret (for the item and row controls).
  const resolved = caret.collapsed ? null : resolveDeckRange(root, caret, OUTPUT_TEXT_ELEMENTS)
  const target = resolved
    ? root.querySelector(`[data-id="${resolved.elementId}"]`)
    : caret.collapsed ? outputEditableOf(caret.startContainer) : null
  if (!target || (slide !== null && Number(target.closest("section[data-slide]")?.getAttribute("data-slide")) !== slide)) return ""
  const row = editable ? bodyRowOf(target) : null
  const item = editable && target.localName === "li" ? target : null
  if (!resolved && !row && !item) return ""
  const frame = slide !== null ? root.querySelector("section[data-deck-current]")?.getBoundingClientRect() : (root.host as Element).getBoundingClientRect()
  if (!frame) return ""
  const lines = (resolved ? deckRangeLines(root, caret) : [target.getBoundingClientRect()]).map(plainLine).filter((line) => inside(line, frame))
  const bubble: OutputBubble = {
    elementId: target.getAttribute("data-id") ?? "",
    selection: resolved,
    lines,
    visible: intersect(visiblePane(preview, view), { left: frame.left, right: frame.right, top: frame.top, bottom: frame.bottom }),
    marks: {
      strong: Boolean(resolved && rangeHasMark(caret, "strong", target)),
      em: Boolean(resolved && rangeHasMark(caret, "em", target)),
    },
    item: item && canAddSibling(item) ? { remove: canDeleteSibling(item) } : null,
    row: row ? { remove: canDeleteRow(row) } : null,
  }
  return JSON.stringify(bubble)
}

/** The toolbar's state: what is selected (through useSyncExternalStore, not an Effect), its size and its place. */
export function useOutputBubble({
  root,
  editable,
  slide,
  version,
  offersChat,
}: {
  root: ShadowRoot | null
  editable: boolean
  // The deck's current slide; null for a document or an email.
  slide: number | null
  version: number
  offersChat: boolean
}) {
  const [measured, setMeasured] = useState<Record<string, BubbleSize>>({})
  // A toolbar the candidate tabbed into stays where it was, for this draft version.
  const [pinned, setPinned] = useState<{ version: number; snapshot: string } | null>(null)
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (!root) return () => {}
      const ownerDocument = root.ownerDocument
      const ownerWindow = ownerDocument.defaultView
      const observer = new ResizeObserver(onChange)
      observer.observe(root.host)
      ownerDocument.addEventListener("selectionchange", onChange)
      ownerWindow?.addEventListener("resize", onChange)
      ownerWindow?.addEventListener("scroll", onChange, true)
      // A scroll inside the shadow root (a slide's own) does not leave it.
      root.addEventListener("scroll", onChange, true)
      return () => {
        observer.disconnect()
        ownerDocument.removeEventListener("selectionchange", onChange)
        ownerWindow?.removeEventListener("resize", onChange)
        ownerWindow?.removeEventListener("scroll", onChange, true)
        root.removeEventListener("scroll", onChange, true)
      }
    },
    [root],
  )
  const live = useSyncExternalStore(subscribe, () => readBubble(root, editable, slide), () => "")
  const snapshot = live || (pinned?.version === version ? pinned.snapshot : "")
  const bubble = snapshot ? (JSON.parse(snapshot) as OutputBubble) : null
  const addToChat = Boolean(bubble?.selection && offersChat)
  const kind = `${addToChat ? "add" : ""}:${bubble?.selection && editable ? "marks" : ""}:${bubble?.item ? "item" : ""}:${bubble?.row ? "row" : ""}`
  const size = measured[kind]
  const place = bubble && size ? placeBubble(bubble.lines, bubble.visible, size) : null
  const prepared: PreparedContextSelection | null = bubble?.selection && place
    ? {
        segments: [{
          textNodeId: bubble.selection.elementId,
          startUtf16: bubble.selection.startUtf16,
          endUtf16: bubble.selection.endUtf16,
          quote: bubble.selection.quote,
        }],
        position: place,
      }
    : null
  const measure = useCallback(
    (bar: HTMLDivElement | null) => {
      if (!bar) return
      const box = bar.getBoundingClientRect()
      const next = box.width > 0 && box.height > 0 ? { width: box.width, height: box.height } : ASSUMED_BUBBLE_SIZE
      setMeasured((current) => (current[kind] ? current : { ...current, [kind]: next }))
    },
    [kind],
  )
  const keepWhileFocused = {
    onFocus: () => setPinned(snapshot ? { version, snapshot } : null),
    onBlur: (event: FocusEvent<HTMLDivElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setPinned(null)
    },
  }
  const shown = Boolean(bubble && (addToChat || (editable && (bubble.selection || bubble.item || bubble.row))))
  return { bubble: shown ? bubble : null, addToChat, size, place, prepared, measure, keepWhileFocused, unpin: () => setPinned(null) }
}

export type OutputToolbarAction = "strong" | "em" | "item-add" | "item-delete" | "row-add" | "row-delete"

const ICON_BUTTON = "aria-pressed:bg-[var(--color-accent-tint-hi)] aria-pressed:text-[var(--color-accent)]"

function ToolbarButton({ label, pressed, disabled, onClick, children }: {
  label: string
  pressed?: boolean
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <Button
      type="button"
      variant="quiet"
      size="icon-xs"
      aria-label={label}
      aria-pressed={pressed}
      disabled={disabled}
      onPointerDown={(event) => event.preventDefault()}
      onClick={onClick}
      className={ICON_BUTTON}
    >
      {children}
    </Button>
  )
}

function Separator() {
  return <span aria-hidden="true" className="mx-1 h-[18px] w-px bg-[var(--color-border-default)]" />
}

// The selection toolbar, as in the mock-up: Add to chat, then Bold and Italic
// on an editable file, then the list item or table row controls.
export function OutputToolbar({ bubble, editable, action, onAction, position, measuring = false, onMeasure, focusHandlers, onEscape }: {
  bubble: OutputBubble
  editable: boolean
  // Add to chat, when it is offered.
  action: ReactNode
  onAction: (action: OutputToolbarAction) => void
  position: { left: number; top: number }
  // The measuring copy: rendered once, hidden and inert, to size the toolbar.
  measuring?: boolean
  onMeasure?: (bar: HTMLDivElement | null) => void
  focusHandlers?: { onFocus: () => void; onBlur: (event: FocusEvent<HTMLDivElement>) => void }
  // Escape returns focus to the page; the file stays open.
  onEscape?: () => void
}) {
  const marks = editable && bubble.selection !== null
  const groups = [
    action,
    marks ? (
      <span key="marks" className="flex items-center gap-0.5">
        <ToolbarButton label="Bold" pressed={bubble.marks.strong} onClick={() => onAction("strong")}><BoldIcon aria-hidden="true" /></ToolbarButton>
        <ToolbarButton label="Italic" pressed={bubble.marks.em} onClick={() => onAction("em")}><ItalicIcon aria-hidden="true" /></ToolbarButton>
      </span>
    ) : null,
    bubble.item ? (
      <span key="item" className="flex items-center gap-0.5">
        <ToolbarButton label="Add item" onClick={() => onAction("item-add")}><ListPlusIcon aria-hidden="true" /></ToolbarButton>
        <ToolbarButton label="Delete item" disabled={!bubble.item.remove} onClick={() => onAction("item-delete")}><ListMinusIcon aria-hidden="true" /></ToolbarButton>
      </span>
    ) : null,
    bubble.row ? (
      <span key="row" className="flex items-center gap-0.5">
        <ToolbarButton label="Add row" onClick={() => onAction("row-add")}><Rows3Icon aria-hidden="true" /></ToolbarButton>
        <ToolbarButton label="Delete row" disabled={!bubble.row.remove} onClick={() => onAction("row-delete")}><Trash2Icon aria-hidden="true" /></ToolbarButton>
      </span>
    ) : null,
  ].filter(Boolean)
  return (
    <div
      ref={onMeasure}
      role={measuring ? undefined : "toolbar"}
      aria-label={measuring ? undefined : "Selection"}
      aria-hidden={measuring || undefined}
      inert={measuring || undefined}
      data-output-toolbar={measuring ? "measuring" : ""}
      className={cn(
        "fixed z-40 flex items-center gap-0.5 rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-1 shadow-[var(--shadow-ambient)]",
        measuring && "pointer-events-none invisible",
      )}
      style={{ left: position.left, top: position.top }}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !onEscape) return
        event.preventDefault()
        event.stopPropagation()
        onEscape()
      }}
      {...focusHandlers}
    >
      {groups.flatMap((group, index) => (index === 0 ? [group] : [<Separator key={`separator-${index}`} />, group]))}
    </div>
  )
}
