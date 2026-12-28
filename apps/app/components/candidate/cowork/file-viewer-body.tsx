"use client"

import type { RefObject } from "react"
import { HistoryIcon, XIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import type { CandidateWorkspaceArtifactViewMode } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import type { AddWorkspaceContext, ContextSelectionSource } from "./context-selection"
import type { FileDraftSaves } from "./file-draft-saves"
import { formatSpec } from "./formats/format-spec"
import { formatViews } from "./formats/registry"
import { NotesToggle } from "./notes-toggle"
import { RevisionHistory } from "./revision-history"
import type { FileDraft } from "./use-file-draft"
import { isDeckArtifact } from "./workspace-artifact-renderer"

function isSourceSummaryArtifact(artifact: CandidateWorkspaceArtifact, content: string): boolean {
  const contentMode = artifact.latest_revision?.metadata.content_mode
  if (contentMode === "full") return false
  if (contentMode === "summary") return artifact.status === "source" || artifact.status === "read_only"
  const body = content.trim()
  return (
    (artifact.status === "source" || artifact.status === "read_only") &&
    /\.(csv|pdf)$/iu.test(artifact.title) &&
    body.length > 0 &&
    !body.includes("\n")
  )
}

// What Add to chat selects from: the saved revision, in the format's anchor. A
// deck, an output and a source build their own identity in their editors; a
// malformed document has no blocks to select.
function artifactContextSource(artifact: CandidateWorkspaceArtifact, draft: FileDraft): ContextSelectionSource | null {
  const anchor = formatSpec(artifact.format).anchor
  const revision = artifact.latest_revision
  if (!revision || anchor === null) return null
  return {
    sourceKind: "artifact_revision",
    sourceId: artifact.artifact_id,
    sourceRevisionId: revision.revision_id,
    sourceContentHash: revision.content_hash,
    ...(anchor === "text_node" && draft.savedDocument
      ? { selectionMode: "document" as const }
      : anchor === "quote"
        ? { selectionMode: "quote" as const }
        : { selectionMode: "plain" as const, sourceText: draft.savedContent, textNodeId: "content" as const }),
  }
}

// The title-row badge: the read-only label of a source. A pine-tint pill in
// the sans font (L609).
export const TITLE_BADGE_CLASS =
  "rounded-full bg-[var(--color-accent-tint)] px-2.5 py-[3px] text-[12px] font-medium text-[var(--color-accent)] shrink-0 whitespace-nowrap"

// Read-only markdown renders formatted; a "Source" toggle flips it to the raw
// projection. Editable markdown renders its raw editor, so the toggle
// appears only on read-only material. The tour's edit step asks the candidate
// to type, so it shows the editor at once and hides the Edit switch.
function markdownTogglesOffered(draft: FileDraft, tourDemo: boolean) {
  return {
    source: !draft.canEdit && draft.renderer?.kind === "markdown",
    edit: draft.plainMarkdownEditable && !draft.conflict && !tourDemo,
  }
}

function fileStatus(artifact: CandidateWorkspaceArtifact, draft: FileDraft, isSource: boolean, submitted: boolean): string {
  const saved = `Saved · revision ${artifact.latest_revision?.revision_number ?? "—"}`
  if (draft.canEdit) return draft.dirty ? "Unsaved changes" : saved
  if (submitted) return "Submitted · read only"
  return draft.host && !isSource ? saved : "Read only"
}

// The right end of the title row: the Source or Edit switch, the deck Notes
// switch, the file's status and the History switch. A source shows its status
// as a badge (L585) and has no History. The tour's edit step needs the editor,
// so the tour holds the History switch.
export function FileViewStatus({
  artifact,
  draft,
  activeMode,
  setMode,
  onModeChange,
  recordView,
  markdownSource,
  setMarkdownSource,
  isSource,
  showHistory,
  submitted,
  tourDemo,
}: {
  artifact: CandidateWorkspaceArtifact
  draft: FileDraft
  activeMode: "preview" | "source" | "history"
  setMode: (mode: "preview" | "source" | "history") => void
  onModeChange?: (mode: "preview" | "source" | "history") => void
  recordView: (viewMode: CandidateWorkspaceArtifactViewMode, revisionId?: string | null) => void
  markdownSource: boolean
  setMarkdownSource: (markdownSource: boolean) => void
  isSource: boolean
  showHistory: boolean
  submitted: boolean
  tourDemo: boolean
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const { host, deckHost } = draft
  const historyOpen = activeMode === "history"
  const markdownToggles = markdownTogglesOffered(draft, tourDemo)
  const showMarkdownSourceToggle = activeMode === "preview" && markdownToggles.source
  const showMarkdownEditToggle = activeMode === "preview" && markdownToggles.edit
  const toggleHistory = () => {
    const nextMode = historyOpen ? "preview" : "history"
    setMode(nextMode)
    onModeChange?.(nextMode)
    // History records the revision the candidate expands, not the switch.
    // The Source or Edit switch keeps its state through a visit to
    // History, so the file can come back showing the text.
    if (nextMode === "preview") {
      recordView(markdownSource && (markdownToggles.source || markdownToggles.edit) ? "source" : "preview")
    }
  }
  return (
    <div className="ml-auto flex shrink-0 items-center gap-3">
      {showMarkdownSourceToggle || showMarkdownEditToggle ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-pressed={markdownSource}
          onClick={() => {
            setMarkdownSource(!markdownSource)
            recordView(markdownSource ? "preview" : "source")
          }}
        >
          {showMarkdownEditToggle ? "Edit" : "Source"}
        </Button>
      ) : null}
      {activeMode === "preview" ? <NotesToggle view={(host ?? deckHost).view} /> : null}
      <span className={isSource ? TITLE_BADGE_CLASS : "whitespace-nowrap text-[12px] text-[var(--color-body)]"}>
        {fileStatus(artifact, draft, isSource, submitted)}
      </span>
      {showHistory ? (
        // Pressed, the icon turns to a cross: the same button closes History.
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-pressed={historyOpen}
          disabled={tourDemo}
          onClick={toggleHistory}
          className="aria-pressed:border-[var(--color-accent)] aria-pressed:bg-[var(--color-accent-tint-hi)]"
        >
          {historyOpen ? <XIcon aria-hidden="true" /> : <HistoryIcon aria-hidden="true" />}
          History
        </Button>
      ) : null}
    </div>
  )
}

// The focus outline is inside the box, because the pane clips anything outside it.
const SCROLL_VIEW_CLASS =
  "min-h-0 flex-1 overflow-auto px-4 pb-4 focus-visible:outline-2 focus-visible:outline-solid focus-visible:-outline-offset-2 focus-visible:outline-[var(--color-accent)] scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent"

// The open file's two views: its editor or rendering, and History.
export function FileViewerBody({
  artifact,
  title,
  draft,
  saves,
  activeMode,
  recordView,
  markdownSource,
  showHistory,
  tourDemo,
  textEditorRef,
  onReadLatestArtifact,
  onAddContext,
  onDraftCancel,
}: {
  artifact: CandidateWorkspaceArtifact
  title: string
  draft: FileDraft
  saves: FileDraftSaves
  activeMode: "preview" | "source" | "history"
  recordView: (viewMode: CandidateWorkspaceArtifactViewMode, revisionId?: string | null) => void
  markdownSource: boolean
  showHistory: boolean
  tourDemo: boolean
  textEditorRef: RefObject<HTMLTextAreaElement | null>
  onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
  onAddContext?: AddWorkspaceContext
  onDraftCancel?: () => void
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const {
    savedContent,
    savedDocument,
    draftKind,
    visibleRevisions,
    canEditLegacy,
    historyRestore,
  } = draft
  const { Work } = formatViews(artifact.format)
  const deckLike = isDeckArtifact(artifact)
  // The editors that fill the pane and keep their Save row at its foot.
  const editorLayout = canEditLegacy || (draftKind === "output" && !deckLike)
  const contextSource = onAddContext ? artifactContextSource(artifact, draft) : null
  if (showHistory && activeMode === "history") {
    return (
      // A scroll region needs a tab stop, so that the keyboard can scroll it.
      <section data-file-view aria-label="History" tabIndex={0} className={SCROLL_VIEW_CLASS}>
        <RevisionHistory
          artifactId={artifact.artifact_id}
          revisions={visibleRevisions}
          onAddContext={onAddContext}
          restore={historyRestore}
          onViewRevision={(revision) => recordView("history", revision.revision_id)}
        />
      </section>
    )
  }
  return (
    <div
      role="group"
      aria-label={title}
      data-file-view
      tabIndex={editorLayout ? undefined : 0}
      className={editorLayout ? "flex min-h-0 flex-1 flex-col gap-3 px-4 pb-4" : SCROLL_VIEW_CLASS}
    >
      {!canEditLegacy && savedDocument === null && isSourceSummaryArtifact(artifact, savedContent) ? (
        <p className="mb-4 text-[14px] leading-[1.45] text-[var(--color-muted)]">Summary only — not the full file.</p>
      ) : null}
      <Work
        artifact={artifact}
        title={title}
        draft={draft}
        saves={saves}
        contextSource={contextSource}
        markdownSource={markdownSource}
        tourDemo={tourDemo}
        textEditorRef={textEditorRef}
        onReadLatestArtifact={onReadLatestArtifact}
        onAddContext={onAddContext}
        onDraftCancel={onDraftCancel}
      />
    </div>
  )
}
