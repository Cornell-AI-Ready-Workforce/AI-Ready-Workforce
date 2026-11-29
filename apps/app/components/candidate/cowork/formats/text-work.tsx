"use client"

import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"

import { ArtifactPreview } from "@/components/candidate/cowork/artifact-preview"
import { ContextSelectionSurface } from "@/components/candidate/cowork/context-selection"
import { CancelDraftButton } from "@/components/candidate/cowork/save-row"
import { artifactContentText } from "@/components/candidate/cowork/use-file-draft"
import type { FormatWorkProps } from "./work-props"

// The text, csv, json, workbook, html_text and binary formats' Work view: the
// text editor with its conflict view when the candidate can save a string
// body, otherwise the rendered file (L148: formatted Markdown with a Source or
// Edit switch).
export function TextWork({
  artifact,
  title,
  draft,
  saves,
  contextSource,
  markdownSource,
  tourDemo,
  textEditorRef,
  onReadLatestArtifact,
  onAddContext,
  onDraftCancel,
}: FormatWorkProps) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const {
    savedContent,
    saveState,
    saveError,
    conflict,
    loadingLatest,
    restoreRunning,
    draftContent,
    dirty,
    canEditLegacy,
    plainMarkdownEditable,
    applyLegacyDraft,
    cancelLegacyDraft,
  } = draft
  const { save, keepDraft, loadLatest } = saves
  if (!canEditLegacy) {
    return contextSource && onAddContext ? (
      <ContextSelectionSurface source={contextSource} onAdd={onAddContext}>
        <ArtifactPreview artifact={artifact} content={savedContent} markdownSource={markdownSource} />
      </ContextSelectionSurface>
    ) : <ArtifactPreview artifact={artifact} content={savedContent} markdownSource={markdownSource} />
  }
  return (
    <>
      {conflict ? (
        <div role="alert" className="min-h-0 overflow-auto rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4">
          <div className="grid gap-3 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-[15px] font-medium">Your draft</h3>
              <Textarea aria-label="Conflicting draft" readOnly value={draftContent} className="min-h-48 resize-none whitespace-pre-wrap font-mono text-[14px]" />
            </div>
            <div>
              <h3 className="mb-2 text-[15px] font-medium">Latest saved version</h3>
              <Textarea aria-label="Latest saved content" readOnly value={artifactContentText(conflict.content)} className="min-h-48 resize-none whitespace-pre-wrap font-mono text-[14px]" />
            </div>
          </div>
          <div className="mt-4 flex gap-2">
            <Button autoFocus type="button" variant="neutral" disabled={loadingLatest} onClick={keepDraft}>Return to editor</Button>
            {onReadLatestArtifact ? (
              <Button type="button" variant="dark" disabled={loadingLatest} onClick={() => void loadLatest()}>
                {loadingLatest ? "Loading…" : "Load latest"}
              </Button>
            ) : null}
          </div>
          {saveError ? <p className="mt-3 text-[14px] text-[var(--color-heading)]">{saveError}</p> : null}
        </div>
      ) : (
        <>
          {plainMarkdownEditable && !markdownSource && !tourDemo ? (
            // Formatted Work shows the draft; only saved Work offers Add to chat.
            <div className="min-h-0 flex-1 overflow-auto ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
              {!dirty && contextSource && onAddContext ? (
                <ContextSelectionSurface source={contextSource} onAdd={onAddContext}>
                  <ArtifactPreview artifact={artifact} content={draftContent} />
                </ContextSelectionSurface>
              ) : <ArtifactPreview artifact={artifact} content={draftContent} />}
            </div>
          ) : (
            <Textarea
              ref={textEditorRef}
              aria-label={`Work for ${title}`}
              data-output-body=""
              // The tour focuses the editor before its edit step starts;
              // a Markdown Output mounts its editor only when it starts.
              autoFocus={tourDemo}
              value={draftContent}
              disabled={saveState === "saving" || restoreRunning}
              onChange={(event) => applyLegacyDraft(event.target.value)}
              className="min-h-0 flex-1 resize-none whitespace-pre font-mono text-[14px] leading-[1.55]"
              spellCheck={false}
            />
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div aria-live="polite" className="text-[14px] text-[var(--color-body)]">
              {saveState === "saving" ? "Saving revision…" : null}
              {saveState === "saved" ? `Saved as revision ${artifact.latest_revision?.revision_number}` : null}
              {saveError ? <span role="alert">{saveError}</span> : null}
            </div>
            {/* Save comes before Cancel in focus order and stays focusable while it cannot save, as in DeckSaveRow; on screen Cancel stays left. */}
            <div className="flex flex-row-reverse gap-2">
              <Button type="button" variant="dark" disabled={!dirty || saveState === "saving" || restoreRunning || tourDemo} focusableWhenDisabled onClick={() => void save()}>
                {saveState === "failed" ? "Retry Save" : "Save"}<span className="sr-only"> (Ctrl+S or Cmd+S)</span>
              </Button>
              <CancelDraftButton disabled={!dirty || saveState === "saving"} onDiscard={() => {
                cancelLegacyDraft()
                onDraftCancel?.()
              }} />
            </div>
          </div>
        </>
      )}
    </>
  )
}
