"use client"

import { ContextSelectionSurface } from "@/components/candidate/cowork/context-selection"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import { TextWork } from "./text-work"
import type { FormatWorkProps } from "./work-props"

// The document_v1 format's Work view: the rendered document, read-only (L697:
// the format takes no writes). A marker-only body without schema_version shows
// as text (TextWork).
export function DocumentWork(props: FormatWorkProps) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const { artifact, draft, contextSource, onAddContext } = props
  const { savedDocument, declaredDocument } = draft
  if (savedDocument) {
    const source = artifact.status === "source" || artifact.status === "read_only"
    return contextSource && onAddContext ? (
      <ContextSelectionSurface source={contextSource} onAdd={onAddContext}>
        <WorkspaceDocumentView document={savedDocument} source={source} />
      </ContextSelectionSurface>
    ) : <WorkspaceDocumentView document={savedDocument} source={source} />
  }
  return declaredDocument ? (
    <p role="alert" className="rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4 text-[14px] text-[var(--color-heading)]">
      This structured file couldn&apos;t be displayed. Reload the workspace; if it persists, ask the pilot operator for help.
    </p>
  ) : <TextWork {...props} />
}
