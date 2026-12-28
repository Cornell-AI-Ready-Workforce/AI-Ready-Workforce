"use client"

import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Spinner } from "@/components/ui/spinner"
import type { CandidateWorkspaceArtifactRevision, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

import type { AddWorkspaceContext, ContextSelectionSource } from "./context-selection"
import { formatSpec } from "./formats/format-spec"
import { formatViews, PURGED_BODY_COPY } from "./formats/registry"
import { RESTORE_COPY, type RevisionRestoreControl } from "./use-file-draft"
import { workspaceDocument } from "./workspace-document"

function documentText(document: CandidateWorkspaceDocumentV1): string {
  return document.blocks.map((block) => block.text).join("\n")
}

function previewTimestamp(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return "Updated time unavailable"
  return `Updated ${date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`
}

function revisionActor(revision: CandidateWorkspaceArtifactRevision): string {
  if (revision.created_by_actor === "candidate") return "You"
  if (revision.created_by_actor === "assistant" || revision.created_by_actor === "ai_assistant") return "AI Assistant"
  return "System"
}

function revisionOrigin(revision: CandidateWorkspaceArtifactRevision): string {
  if (revision.creation_reason === "candidate_save") return "Manual save"
  if (revision.creation_reason === "changeset_apply") return RESTORE_COPY.aiChangeOrigin
  if (revision.creation_reason === "candidate_restore") return RESTORE_COPY.restoredOrigin
  return "Initial seed/import"
}

function revisionText(revision: CandidateWorkspaceArtifactRevision | undefined): string | null {
  if (!revision) return null
  const lineText = formatViews(revision.format).lineText
  if (lineText) return lineText(revision.content)
  if (typeof revision.content === "string") return revision.content
  const document = workspaceDocument(revision.content)
  return document ? documentText(document) : null
}

function lineDelta(
  revision: CandidateWorkspaceArtifactRevision,
  previous: CandidateWorkspaceArtifactRevision | undefined,
): string {
  const beforeText = revisionText(previous)
  const afterText = revisionText(revision)
  if (!previous || beforeText === null || afterText === null) return "Initial revision"
  const beforeCounts = new Map<string, number>()
  const afterCounts = new Map<string, number>()
  for (const line of beforeText.split("\n")) {
    beforeCounts.set(line, (beforeCounts.get(line) ?? 0) + 1)
  }
  for (const line of afterText.split("\n")) {
    afterCounts.set(line, (afterCounts.get(line) ?? 0) + 1)
  }
  let added = 0
  let removed = 0
  for (const [line, count] of afterCounts) {
    added += Math.max(0, count - (beforeCounts.get(line) ?? 0))
  }
  for (const [line, count] of beforeCounts) {
    removed += Math.max(0, count - (afterCounts.get(line) ?? 0))
  }
  return `+${added} / −${removed} lines`
}

// Mounted only while its panel is open: the line delta parses both revisions'
// bodies, and each poll renders every revision of an open History again.
function RevisionDetails({
  revision,
  previous,
}: {
  revision: CandidateWorkspaceArtifactRevision
  previous: CandidateWorkspaceArtifactRevision | undefined
}) {
  return (
    <>
      <span>{revisionActor(revision)}</span>
      <span>{revisionOrigin(revision)}</span>
      <span>{lineDelta(revision, previous)}</span>
    </>
  )
}

function revisionContextSource(
  artifactId: string,
  revision: CandidateWorkspaceArtifactRevision,
): ContextSelectionSource | null {
  // The format's anchor: a document block or data-id element names its id;
  // a string body takes offsets into the whole text.
  const { anchor } = formatSpec(revision.format)
  if (anchor === "text_node") {
    return {
      sourceKind: "artifact_revision",
      sourceId: artifactId,
      sourceRevisionId: revision.revision_id,
      sourceContentHash: revision.content_hash,
      selectionMode: "document",
    }
  }
  if (anchor === "plain" && typeof revision.content === "string") {
    return {
      sourceKind: "artifact_revision",
      sourceId: artifactId,
      sourceRevisionId: revision.revision_id,
      sourceContentHash: revision.content_hash,
      sourceText: revision.content,
      textNodeId: "content",
      selectionMode: "plain",
    }
  }
  return null
}

// L628: the Before and After panes (about 211 px each) keep the table cell
// wrap of before L626, so a document Output's table fits its pane. The rule
// joins the profile's layer after the profile, so the profile's numeric cells
// and the Output's own rules still win. View revision, Work, the editor and
// the conflict view keep whole words.
const COMPARE_PANE_CSS = '@layer profile{:where([data-profile="document"],[data-aiw-profile="document"]) :is(th,td){overflow-wrap:anywhere}}'

function RevisionBody({
  artifactId,
  revision,
  document,
  onAddContext,
  compare = false,
}: {
  artifactId: string
  revision: CandidateWorkspaceArtifactRevision
  document: CandidateWorkspaceDocumentV1 | null
  onAddContext?: AddWorkspaceContext
  // The revision draws in a Before or After pane.
  compare?: boolean
}) {
  const { History } = formatViews(revision.format)
  const source = onAddContext ? revisionContextSource(artifactId, revision) : null
  return <History revision={revision} document={document} source={source} onAddContext={onAddContext} pageCss={compare ? COMPARE_PANE_CSS : undefined} />
}

export function RevisionHistory({
  artifactId,
  revisions,
  onAddContext,
  restore,
  onViewRevision,
}: {
  artifactId: string
  revisions: CandidateWorkspaceArtifactRevision[]
  onAddContext?: AddWorkspaceContext
  restore?: RevisionRestoreControl
  // The candidate expanded this revision's content.
  onViewRevision?: (revision: CandidateWorkspaceArtifactRevision) => void
}) {
  return (
    <ol className="space-y-3">
      {[...revisions].reverse().map((revision, reverseIndex) => {
        const index = revisions.length - reverseIndex - 1
        const previous = revisions[index - 1]
        const document = workspaceDocument(revision.content)
        const previousDocument = workspaceDocument(previous?.content)
        const bodyAvailable = typeof revision.content === "string" || document !== null
        const previousBodyAvailable = !previous || typeof previous.content === "string" || previousDocument !== null
        return (
          <li key={revision.revision_id} className="rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="font-medium text-[15px] text-[var(--color-heading)]">Revision {revision.revision_number}</p>
              <div className="flex flex-wrap items-center gap-3">
                <p className="text-[12px] text-[var(--color-muted)]">{previewTimestamp(revision.created_at)}</p>
                {restore?.isOffered(revision) ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-busy={restore.runningRevisionId === revision.revision_id || undefined}
                    disabled={restore.disabled || restore.isRefused(revision)}
                    onClick={() => restore.onRestore(revision.revision_id)}
                  >
                    {restore.runningRevisionId === revision.revision_id ? (
                      <>
                        <Spinner aria-hidden="true" className="size-3" />
                        {RESTORE_COPY.running}
                      </>
                    ) : (
                      RESTORE_COPY.action
                    )}
                  </Button>
                ) : null}
              </div>
            </div>
            {restore?.failure?.revisionId === revision.revision_id ? (
              <p role="alert" className="mt-2 text-[14px] leading-[1.4] text-[var(--color-ruby)]">
                {restore.failure.message}
              </p>
            ) : null}
            <Collapsible className="mt-2 text-[14px] text-[var(--color-body)]">
              <CollapsibleTrigger>Revision details</CollapsibleTrigger>
              <CollapsibleContent>
                {/* The margin and layout sit on this child so the panel's height animates to 0. */}
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1">
                  <RevisionDetails revision={revision} previous={previous} />
                </div>
              </CollapsibleContent>
            </Collapsible>
            {revision.content_purged_at ? (
              <p className="mt-2 text-[14px] text-[var(--color-muted)]">{PURGED_BODY_COPY}</p>
            ) : null}
            {bodyAvailable && previousBodyAvailable ? (
              <Collapsible
                className="mt-3 text-[14px]"
                onOpenChange={(open) => {
                  if (open) onViewRevision?.(revision)
                }}
              >
                <CollapsibleTrigger className="font-medium text-[var(--color-label)]">
                  {previous ? "View changes" : "View revision"}
                </CollapsibleTrigger>
                <CollapsibleContent
                  role="region"
                  aria-label={`Revision ${revision.revision_number} changes`}
                >
                  <div className={previous ? "mt-3 grid gap-3 lg:grid-cols-2" : "mt-3"}>
                    {previous ? (
                      <div>
                        <h4 className="mb-1 font-medium text-[var(--color-body)]">Before</h4>
                        {/* data-deck-scroll: a deck's Add to chat stays inside this scroll box. */}
                        <div data-deck-scroll="" className="max-h-64 overflow-auto rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] p-3 text-[12px]">
                          <RevisionBody artifactId={artifactId} revision={previous} document={previousDocument} onAddContext={onAddContext} compare />
                        </div>
                      </div>
                    ) : null}
                    <div>
                      <h4 className="mb-1 font-medium text-[var(--color-body)]">{previous ? "After" : "Content"}</h4>
                      <div data-deck-scroll={previous ? "" : undefined} className={previous ? "max-h-64 overflow-auto rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] p-3 text-[12px]" : "p-4 text-[15px]"}>
                        <RevisionBody artifactId={artifactId} revision={revision} document={document} onAddContext={onAddContext} compare={Boolean(previous)} />
                      </div>
                    </div>
                  </div>
                </CollapsibleContent>
              </Collapsible>
            ) : null}
          </li>
        )
      })}
    </ol>
  )
}
