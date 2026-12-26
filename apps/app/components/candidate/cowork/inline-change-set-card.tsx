"use client"

import { Button } from "@/components/ui/button"
import { Item } from "@/components/ui/item"
import { artifactBasename, fileTypeLabel, formatArtifactTime } from "@/lib/aiw/cowork-workspace"
import type {
  CandidateWorkspaceChangedArtifact,
  CandidateWorkspaceConversationChangeSetItem,
} from "@/lib/aiw/types"

import { AssistantHeader } from "./assistant-header"
import { changeSetDomId } from "./dom-ids"
import { FileTypeIcon } from "./ext-chip"
import { preloadFileViewerPane } from "./load-file-viewer-pane"
import { Prose } from "@/components/ui/prose"

// L115 wording (owner pick, 4 Oct 2026)
const CARD_COPY = {
  updateFailed: "Couldn’t update · no files changed",
  notApplied: "Not applied · no files changed",
  openFile: (name: string) => `Open ${name}`,
}

export interface ChangedArtifactLabel {
  name: string
  ext: string
  deck?: boolean
}

function uniqueChangedArtifacts(
  changedArtifacts: CandidateWorkspaceChangedArtifact[],
): CandidateWorkspaceChangedArtifact[] {
  return [...new Map(changedArtifacts.map((changed) => [changed.artifact_id, changed])).values()]
}

// A new file can reach the conversation before the file list holds it; its
// path then names it.
function pathExtension(path: string): string {
  return /\.([a-z0-9]{1,8})$/iu.exec(path.trim())?.[1].toLowerCase() ?? "file"
}

// One passive line per state that wrote nothing. Every state but applied exists
// only in sessions from before changes were written in the turn, so none of
// them shows an action or a spinner. An old set left applying shows what it
// wrote, if anything. Null means the set wrote its files.
function passiveLine(
  item: CandidateWorkspaceConversationChangeSetItem,
  files: CandidateWorkspaceChangedArtifact[],
): string | null {
  switch (item.display_state) {
    case "applied":
      return null
    case "applying":
      return files.length > 0 ? null : CARD_COPY.notApplied
    case "not_applied":
      return "Discarded"
    case "replaced":
      return "Replaced · newer changes are ready"
    case "apply_failed":
      return CARD_COPY.updateFailed
    case "stale":
      return "Out of date — file changed since preparation"
    case "awaiting_approval":
    case "discussion_open":
      return CARD_COPY.notApplied
  }
}

// Pilot feedback item 01, Option E: the assistant header, as on a reply, with
// the time the set was made; the assistant's note; then one attachment
// receipt per written file (type tile, name, "Document · Updated"). The row
// opens the file, as the file names did before. Every receipt is 280 px wide,
// with its name on one line (L186).
export function InlineChangeSetCard({
  item,
  assistantName,
  artifactById,
  onArtifactOpen,
}: {
  item: CandidateWorkspaceConversationChangeSetItem
  assistantName: string
  artifactById?: ReadonlyMap<string, ChangedArtifactLabel>
  onArtifactOpen?: (artifactId: string, title: string, trigger: HTMLButtonElement) => void
}) {
  const files = uniqueChangedArtifacts(item.changed_artifacts)
  const passive = passiveLine(item, files)

  return (
    <article
      id={changeSetDomId(item.changeset.changeset_id)}
      className="mr-auto flex w-full max-w-[660px] flex-col gap-2"
      aria-label="Changes"
    >
      <AssistantHeader name={assistantName} time={formatArtifactTime(item.occurred_at)} />
      {item.note ? <Prose body={item.note} /> : null}
      {passive === null
        ? files.map((changed) => {
            const known = artifactById?.get(changed.artifact_id)
            const title = known?.name ?? changed.path
            const label = artifactBasename(title)
            const ext = known?.ext ?? pathExtension(changed.path)
            // Spans only: the receipt is a button's content.
            const receipt = (
              <>
                <span className="flex h-11 w-10 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-[var(--color-accent-tint)] text-[var(--color-accent)]">
                  <FileTypeIcon ext={ext} deck={known?.deck} className="mt-0 size-5 text-[var(--color-accent)]" />
                </span>
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span title={label} className="truncate text-[15px] font-medium leading-[1.35] text-[var(--color-heading)]">{label}</span>
                  <span className="truncate text-[13px] leading-[1.35] text-[var(--color-body)]">
                    {`${fileTypeLabel(ext, known?.deck)} · ${changed.created ? "Created" : "Updated"}`}
                  </span>
                </span>
              </>
            )
            return onArtifactOpen ? (
              <Button
                key={changed.artifact_id}
                type="button"
                variant="neutral"
                aria-label={CARD_COPY.openFile(label)}
                onClick={(event) => onArtifactOpen(changed.artifact_id, title, event.currentTarget)}
                onPointerEnter={preloadFileViewerPane}
                onFocus={preloadFileViewerPane}
                className="h-auto w-[280px] max-w-full justify-start gap-3 whitespace-normal rounded-[var(--radius-panel)] border-[var(--color-border-default)] px-3 py-2.5 text-left font-normal shadow-[var(--shadow-soft)]"
              >
                {receipt}
              </Button>
            ) : (
              <Item key={changed.artifact_id} variant="outline" size="xs" className="w-[280px] max-w-full flex-nowrap gap-3 rounded-[var(--radius-panel)] border-[var(--color-border-default)] bg-[var(--color-surface-card)] shadow-[var(--shadow-soft)]">
                {receipt}
              </Item>
            )
          })
        : <p className="text-[13px] text-[var(--color-muted)]">{passive}</p>}
    </article>
  )
}
