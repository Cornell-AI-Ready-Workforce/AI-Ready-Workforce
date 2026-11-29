"use client"

import { type ReactNode, useRef, useState, useSyncExternalStore } from "react"

import { Button } from "@/components/ui/button"
import type { CandidateWorkspaceContextItemCreateInput } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

import { toolbarPosition } from "./selection-toolbar"

type ContextSelectionSourceIdentity = {
  sourceKind: CandidateWorkspaceContextItemCreateInput["source_kind"]
  sourceId: string
  sourceRevisionId: string | null
}

export type ContextSelectionSource = ContextSelectionSourceIdentity & (
  | {
      selectionMode: "document"
      sourceContentHash: string
    }
  | {
      selectionMode: "plain"
      sourceContentHash?: string
      sourceText: string
      textNodeId: "content" | "message-body"
    }
  // A source_html_v1 selection: the quote itself, without a position.
  | {
      selectionMode: "quote"
      sourceContentHash: string
    }
)

export type PreparedContextSelection = {
  segments: Array<{
    textNodeId: string
    startUtf16: number
    endUtf16: number
    quote: string
  } | { quote: string }>
  // The toolbar's top-left corner, or with `centered` its top-centre point.
  position: { left: number; top: number; centered?: true }
}

export type AddWorkspaceContext = (
  input: CandidateWorkspaceContextItemCreateInput,
) => Promise<unknown>

async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("")
}

function containsSelectionNode(root: HTMLElement, node: Node | null): boolean {
  return Boolean(node && (node === root || root.contains(node)))
}

// A click or a key anywhere, outside the surface too, changes the document's
// selection. useSyncExternalStore, not an Effect, subscribes to it.
function subscribeToSelection(onChange: () => void): () => void {
  document.addEventListener("selectionchange", onChange)
  return () => document.removeEventListener("selectionchange", onChange)
}

// False once the selection is cleared, collapsed or moved. A refresh that
// replaces the selected text collapses the selection and the stored copy to the
// same point, so a collapsed range never counts as the same selection.
function isCurrentSelection(range: Range): boolean {
  const selected = window.getSelection()
  if (!selected || selected.rangeCount !== 1) return false
  const current = selected.getRangeAt(0)
  if (current.collapsed || range.collapsed) return false
  return current.compareBoundaryPoints(Range.START_TO_START, range) === 0
    && current.compareBoundaryPoints(Range.END_TO_END, range) === 0
}

function selectionPosition(range: Range): PreparedContextSelection["position"] {
  return toolbarPosition(
    typeof range.getClientRects === "function"
      ? Array.from(range.getClientRects()).filter((rect) => rect.width > 0)
      : [],
  )
}

function offsetWithin(element: HTMLElement, node: Node, offset: number): number {
  const prefix = document.createRange()
  prefix.selectNodeContents(element)
  prefix.setEnd(node, offset)
  return prefix.toString().length
}

function documentSelection(
  root: HTMLElement,
  range: Range,
): PreparedContextSelection | null {
  const segments = Array.from(root.querySelectorAll<HTMLElement>("[data-document-block-id]"))
    .flatMap((block) => {
      try {
        if (!range.intersectsNode(block)) return []
        const intersection = range.cloneRange()
        if (!block.contains(range.startContainer)) intersection.setStart(block, 0)
        if (!block.contains(range.endContainer)) intersection.setEnd(block, block.childNodes.length)
        const quote = intersection.toString()
        if (!quote.trim()) return []
        return [{
          textNodeId: block.dataset.documentBlockId!,
          startUtf16: offsetWithin(block, intersection.startContainer, intersection.startOffset),
          endUtf16: offsetWithin(block, intersection.endContainer, intersection.endOffset),
          quote,
        }]
      } catch {
        return []
      }
    })
  if (segments.length === 0) return null
  return { segments, position: selectionPosition(range) }
}

function plainSelection(
  sourceText: string,
  textNodeId: "content" | "message-body",
  range: Range,
): PreparedContextSelection | null {
  const quote = range.toString()
  if (!quote.trim()) return null
  const start = sourceText.indexOf(quote)
  if (start < 0 || sourceText.indexOf(quote, start + 1) >= 0) return null
  return {
    segments: [{
      textNodeId,
      startUtf16: start,
      endUtf16: start + quote.length,
      quote,
    }],
    position: selectionPosition(range),
  }
}

