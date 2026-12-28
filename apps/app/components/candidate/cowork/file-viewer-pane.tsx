"use client"

import { type KeyboardEvent, type Ref, type RefObject, use, useImperativeHandle, useRef, useState } from "react"
import { XIcon } from "lucide-react"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { artifactBasename } from "@/lib/aiw/cowork-workspace"
import type {
  CandidateWorkspaceArtifactViewInput,
  CandidateWorkspaceArtifactViewMode,
} from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactRevision,
  CandidateWorkspaceArtifactRevisionCreateResponse,
  CandidateWorkspaceArtifactRevisionRestoreInput,
} from "@/lib/aiw/types"

import type { AddWorkspaceContext } from "./context-selection"
import { fileDraftSaves } from "./file-draft-saves"
import { draftAdapter, type DraftAdapter } from "./formats/draft-adapter"
import { FileViewerBody, FileViewStatus, TITLE_BADGE_CLASS } from "./file-viewer-body"
import { EDITABLE_ARTIFACT_STATUSES, type FileDraft, RESTORE_COPY, useFileDraft, type SaveInput } from "./use-file-draft"
import { useViewSwitchTiming } from "./use-view-switch-timing"
import { WorkspacePausedContext } from "./workspace-paused"

// The floating "assistant updated" notice is pinned this many pixels above the
// pane's bottom edge so it floats ABOVE the Save/Cancel control row, never over
// it: 32px control row (h-8 buttons) + 16px editable-pane bottom padding + a
// 12px gap. The row sits outside the editor's scroll region, so the notice stays
// put while the document scrolls.
export const COWORK_UPDATED_NOTICE_INSET_PX = 60

function isOutputStatus(status: string): boolean {
  return EDITABLE_ARTIFACT_STATUSES.has(status) || status === "generated_evidence"
}

type FileViewerMode = "preview" | "source" | "history"

// The views the open file offers and the one it shows. Source files are
// read-only and unmodifiable (owner decision 2026-08-25), so History belongs
// only to output artifacts — never to a source. The tour shows the editor, also
// in a file left on its History.
function fileViewerModes(artifact: CandidateWorkspaceArtifact | null, mode: FileViewerMode, canEdit: boolean, canEditLegacy: boolean, tourDemo: boolean) {
  const isSource = artifact !== null && (artifact.status === "source" || artifact.status === "read_only")
  const showHistory = artifact !== null && !isSource
  const isEditableOutput = canEdit && !isSource
  const activeMode: FileViewerMode =
    (mode === "source" && (!canEditLegacy || isEditableOutput)) || (mode === "history" && (!showHistory || tourDemo)) ? "preview" : mode
  return { isSource, showHistory, isEditableOutput, activeMode }
}

// A newer revision arrived that the open draft is not based on, from a turn or
// a poll. The pill offers "Load latest"; it hides once the draft is clean, the
// base has caught up (loaded/returned-to), or the conflict view is showing.
function newerRevisionWaiting(adapter: DraftAdapter, artifact: CandidateWorkspaceArtifact | null): boolean {
  if (!adapter.dirty || adapter.conflictOpen || adapter.baseRevisionNumber === null) return false
  return (artifact?.latest_revision?.revision_number ?? -1) > adapter.baseRevisionNumber
}

function RefreshFailedAlert({ refreshState, onRetry }: { refreshState: "failed" | "retrying"; onRetry?: () => void }) {
  const retrying = refreshState === "retrying"
  return (
    <div role="alert" className="mx-4 mt-3 flex items-center justify-between gap-3 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-4 py-2 text-[14px] text-[var(--color-heading)]">
      <span>{RESTORE_COPY.refreshFailed}</span>
      {onRetry ? (
        <Button type="button" variant="neutral" size="sm" disabled={retrying} onClick={onRetry}>
          {retrying ? (
            <>
              <Spinner aria-hidden="true" className="size-3" />
              Retrying…
            </>
          ) : "Retry"}
        </Button>
      ) : null}
    </div>
  )
}

