"use client"

import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import { ArtifactPreview } from "@/components/candidate/cowork/artifact-preview"
import { type AddWorkspaceContext, ContextSelectionSurface, type ContextSelectionSource } from "@/components/candidate/cowork/context-selection"
import { CancelDraftButton } from "@/components/candidate/cowork/save-row"
import { artifactContentText, type FileDraft } from "@/components/candidate/cowork/use-file-draft"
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
    return <ContextPreview artifact={artifact} content={savedContent} markdownSource={markdownSource} contextSource={contextSource} onAddContext={onAddContext} />
  }
  if (conflict) {
    return (
      <ConflictView
        draftContent={draftContent}
        latestContent={artifactContentText(conflict.content)}
        loadingLatest={loadingLatest}
        saveError={saveError}
        onKeepDraft={keepDraft}
        onLoadLatest={onReadLatestArtifact ? loadLatest : undefined}
      />
    )
  }
  return (
    <>
      {plainMarkdownEditable && !markdownSource && !tourDemo ? (
        // Formatted Work shows the draft; only saved Work offers Add to chat.
        <div className="min-h-0 flex-1 overflow-auto ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
          <ContextPreview artifact={artifact} content={draftContent} markdownSource={markdownSource} contextSource={dirty ? null : contextSource} onAddContext={onAddContext} />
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
      <TextSaveRow
        saveState={saveState}
        saveError={saveError}
        savedRevisionNumber={artifact.latest_revision?.revision_number}
        dirty={dirty}
        saveBlocked={restoreRunning || tourDemo}
        onSave={() => void save()}
        onDiscard={() => {
          cancelLegacyDraft()
          onDraftCancel?.()
        }}
      />
    </>
  )
}

// The rendered file, with Add to chat when the file has a context source.
function ContextPreview({
  artifact,
  content,
  markdownSource,
  contextSource,
  onAddContext,
}: {
  artifact: CandidateWorkspaceArtifact
  content: string
  markdownSource: boolean
  contextSource: ContextSelectionSource | null
  onAddContext?: AddWorkspaceContext
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const preview = <ArtifactPreview artifact={artifact} content={content} markdownSource={markdownSource} />
  return contextSource && onAddContext ? (
    <ContextSelectionSurface source={contextSource} onAdd={onAddContext}>
      {preview}
    </ContextSelectionSurface>
  ) : preview
}

// A save refused because a newer revision exists: the draft beside the latest
// saved version, and the two ways back to one editor.
function ConflictView({
  draftContent,
  latestContent,
  loadingLatest,
  saveError,
  onKeepDraft,
  onLoadLatest,
}: {
  draftContent: string
  latestContent: string
  loadingLatest: boolean
  saveError: string | null
  onKeepDraft: () => void
  onLoadLatest?: () => Promise<void>
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  return (
    <div role="alert" className="min-h-0 overflow-auto rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4">
      <div className="grid gap-3 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-[15px] font-medium">Your draft</h3>
          <Textarea aria-label="Conflicting draft" readOnly value={draftContent} className="min-h-48 resize-none whitespace-pre-wrap font-mono text-[14px]" />
        </div>
        <div>
          <h3 className="mb-2 text-[15px] font-medium">Latest saved version</h3>
          <Textarea aria-label="Latest saved content" readOnly value={latestContent} className="min-h-48 resize-none whitespace-pre-wrap font-mono text-[14px]" />
        </div>
      </div>
      <div className="mt-4 flex gap-2">
        <Button autoFocus type="button" variant="neutral" disabled={loadingLatest} onClick={onKeepDraft}>Return to editor</Button>
        {onLoadLatest ? (
          <Button type="button" variant="dark" disabled={loadingLatest} onClick={() => void onLoadLatest()}>
            {loadingLatest ? "Loading…" : "Load latest"}
          </Button>
        ) : null}
      </div>
      {saveError ? <p className="mt-3 text-[14px] text-[var(--color-heading)]">{saveError}</p> : null}
    </div>
  )
}

// The editor's save status, then Save and Cancel.
function TextSaveRow({
  saveState,
  saveError,
  savedRevisionNumber,
  dirty,
  saveBlocked,
  onSave,
  onDiscard,
}: {
  saveState: FileDraft["saveState"]
  saveError: string | null
  savedRevisionNumber: number | undefined
  dirty: boolean
  // A restore is running, or the draft is the tour's.
  saveBlocked: boolean
  onSave: () => void
  onDiscard: () => void
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const saving = saveState === "saving"
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div aria-live="polite" className="text-[14px] text-[var(--color-body)]">
        {saving ? "Saving revision…" : null}
        {saveState === "saved" ? `Saved as revision ${savedRevisionNumber}` : null}
        {saveError ? <span role="alert">{saveError}</span> : null}
      </div>
      {/* Save comes before Cancel in focus order and stays focusable while it cannot save, as in DeckSaveRow; on screen Cancel stays left. */}
      <div className="flex flex-row-reverse gap-2">
        <Button type="button" variant="dark" disabled={!dirty || saving || saveBlocked} focusableWhenDisabled onClick={onSave}>
          {saveState === "failed" ? "Retry Save" : "Save"}<span className="sr-only"> (Ctrl+S or Cmd+S)</span>
        </Button>
        <CancelDraftButton disabled={!dirty || saving} onDiscard={onDiscard} />
      </div>
    </div>
  )
}
