"use client"

import { useCallback, useRef, useState, useSyncExternalStore } from "react"

import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import {
  type AddWorkspaceContext,
  ContextSelectionAction,
  type ContextSelectionSource,
  type PreparedContextSelection,
} from "@/components/candidate/cowork/context-selection"
import { normalizeQuote, sourceSelectionPosition } from "@/components/candidate/cowork/formats/source-quote"
import { SourceFrame, type SourceFrameQuote, type SourceFrameSelection } from "@/components/candidate/cowork/source-frame"

/**
 * A source_html_v1 source (read-only, no Save) in its sandboxed frame. A
 * selection in the frame offers Add to chat, which creates a quote context
 * item: the normalized quote and its hash, without a position.
 */
export function SourceView({
  artifact,
  onAddContext,
}: {
  artifact: CandidateWorkspaceArtifact
  onAddContext?: AddWorkspaceContext
}) {
  const wrapper = useRef<HTMLDivElement | null>(null)
  // useSyncExternalStore, not an Effect, subscribes to the page's scrolls and resizes.
  const subscribe = useCallback((onChange: () => void) => {
    const bump = () => onChange()
    const ownerWindow = wrapper.current?.ownerDocument.defaultView ?? window
    const observer = new ResizeObserver(bump)
    if (wrapper.current) observer.observe(wrapper.current)
    ownerWindow.addEventListener("scroll", bump, true)
    ownerWindow.addEventListener("resize", bump)
    return () => {
      observer.disconnect()
      ownerWindow.removeEventListener("scroll", bump, true)
      ownerWindow.removeEventListener("resize", bump)
    }
  }, [])
  // The state setter is stable, so the frame's bridge stays attached across renders.
  const [received, setReceived] = useState<SourceFrameQuote | null>(null)
  // A scroll or resize keeps the selection and places its toolbar again from the
  // frame's current rect. Serialized so snapshots compare by value.
  const placed = useSyncExternalStore(subscribe, () => JSON.stringify(received?.place() ?? null), () => "null")
  const selection = JSON.parse(placed) as SourceFrameSelection | null
  const revision = artifact.latest_revision
  const body = typeof revision?.content === "string" ? revision.content : ""
  const source: ContextSelectionSource | null = revision && onAddContext
    ? {
        sourceKind: "artifact_revision",
        sourceId: artifact.artifact_id,
        sourceRevisionId: revision.revision_id,
        sourceContentHash: revision.content_hash,
        selectionMode: "quote",
      }
    : null
  const quote = selection ? normalizeQuote(selection.quote) : ""
  const position = selection && quote ? sourceSelectionPosition(selection) : null
  const prepared: PreparedContextSelection | null = position ? { segments: [{ quote }], position } : null
  return (
    <div ref={wrapper} className="h-full">
      <SourceFrame title={artifact.title} body={body} profile={revision?.profile ?? null} onSelectionChange={source ? setReceived : undefined} className="h-full" />
      {prepared && source && onAddContext ? (
        <ContextSelectionAction
          key={quote}
          source={source}
          selection={prepared}
          onAdd={onAddContext}
          onAdded={() => setReceived(null)}
        />
      ) : null}
    </div>
  )
}
