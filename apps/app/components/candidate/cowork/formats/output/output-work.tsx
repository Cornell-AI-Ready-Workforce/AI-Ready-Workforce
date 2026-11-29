"use client"

import { DeckParallelEdits } from "@/components/candidate/cowork/deck-editor-host"
import { DeckConflictView } from "@/components/candidate/cowork/deck-preview"
import { DeckSaveRow } from "@/components/candidate/cowork/save-row"
import type { FormatWorkProps } from "@/components/candidate/cowork/formats/work-props"
import { outputEmailDate } from "./output-document"
import { OutputPreview } from "./output-view"

// The output_html_v1 format's Work view (Preview for the deck profile): the
// type-on-page editor, its Save row while the draft is dirty, the conflict
// view with Return to editor, and what Return to editor could not place.
export function OutputWork({ artifact, draft, tourDemo, onDraftCancel }: FormatWorkProps) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const host = draft.outputHost
  const { conflict, status } = host
  const error = status.state === "failed" ? status.error : null
  const date = outputEmailDate((host.baseRevision ?? artifact.latest_revision)?.created_at)
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      {conflict && host.canEdit ? (
        <DeckConflictView
          loading={host.loadingLatest}
          error={error}
          onReturn={host.returnToEditor}
          onLoadLatest={host.canReadLatest ? () => void host.loadLatest() : undefined}
        >
          <OutputPreview view={host.conflictView} contextSource={null} date={outputEmailDate(conflict.created_at)} />
        </DeckConflictView>
      ) : null}
      {host.parallel.length + host.unresolved.length > 0 && !conflict
        ? <DeckParallelEdits parallel={host.parallel} unresolved={host.unresolved} />
        : null}
      <OutputPreview
        view={host.view}
        contextSource={host.contextSource}
        onAddContext={host.onAddContext}
        editable={host.canEdit && !host.saveBlocked}
        tourDemo={tourDemo}
        date={date}
        showOverflow
        footer={host.canEdit && host.dirty && !conflict ? (
          <DeckSaveRow
            saving={host.saving}
            failed={status.state === "failed"}
            error={error}
            // Unresolved changes alone leave nothing to save; Cancel discards them.
            // The tour's draft is never saved.
            disabled={host.saveBlocked || !host.draftDirty || tourDemo}
            onCancel={() => {
              host.cancel()
              onDraftCancel?.()
            }}
            onSave={() => void host.save()}
          />
        ) : null}
      />
    </div>
  )
}
