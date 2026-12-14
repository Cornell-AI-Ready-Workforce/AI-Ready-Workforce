import { CandidateApiError, isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactRevision,
  CandidateWorkspaceArtifactRevisionCreateResponse,
} from "@/lib/aiw/types"

import { SAVE_FAILED_MESSAGE } from "./deck-editor-host"
import { artifactContentText, type FileDraft, type SaveInput } from "./use-file-draft"

// The text draft's round trips to the server: Save, the conflict
// view's Return to editor and Load latest, and the updated notice's Load latest.
export function fileDraftSaves(
  draft: FileDraft,
  {
    onSave,
    onReadLatestArtifact,
    onDirtyChange,
    onArtifactUpdated,
  }: {
    onSave?: (input: SaveInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
    onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
    onDirtyChange?: (dirty: boolean) => void
    onArtifactUpdated?: (artifact: CandidateWorkspaceArtifact) => void
  },
) {
  const {
    artifact,
    canEdit,
    dirty,
    draftBase,
    clientSaveId,
    saveState,
    setSaveState,
    setSaveError,
    conflict,
    setConflict,
    loadingLatest,
    setLoadingLatest,
    restoreRunning,
    draftContent,
    adoptSavedArtifact,
    takeLatestRevision,
    pinDraftBase,
    setSavedArtifact,
    setDraft,
    setDraftDirty,
    setRevisions,
  } = draft
  // Answers whether it saved; a pause saves the draft first and goes on only then.
  const save = async () => {
    if (!canEdit || !artifact?.latest_revision || !onSave || !dirty || !draftBase.current || saveState === "saving" || restoreRunning) return false
    const base = draftBase.current
    const currentClientSaveId = clientSaveId.current ?? crypto.randomUUID()
    clientSaveId.current = currentClientSaveId
    setSaveState("saving")
    setSaveError(null)
    setConflict(null)
    try {
      const saveInput: SaveInput = {
        base_revision_id: base.revision_id,
        base_content_hash: base.content_hash,
        content: draftContent,
        client_save_id: currentClientSaveId,
      }
      const result = await onSave(saveInput)
      setSaveState("saved")
      adoptSavedArtifact(result.artifact)
      return true
    } catch (caught) {
      // WS19 P-3: past the attempt deadline the save 409s with the time-expired
      // marker. The workspace has routed forward and is unmounting this editor
      // read-only, so ignore it rather than rendering a save error. L743: a save
      // refused because the timer is paused is not an error either; the
      // workspace shows the paused page and the draft stays for after Resume.
      if (isCandidateSessionTimeExpired(caught) || isCandidateSessionPaused(caught)) {
        setSaveState("clean")
        return false
      }
      const candidateError = caught as {
        errorCode?: string
        currentRevision?: CandidateWorkspaceArtifactRevision | null
      }
      setSaveState("failed")
      if (candidateError.errorCode === "stale_base_revision" && candidateError.currentRevision) {
        setConflict(candidateError.currentRevision)
      } else if (caught instanceof CandidateApiError) {
        // Server-provided, already-sanitized detail passes through.
        setSaveError(caught.message)
      } else {
        setSaveError(SAVE_FAILED_MESSAGE)
      }
      return false
    }
  }

  // Keep-mine. The conflicting revision is the newest server truth, so adopt it as
  // the draft's base while keeping the candidate's text: without the rebase the
  // retry would send the superseded base and re-conflict against the same revision
  // forever.
  const keepDraft = () => {
    if (!artifact || !conflict) {
      setConflict(null)
      return
    }
    takeLatestRevision(conflict)
    pinDraftBase({
      revision_id: conflict.revision_id,
      revision_number: conflict.revision_number,
      content_hash: conflict.content_hash,
    })
    clientSaveId.current = null
    setConflict(null)
    setSaveState("clean")
  }

  // Take-latest. The conflict this pane cached can itself be superseded (an assistant
  // turn writes a revision while it is on screen), so the server is re-read
  // rather than trusted from cache — loading an older revision over the draft would
  // discard work. A failed read keeps the conflict and the draft.
  const loadLatest = async () => {
    if (!artifact || !conflict || !onReadLatestArtifact || loadingLatest) return
    setLoadingLatest(true)
    setSaveError(null)
    // The read is the only fallible step, and it is the only one inside the try:
    // React Compiler cannot lower a `finally`, so a try/catch/finally around the
    // whole body opts this component out of compilation.
    let updated: CandidateWorkspaceArtifact | null = null
    try {
      updated = await onReadLatestArtifact()
    } catch {
      updated = null
    }
    const latest = updated?.latest_revision
    if (!updated || !latest) {
      setSaveError(SAVE_FAILED_MESSAGE)
      setLoadingLatest(false)
      return
    }
    setSavedArtifact(updated)
    setDraft(artifactContentText(latest.content))
    setDraftDirty(false)
    pinDraftBase(null)
    setRevisions((current) => [
      ...current.filter((revision) => revision.revision_id !== latest.revision_id),
      latest,
    ])
    setConflict(null)
    setSaveState("clean")
    onDirtyChange?.(false)
    clientSaveId.current = null
    onArtifactUpdated?.(updated)
    setLoadingLatest(false)
  }

  // The floating notice's "Load latest": never discards the draft silently. It
  // re-reads the server and routes the candidate into the same side-by-side
  // conflict view (Return to editor / Load latest) that a save conflict shows.
  const loadNewerRevision = async () => {
    if (!artifact || !onReadLatestArtifact || loadingLatest) return
    setLoadingLatest(true)
    setSaveError(null)
    let updated: CandidateWorkspaceArtifact | null = null
    try {
      updated = await onReadLatestArtifact()
    } catch {
      updated = null
    }
    const latest = updated?.latest_revision
    if (!updated || !latest) {
      setSaveError(SAVE_FAILED_MESSAGE)
      setLoadingLatest(false)
      return
    }
    setConflict(latest)
    setLoadingLatest(false)
  }

  return { save, keepDraft, loadLatest, loadNewerRevision }
}

export type FileDraftSaves = ReturnType<typeof fileDraftSaves>
