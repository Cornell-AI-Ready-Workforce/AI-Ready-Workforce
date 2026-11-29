"use client"

// The frontend format registry's React half (architecture/workspace-formats.md
// § Frontend registry): for each server format ID, its Work view (the Work or
// Preview tab, with the editor where there is one) and its History body. The
// data half, draft adapter and anchor, is format-spec.ts.

import type { ComponentType } from "react"

import type { CandidateWorkspaceArtifactRevision, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"
import { readOutput } from "@/lib/aiw/output-html/sanitize"
import type { WorkspaceFormat } from "@/lib/aiw/workspace-artifact-types"

import { type AddWorkspaceContext, ContextSelectionSurface, type ContextSelectionSource } from "@/components/candidate/cowork/context-selection"
import { DeckEditorHost } from "@/components/candidate/cowork/deck-editor-host"
import { DeckPreview, useDeckView } from "@/components/candidate/cowork/deck-preview"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import { DocumentWork } from "./document-work"
import { useOutputView } from "./output/output-view-state"
import { OutputPreview } from "./output/output-view"
import { outputEmailDate } from "./output/output-document"
import { outputTextLines } from "./output/output-text-lines"
import { OutputWork } from "./output/output-work"
import { SourceView } from "./source-view"
import { TextWork } from "./text-work"
import type { FormatWorkProps } from "./work-props"

export type FormatHistoryProps = {
  revision: CandidateWorkspaceArtifactRevision
  document: CandidateWorkspaceDocumentV1 | null
  // The revision's Add to chat identity, by the format's anchor.
  source: ContextSelectionSource | null
  onAddContext?: AddWorkspaceContext
  // Trusted rules for an output page in History's compare panes (L628).
  pageCss?: string
}

export const PURGED_BODY_COPY = "Revision body is no longer available under the retention policy."

function DeckWork({ draft, tourDemo, onDraftCancel }: FormatWorkProps) {
  return <DeckEditorHost host={draft.deckHost} tourDemo={tourDemo} onCancel={onDraftCancel} />
}

function SourceWork({ artifact, onAddContext }: FormatWorkProps) {
  return <SourceView artifact={artifact} onAddContext={onAddContext} />
}

function PurgedWork() {
  return <p className="text-[14px] text-[var(--color-muted)]">{PURGED_BODY_COPY}</p>
}

// A text or document revision: the document view, or the text as written.
function TextHistory({ revision, document, source, onAddContext }: FormatHistoryProps) {
  const body = document
    ? <WorkspaceDocumentView document={document} />
    : <pre className="whitespace-pre-wrap font-mono">{String(revision.content)}</pre>
  return source && onAddContext
    ? <ContextSelectionSurface source={source} onAdd={onAddContext}>{body}</ContextSelectionSurface>
    : body
}

// A deck revision reads as the deck Preview does; its selections carry this
// revision's id and content hash.
function DeckHistory({ revision, source, onAddContext }: FormatHistoryProps) {
  const view = useDeckView(String(revision.content))
  return <DeckPreview view={view} contextSource={source} onAddContext={onAddContext} inlineNotesToggle />
}

// An output revision reads as its Work view does, read-only.
function OutputHistory({ revision, source, onAddContext, pageCss }: FormatHistoryProps) {
  const view = useOutputView(typeof revision.content === "string" ? revision.content : null)
  return <OutputPreview view={view} contextSource={source} onAddContext={onAddContext} date={outputEmailDate(revision.created_at)} inlineNotesToggle pageCss={pageCss} />
}

type FormatViews = {
  Work: ComponentType<FormatWorkProps>
  History: ComponentType<FormatHistoryProps>
  // The lines History counts for a revision's line delta, when not its string body.
  lineText?: (content: unknown) => string | null
}

// An output counts the lines of its text projection (the validator mirror's), not of its HTML.
function outputLineText(content: unknown): string | null {
  const text = typeof content === "string" ? readOutput(content).output?.text : null
  return text ? outputTextLines(text).join("\n") : null
}

const TEXT_VIEWS: FormatViews = { Work: TextWork, History: TextHistory }

const FORMAT_VIEWS: Readonly<Record<WorkspaceFormat, FormatViews>> = {
  text: TEXT_VIEWS,
  csv: TEXT_VIEWS,
  json: TEXT_VIEWS,
  workbook: TEXT_VIEWS,
  html_text: TEXT_VIEWS,
  binary: TEXT_VIEWS,
  document_v1: { Work: DocumentWork, History: TextHistory },
  deck_html_v1: { Work: DeckWork, History: DeckHistory },
  output_html_v1: { Work: OutputWork, History: OutputHistory, lineText: outputLineText },
  // Sources have no History (DESIGN.md § Files, editing, and selection).
  source_html_v1: { Work: SourceWork, History: TextHistory },
  purged_unknown: { Work: PurgedWork, History: TextHistory },
}

export function formatViews(format: WorkspaceFormat): FormatViews {
  return FORMAT_VIEWS[format]
}