export function ContextSelectionAction({
  source,
  selection,
  onAdd,
  onAdded,
  inline = false,
}: {
  source: ContextSelectionSource
  selection: PreparedContextSelection
  onAdd: AddWorkspaceContext
  onAdded: () => void
  // Inside a toolbar that places itself (the deck's selection bubble).
  inline?: boolean
}) {
  const [state, setState] = useState<"ready" | "adding" | "failed">("ready")

  const add = async () => {
    if (state === "adding") return
    setState("adding")
    try {
      const [sourceContentHash, segments] = await Promise.all([
        source.sourceContentHash
          ? Promise.resolve(source.sourceContentHash)
          : sha256(source.selectionMode === "plain" ? source.sourceText : ""),
        Promise.all(selection.segments.map(async (segment) => "textNodeId" in segment
          ? {
              text_node_id: segment.textNodeId,
              start_utf16: segment.startUtf16,
              end_utf16: segment.endUtf16,
              quote_sha256: await sha256(segment.quote),
            }
          : { quote: segment.quote, quote_sha256: await sha256(segment.quote) })),
      ])
      await onAdd({
        context_item_id: crypto.randomUUID(),
        source_kind: source.sourceKind,
        source_id: source.sourceId,
        source_revision_id: source.sourceRevisionId,
        source_content_hash: sourceContentHash,
        segments,
      })
      window.getSelection()?.removeAllRanges()
      onAdded()
    } catch {
      setState("failed")
    }
  }

  const action = (
    <>
      <Button
        type="button"
        variant="dark"
        size="sm"
        disabled={state === "adding"}
        onClick={() => void add()}
      >
        {state === "adding" ? "Adding…" : state === "failed" ? "Try again" : "Add to chat"}
      </Button>
      {state === "failed" ? <span role="alert" className="sr-only">Couldn&apos;t add the selection. Try again.</span> : null}
    </>
  )
  return inline ? (
    <span data-context-selection-action="true" className="contents" onPointerDown={(event) => event.preventDefault()}>
      {action}
    </span>
  ) : (
    <div
      data-context-selection-action="true"
      className={cn(
        "fixed z-50 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-1 shadow-[var(--shadow-deep)]",
        selection.position.centered && "-translate-x-1/2",
      )}
      style={{ left: selection.position.left, top: selection.position.top }}
      onPointerDown={(event) => event.preventDefault()}
    >
      {action}
    </div>
  )
}

export function ContextSelectionSurface({
  source,
  onAdd,
  children,
}: {
  source: ContextSelectionSource
  onAdd: AddWorkspaceContext
  children: ReactNode
}) {
  const rootRef = useRef<HTMLDivElement | null>(null)
  // The prepared selection and a copy of the range it was read from.
  const [prepared, setPrepared] = useState<{ selection: PreparedContextSelection; range: Range } | null>(null)
  // The toolbar shows only while its own selection is the document's selection.
  const shown = useSyncExternalStore(
    subscribeToSelection,
    () => (prepared && isCurrentSelection(prepared.range) ? prepared.selection : null),
    () => null,
  )

  const capture = (target: EventTarget | null) => {
    if (target instanceof Element && target.closest("[data-context-selection-action]")) return
    const root = rootRef.current
    const selected = window.getSelection()
    if (
      !root ||
      !selected ||
      selected.rangeCount !== 1 ||
      selected.isCollapsed ||
      !containsSelectionNode(root, selected.anchorNode) ||
      !containsSelectionNode(root, selected.focusNode)
    ) {
      setPrepared(null)
      return
    }
    const range = selected.getRangeAt(0)
    const selection = source.selectionMode === "plain"
      ? plainSelection(source.sourceText, source.textNodeId, range)
      : documentSelection(root, range)
    setPrepared(selection ? { selection, range: range.cloneRange() } : null)
  }

  return (
    <div
      ref={rootRef}
      onPointerUp={(event) => capture(event.target)}
      onKeyUp={(event) => capture(event.target)}
    >
      {children}
      {shown ? (
        <ContextSelectionAction
          source={source}
          selection={shown}
          onAdd={onAdd}
          onAdded={() => setPrepared(null)}
        />
      ) : null}
    </div>
  )
}
