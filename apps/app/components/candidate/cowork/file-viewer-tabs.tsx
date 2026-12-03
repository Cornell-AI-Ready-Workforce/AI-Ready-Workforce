"use client"

import type { RefObject } from "react"

import { Button } from "@/components/ui/button"
import { Tabs, TabsContent, TabsIndicator, TabsList, TabsTrigger } from "@/components/ui/tabs"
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

// The title-row badge: "Output" for an output, the read-only label for a source.
// A pine-tint pill in the sans font (L609).
export const TITLE_BADGE_CLASS =
  "rounded-full bg-[var(--color-accent-tint)] px-2.5 py-[3px] text-[12px] font-medium text-[var(--color-accent)] shrink-0 whitespace-nowrap"

// One selected background (the indicator) moves between the segments, so a
// segment keeps its label color change and draws no active background itself.
const SEGMENTED_LIST_CLASS =
  "relative isolate rounded-[var(--radius-card)] bg-[var(--color-surface-subtle)] p-[3px] group-data-horizontal/tabs:h-auto"
const SEGMENT_CLASS =
  "h-[30px] rounded-[var(--radius-control)] px-3.5 text-[14px] data-active:bg-transparent dark:data-active:border-transparent dark:data-active:bg-transparent"
const SEGMENT_INDICATOR_CLASS =
  "rounded-[var(--radius-control)] border border-transparent bg-[var(--color-surface-card)] shadow-[var(--shadow-soft)] dark:border-[var(--color-border-strong)]"

// Read-only markdown renders formatted; a "Source" toggle flips it to the raw
// projection. Editable markdown renders its raw editor in Work, so the toggle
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
  return draft.host && !isSource ? saved : "Source · read only"
}

// The Source or Edit switch, the deck Notes switch and the file's status. An
// output shows them at the right of its tab row. A source has no tab row, so
// it shows them in the title row with the status as its badge (L585).
export function FileViewStatus({
  artifact,
  draft,
  activeMode,
  recordView,
  markdownSource,
  setMarkdownSource,
  isSource,
  submitted,
  tourDemo,
}: {
  artifact: CandidateWorkspaceArtifact
  draft: FileDraft
  activeMode: "preview" | "source" | "history"
  recordView: (viewMode: CandidateWorkspaceArtifactViewMode, revisionId?: string | null) => void
  markdownSource: boolean
  setMarkdownSource: (markdownSource: boolean) => void
  isSource: boolean
  submitted: boolean
  tourDemo: boolean
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const { host, deckHost } = draft
  const markdownToggles = markdownTogglesOffered(draft, tourDemo)
  const showMarkdownSourceToggle = activeMode === "preview" && markdownToggles.source
  const showMarkdownEditToggle = activeMode === "preview" && markdownToggles.edit
  return (
    <div className="ml-auto flex items-center gap-3">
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
      <span className={isSource ? TITLE_BADGE_CLASS : "text-[12px] text-[var(--color-body)]"}>
        {fileStatus(artifact, draft, isSource, submitted)}
      </span>
    </div>
  )
}

// The open file's tabs: Work or Preview with its editor or rendering, and History.
export function FileViewerTabs({
  artifact,
  title,
  draft,
  saves,
  activeMode,
  setMode,
  onModeChange,
  recordView,
  markdownSource,
  setMarkdownSource,
  isSource,
  isEditableOutput,
  showHistory,
  submitted,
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
  setMode: (mode: "preview" | "source" | "history") => void
  onModeChange?: (mode: "preview" | "source" | "history") => void
  recordView: (viewMode: CandidateWorkspaceArtifactViewMode, revisionId?: string | null) => void
  markdownSource: boolean
  setMarkdownSource: (markdownSource: boolean) => void
  isSource: boolean
  isEditableOutput: boolean
  showHistory: boolean
  submitted: boolean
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
  // A deck (deck_html_v1, or the output deck profile) has Preview, never Work.
  const deckLike = isDeckArtifact(artifact)
  // The editors that fill the pane and keep their Save row at its foot.
  const editorLayout = canEditLegacy || (draftKind === "output" && !deckLike)
  const markdownToggles = markdownTogglesOffered(draft, tourDemo)
  const contextSource = onAddContext ? artifactContextSource(artifact, draft) : null
  return (
    <Tabs value={activeMode} onValueChange={(value) => {
      const nextMode = String(value) as "preview" | "source" | "history"
      setMode(nextMode)
      onModeChange?.(nextMode)
      // History records the revision the candidate expands, not the tab.
      // The Source or Edit switch keeps its state through a visit to
      // History, so Work or Preview can come back showing the text.
      if (nextMode === "preview") {
        recordView(markdownSource && (markdownToggles.source || markdownToggles.edit) ? "source" : "preview")
      }
    }} className="min-h-0 flex-1 gap-0">
      {!isSource ? (
        <div className="flex min-h-11 items-center justify-between gap-3 px-4 pt-1 pb-2">
          {/* L609: a segmented control, scoped here; the shared primitive keeps its defaults. */}
          <TabsList aria-label={`${title} modes`} className={SEGMENTED_LIST_CLASS}>
            <TabsTrigger value="preview" className={SEGMENT_CLASS}>{isEditableOutput && !deckLike ? "Work" : "Preview"}</TabsTrigger>
            {showHistory ? <TabsTrigger value="history" className={SEGMENT_CLASS}>History</TabsTrigger> : null}
            <TabsIndicator className={SEGMENT_INDICATOR_CLASS} />
          </TabsList>
          <FileViewStatus
            artifact={artifact}
            draft={draft}
            activeMode={activeMode}
            recordView={recordView}
            markdownSource={markdownSource}
            setMarkdownSource={setMarkdownSource}
            isSource={isSource}
            submitted={submitted}
            tourDemo={tourDemo}
          />
        </div>
      ) : null}
      <TabsContent value="preview" className={editorLayout ? "flex min-h-0 flex-col gap-3 px-4 pb-4" : "min-h-0 overflow-auto px-4 pb-4 ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent"}>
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
      </TabsContent>
      {showHistory ? (
        <TabsContent value="history" className="min-h-0 overflow-auto px-4 pb-4 ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
          <RevisionHistory
            artifactId={artifact.artifact_id}
            revisions={visibleRevisions}
            onAddContext={onAddContext}
            restore={historyRestore}
            onViewRevision={(revision) => recordView("history", revision.revision_id)}
          />
        </TabsContent>
      ) : null}
    </Tabs>
  )
}
