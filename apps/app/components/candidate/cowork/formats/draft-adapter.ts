import type { FileDraftSaves } from "@/components/candidate/cowork/file-draft-saves"
import type { FileDraft } from "@/components/candidate/cowork/use-file-draft"

/**
 * What the file pane needs from the open file's draft, whichever editor owns
 * it (architecture/workspace-formats.md § Frontend registry): the deck and
 * output editors own their drafts; the text draft lives in useFileDraft and
 * saves through fileDraftSaves.
 */
export type DraftAdapter = {
  dirty: boolean
  // The revision a dirty draft was made on; null while the draft is clean.
  baseRevisionNumber: number | null
  baseRevisionId: string | null
  conflictOpen: boolean
  loadingLatest: boolean
  save: () => Promise<unknown>
  // The updated notice's Load latest: into the conflict view, never over the draft.
  loadNewer: () => Promise<void>
}

export function draftAdapter(draft: FileDraft, saves: FileDraftSaves): DraftAdapter {
  const { host } = draft
  if (host) {
    return {
      dirty: host.dirty,
      baseRevisionNumber: host.baseRevisionNumber,
      baseRevisionId: host.baseRevision?.revision_id ?? null,
      conflictOpen: host.conflict !== null,
      loadingLatest: host.loadingLatest,
      save: host.save,
      loadNewer: host.loadNewer,
    }
  }
  return {
    dirty: draft.dirty,
    baseRevisionNumber: draft.draftBaseRevisionNumber,
    baseRevisionId: draft.draftBase.current?.revision_id ?? null,
    conflictOpen: draft.conflict !== null,
    loadingLatest: draft.loadingLatest,
    save: saves.save,
    loadNewer: saves.loadNewerRevision,
  }
}