// The discard prompt over unsaved changes: closing the file, or restoring an
// earlier revision over the draft.
function DiscardDraftDialog({ draft, onClose }: { draft: FileDraft; onClose: () => void }) {
  const { discardPrompt, setDiscardPrompt, runRestore, pinDraftBase } = draft
  const paused = use(WorkspacePausedContext)
  return (
    <AlertDialog
      open={discardPrompt !== null && !paused}
      onOpenChange={(open) => {
        if (!open) setDiscardPrompt(null)
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Discard unsaved changes?</AlertDialogTitle>
          <AlertDialogDescription>Your unsaved draft will be lost.</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep editing</AlertDialogCancel>
          <AlertDialogAction variant="dark" onClick={() => {
            const prompt = discardPrompt
            setDiscardPrompt(null)
            if (prompt?.kind === "restore") {
              // The draft goes only when the restore lands; a failed restore keeps it.
              void runRestore(prompt.revisionId)
              return
            }
            pinDraftBase(null)
            onClose()
          }}>{discardPrompt?.kind === "restore" ? RESTORE_COPY.confirmOverDraft : "Discard changes and close"}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/**
 * The tour's half of the edit do-it step: the client-only discard of its typing
 * once the step is over. The file the tour opened then closes; the tour's output
 * that was open before the tour stays open on its saved content. It never
 * reaches the server.
 */
export type FileViewerPaneHandle = {
  discardTourDraft: () => void
  // Saves as the draft's own Save does: true when it saved. Null when there
  // is nothing to save or the draft is the tour's, so Send need not wait.
  saveHostDraft: () => Promise<boolean> | null
  // The same for any draft, a text draft too: a pause (L743) goes on only
  // after the open draft is saved.
  saveDraft: () => Promise<boolean> | null
}

// React Compiler skips this pane and the hooks and views it composes ("use no
// memo"): compiling them would change when their parts re-render.
export function FileViewerPane({
  ref,
  artifact: initialArtifact,
  revisions: initialRevisions = [],
  initialMode = "preview",
  requestedTitle,
  loading,
  error,
  editable = false,
  submitted = false,
  onSave,
  onRestore,
  onReadLatestArtifact,
  onClose,
  closeButtonRef,
  autoFocusCloseButton = true,
  onDirtyChange,
  onDraftCancel,
  onModeChange,
  onView,
  onArtifactUpdated,
  onAddContext,
  refreshState = null,
  onRetryRefresh,
  tourDemo = false,
}: {
  ref?: Ref<FileViewerPaneHandle>
  artifact: CandidateWorkspaceArtifact | null
  revisions?: CandidateWorkspaceArtifactRevision[]
  initialMode?: "preview" | "source" | "history"
  requestedTitle: string
  loading: boolean
  error: string | null
  editable?: boolean
  submitted?: boolean
  onSave?: (input: SaveInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  // Absent in a terminal session: History then offers no restore.
  onRestore?: (
    revisionId: string,
    input: CandidateWorkspaceArtifactRevisionRestoreInput,
  ) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  // Re-reads the artifact so take-latest resolves against the server, not a
  // conflict this pane may have cached before a newer revision landed.
  onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
  onClose: () => void
  closeButtonRef?: RefObject<HTMLButtonElement | null>
  autoFocusCloseButton?: boolean
  onDirtyChange?: (dirty: boolean) => void
  // The candidate's Cancel has discarded the draft (after onDirtyChange).
  onDraftCancel?: () => void
  onModeChange?: (mode: "preview" | "source" | "history") => void
  // The candidate switched the view, with the revision it shows. Never called
  // on mount: the artifact read that opened the file records the open.
  onView?: (artifactId: string, view: CandidateWorkspaceArtifactViewInput) => void
  onArtifactUpdated?: (artifact: CandidateWorkspaceArtifact) => void
  onAddContext?: AddWorkspaceContext
  // The workspace's re-read of this file after an AI change failed or is retrying.
  refreshState?: "failed" | "retrying" | null
  onRetryRefresh?: () => void
  // The tour is demonstrating this pane: the draft is a throwaway, so no
  // revision can be written from it, and Escape must not close the file.
  tourDemo?: boolean
}) {
  "use no memo"
  const [mode, setMode] = useState<FileViewerMode>(initialMode)
  const [markdownSource, setMarkdownSource] = useState(false)
  const textEditorRef = useRef<HTMLTextAreaElement | null>(null)
  const draft = useFileDraft({
    initialArtifact,
    initialRevisions,
    editable,
    onSave,
    onRestore,
    onReadLatestArtifact,
    onAddContext,
    onDirtyChange,
    onArtifactUpdated,
    tourDemo,
  })
  const {
    artifact,
    setDiscardPrompt,
    host,
    dirty,
    saving,
    canEditLegacy,
    plainMarkdownEditable,
    canEdit,
    latestRevision,
    cancelLegacyDraft,
  } = draft
  const title = artifactBasename(artifact?.title ?? requestedTitle)
  const { isSource, showHistory, isEditableOutput, activeMode } = fileViewerModes(artifact, mode, canEdit, canEditLegacy, tourDemo)
  const { switchView, endViewSwitch } = useViewSwitchTiming(activeMode, setMode)
  // The view on screen, for a save that ends in a later render; null after the pane is gone.
  const shownModeRef = useRef<FileViewerMode | null>(null)
  const titleId = "cowork-file-viewer-title"
  const saves = fileDraftSaves(draft, { onSave, onReadLatestArtifact, onDirtyChange, onArtifactUpdated })
  const adapter = draftAdapter(draft, saves)
  const showUpdatedNotice = isEditableOutput && activeMode === "preview" && newerRevisionWaiting(adapter, artifact)

  const requestClose = () => {
    // The tour's edit step is anchored on this pane, so closing it would pull
    // the step's own anchor away. The control is inert until the step ends.
    if (tourDemo) return
    if (dirty) {
      setDiscardPrompt({ kind: "close" })
      return
    }
    onClose()
  }

  // Records the view the candidate switched to. The file's own view names the
  // saved revision on screen: a draft with changes shows its base revision,
  // never a newer one that waits behind Load latest.
  const recordView = (viewMode: CandidateWorkspaceArtifactViewMode, revisionId?: string | null) => {
    const shownRevisionId = revisionId ?? adapter.baseRevisionId ?? latestRevision?.revision_id
    if (!artifact || !shownRevisionId) return
    onView?.(artifact.artifact_id, { view_mode: viewMode, revision_id: shownRevisionId })
  }

  // The error and its Retry Save are in the editor, so a failed save leaves
  // History, also one that opened while the save ran.
  const showFailedSave = async (save: Promise<unknown>): Promise<boolean> => {
    const saved = Boolean(await save)
    if (!saved && shownModeRef.current === "history") {
      setMode("preview")
      onModeChange?.("preview")
    }
    return saved
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s" && dirty && canEdit && !tourDemo) {
      event.preventDefault()
      void showFailedSave(adapter.save())
      return
    }
    // While the tour demonstrates this pane, Escape does nothing: the tour has
    // no Escape exit (L749) and the demonstration needs the file open.
    if (event.key === "Escape" && !tourDemo) {
      event.preventDefault()
      event.stopPropagation()
      requestClose()
    }
  }

  useImperativeHandle(ref, () => ({
    discardTourDraft: () => {
      // A Markdown text Output's editor leaves with the tour's edit step. If it
      // holds the keyboard, the close button takes it, not the page body.
      if (plainMarkdownEditable && !markdownSource && textEditorRef.current === document.activeElement) {
        closeButtonRef?.current?.focus()
      }
      if (canEditLegacy) cancelLegacyDraft()
      else host?.cancel()
    },
    // Only a deck or output draft has a host. A text draft and the tour's
    // throwaway draft stay unsaved.
    saveHostDraft: () => (host?.draftDirty && !tourDemo ? showFailedSave(host.save()) : null),
    saveDraft: () => {
      if (tourDemo) return null
      if (host) return host.draftDirty ? showFailedSave(host.save()) : null
      return canEditLegacy && dirty ? showFailedSave(saves.save()) : null
    },
  }))

  return (
    <section
      ref={(node) => {
        shownModeRef.current = node ? activeMode : null
        endViewSwitch(node)
      }}
      aria-labelledby={titleId}
      aria-busy={loading || saving || undefined}
      data-testid="cowork-file-viewer"
      onKeyDown={handleKeyDown}
      className="relative flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-[var(--color-surface-card)]"
    >
      {/* The file name shortens first; the controls take a second line only when it would keep under 96 px. */}
      <header className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
        {/* A tour do-it step keeps the file open: its pane is the step's anchor (L751). */}
        <Button ref={closeButtonRef} autoFocus={autoFocusCloseButton} type="button" variant="quiet" onClick={requestClose} disabled={tourDemo} aria-label="Close file" className="size-8 shrink-0 p-0">
          <XIcon className="size-4" aria-hidden="true" />
        </Button>
        <div className="min-w-0 flex-[1_1_96px]">
          <h2 id={titleId} className="truncate text-[18px] font-semibold tracking-[-0.01em] text-[var(--color-heading)]">{title}</h2>
        </div>
        {artifact ? (
          <>
            {isSource || isOutputStatus(artifact.status) ? null : <span className={TITLE_BADGE_CLASS}>Unclassified</span>}
            <FileViewStatus artifact={artifact} draft={draft} activeMode={activeMode} setMode={switchView} onModeChange={onModeChange}
              recordView={recordView} markdownSource={markdownSource} setMarkdownSource={setMarkdownSource} isSource={isSource}
              showHistory={showHistory} submitted={submitted} tourDemo={tourDemo} />
          </>
        ) : null}
      </header>
      {loading ? <p role="status" className="p-4 text-[15px] text-[var(--color-body)]">Opening file…</p> : null}
      {error ? (
        <p role="alert" className="m-4 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-4 py-3 text-[15px] text-[var(--color-heading)]">
          Couldn&apos;t open this file: {error}
        </p>
      ) : null}
      {refreshState ? <RefreshFailedAlert refreshState={refreshState} onRetry={onRetryRefresh} /> : null}
      {artifact ? (
        <FileViewerBody
          artifact={artifact}
          title={title}
          draft={draft}
          saves={saves}
          activeMode={activeMode}
          recordView={recordView}
          markdownSource={markdownSource}
          showHistory={showHistory}
          tourDemo={tourDemo}
          textEditorRef={textEditorRef}
          onReadLatestArtifact={onReadLatestArtifact}
          onAddContext={onAddContext}
          onDraftCancel={onDraftCancel}
        />
      ) : null}
      {showUpdatedNotice ? (
        <div
          data-testid="cowork-updated-notice"
          className="pointer-events-none absolute inset-x-0 z-10 flex justify-center px-4"
          style={{ bottom: COWORK_UPDATED_NOTICE_INSET_PX }}
        >
          {/* Pill inputs (DESIGN.md §4): py and h measure to the Load latest fill,
              which sits inside its clear 1px border; the 38px visible height halves to 19.
              The plain padding, gap and rounded-full are the fallback where the
              browser has no lh, cap or :has(). */}
          <div
            role="status"
            className="pill pointer-events-auto flex items-center gap-3 rounded-full border border-[var(--color-accent)] bg-[var(--color-accent-soft)] py-1.5 pl-4 pr-1.5 text-[14px] text-[var(--color-accent)] shadow-[var(--shadow-ambient)] [--pill-h:19px] [--pill-px:16px] [--pill-py:7px]"
          >
            <span>The assistant updated this file</span>
            <Button
              type="button"
              variant="primary"
              size="sm"
              className="pill rounded-full [--pill-py:2px]"
              disabled={adapter.loadingLatest}
              onClick={() => void adapter.loadNewer()}
            >
              Load latest
            </Button>
          </div>
        </div>
      ) : null}
      <DiscardDraftDialog draft={draft} onClose={onClose} />
    </section>
  )
}
