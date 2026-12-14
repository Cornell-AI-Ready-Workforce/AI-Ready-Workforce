"use client"

import { useRef, useState } from "react"

import { CandidateApiError, isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactRevision,
  CandidateWorkspaceArtifactRevisionCreateInput,
  CandidateWorkspaceArtifactRevisionCreateResponse,
  CandidateWorkspaceArtifactRevisionRestoreInput,
} from "@/lib/aiw/types"

import type { AddWorkspaceContext } from "./context-selection"
import { useDeckEditorHost } from "./deck-editor-host"
import { formatSpec } from "./formats/format-spec"
import { useOutputEditorHost } from "./formats/output/output-editor-host"
import { isMarkdownTextOutput, selectWorkspaceArtifactRenderer } from "./workspace-artifact-renderer"

// Restore needs an Output status, not direct edit (DESIGN.md § Files, editing, and selection).
export const EDITABLE_ARTIFACT_STATUSES = new Set(["active", "candidate_owned"])
// L115 wording (owner pick, 4 Oct 2026)
export const RESTORE_COPY = {
  action: "Restore this version",
  running: "Restoring…",
  failed: "Restore failed. Try again.",
  confirmOverDraft: "Restore and discard my draft",
  aiChangeOrigin: "AI change",
  // The response does not name the source revision yet, so no number is shown.
  restoredOrigin: "Restored",
  staleBase: "This file has a newer version now. Try the restore again.",
  refreshFailed: "The file couldn’t refresh.",
}

export type SaveInput = CandidateWorkspaceArtifactRevisionCreateInput

export function artifactContentText(content: unknown): string {
  if (typeof content === "string") return content
  if (content === null || content === undefined) return ""
  try {
    return JSON.stringify(content, null, 2)
  } catch {
    return String(content)
  }
}

type DraftBase = {
  revision_id: string
  revision_number: number
  content_hash: string
}

function newestArtifact(
  saved: CandidateWorkspaceArtifact | null,
  incoming: CandidateWorkspaceArtifact | null,
): CandidateWorkspaceArtifact | null {
  if (!saved || saved.artifact_id !== incoming?.artifact_id) return incoming
  if (!incoming) return saved
  const savedRevision = saved.latest_revision?.revision_number ?? -1
  const incomingRevision = incoming.latest_revision?.revision_number ?? -1
  return incomingRevision > savedRevision ? incoming : saved
}

function mergeRevisions(
  saved: CandidateWorkspaceArtifactRevision[],
  incoming: CandidateWorkspaceArtifactRevision[],
  latest: CandidateWorkspaceArtifactRevision | null | undefined,
): CandidateWorkspaceArtifactRevision[] {
  const byId = new Map<string, CandidateWorkspaceArtifactRevision>()
  for (const revision of [...saved, ...incoming, ...(latest ? [latest] : [])]) {
    byId.set(revision.revision_id, revision)
  }
  return [...byId.values()].sort((left, right) => left.revision_number - right.revision_number)
}

export type RevisionRestoreControl = {
  // Hidden only for the newest revision and a purged one.
  isOffered: (revision: CandidateWorkspaceArtifactRevision) => boolean
  // Shown but disabled where the server would refuse it.
  isRefused: (revision: CandidateWorkspaceArtifactRevision) => boolean
  runningRevisionId: string | null
  failure: { revisionId: string; message: string } | null
  disabled: boolean
  onRestore: (revisionId: string) => void
}

type RestoreState =
  | { revisionId: string; state: "running" }
  | { revisionId: string; state: "failed"; message: string }
  | null

// The open file's renderer and draft kind, and whether the candidate can save
// it and type into its text draft. The format registry names the draft
// adapter; the server's read_only says whether the candidate can save now.
function fileEditing(
  artifact: CandidateWorkspaceArtifact | null,
  editable: boolean,
  onSave: ((input: SaveInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>) | undefined,
) {
  const renderer = artifact ? selectWorkspaceArtifactRenderer(artifact) : null
  const draftKind = artifact ? formatSpec(artifact.format).draft : null
  const savable = Boolean(editable && onSave && artifact?.latest_revision && !artifact.read_only)
  const canEditLegacy = savable && draftKind === "text" && typeof artifact?.latest_revision?.content === "string"
  return {
    renderer,
    draftKind,
    savable,
    savedDocument: renderer?.kind === "semantic_html" ? renderer.document : null,
    declaredDocument: renderer?.kind === "invalid_semantic_document",
    canEditLegacy,
    // L148: an editable Markdown text Output opens formatted in Work; its Edit
    // switch shows the Markdown text in the editor.
    plainMarkdownEditable: canEditLegacy && artifact !== null && isMarkdownTextOutput(artifact),
  }
}

// History's restore control for each revision. The server refuses a restore
// of the retired document_v1 (L697), on the file or on the revision, so none
// is offered. Other formats that take no candidate save (tsv, xml, yaml) keep it.
function historyRestoreControl({
  artifact,
  restore,
  sessionOpen,
  writable,
  saving,
}: {
  artifact: CandidateWorkspaceArtifact | null
  restore: RestoreState
  sessionOpen: boolean
  writable: boolean
  saving: boolean
}): Omit<RevisionRestoreControl, "onRestore"> | undefined {
  const latestRevision = artifact?.latest_revision
  if (!sessionOpen || !latestRevision || artifact?.format === "document_v1") return undefined
  return {
    isOffered: (revision) =>
      revision.revision_id !== latestRevision.revision_id && !revision.content_purged_at && revision.format !== "document_v1",
    // A running restore keeps its control through isOffered; the
    // running control is disabled either way.
    isRefused: (revision) =>
      !writable || revision.content_hash === latestRevision.content_hash,
    runningRevisionId: restore?.state === "running" ? restore.revisionId : null,
    failure: restore?.state === "failed" ? { revisionId: restore.revisionId, message: restore.message } : null,
    disabled: restore?.state === "running" || saving,
  }
}

// The open file's saved content and its draft: the draft edits, the deck host,
// what the candidate may edit, and the restore of an earlier revision.
export function useFileDraft({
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
}: {
  initialArtifact: CandidateWorkspaceArtifact | null
  initialRevisions: CandidateWorkspaceArtifactRevision[]
  editable: boolean
  onSave?: (input: SaveInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  onRestore?: (
    revisionId: string,
    input: CandidateWorkspaceArtifactRevisionRestoreInput,
  ) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
  onAddContext?: AddWorkspaceContext
  onDirtyChange?: (dirty: boolean) => void
  onArtifactUpdated?: (artifact: CandidateWorkspaceArtifact) => void
  tourDemo: boolean
}) {
  // Not compiled; see FileViewerPane.
  "use no memo"
  const [savedArtifact, setSavedArtifact] = useState(initialArtifact)
  const [revisions, setRevisions] = useState(initialRevisions)
  const [draft, setDraft] = useState(() => artifactContentText(initialArtifact?.latest_revision?.content))
  const [draftDirty, setDraftDirty] = useState(false)
  const [saveState, setSaveState] = useState<"clean" | "saving" | "saved" | "failed">("clean")
  const [saveError, setSaveError] = useState<string | null>(null)
  const [conflict, setConflict] = useState<CandidateWorkspaceArtifactRevision | null>(null)
  const [loadingLatest, setLoadingLatest] = useState(false)
  // The discard prompt guards both closing and restoring over unsaved text.
  const [discardPrompt, setDiscardPrompt] = useState<
    { kind: "close" } | { kind: "restore"; revisionId: string } | null
  >(null)
  const [restore, setRestore] = useState<RestoreState>(null)
  const clientSaveId = useRef<string | null>(null)
  // A retry of the same restore on the same base replays by its client save id.
  const restoreRequest = useRef<{ revisionId: string; baseRevisionId: string; clientSaveId: string } | null>(null)
  const draftBase = useRef<DraftBase | null>(null)
  // The base revision number as render state, so the notice can compare it with
  // the incoming revision. pinDraftBase keeps it in step with the ref.
  const [draftBaseRevisionNumber, setDraftBaseRevisionNumber] = useState<number | null>(null)
  const pinDraftBase = (base: DraftBase | null) => {
    draftBase.current = base
    setDraftBaseRevisionNumber(base?.revision_number ?? null)
  }
  const artifact = newestArtifact(savedArtifact, initialArtifact)
  const savedContent = artifactContentText(artifact?.latest_revision?.content)
  const {
    renderer,
    draftKind,
    savable,
    savedDocument,
    declaredDocument,
    canEditLegacy,
    plainMarkdownEditable,
  } = fileEditing(artifact, editable, onSave)
  const isDeck = draftKind === "deck"

  // Shared by Save and Restore (and a deck's Save and Load latest): each answers
  // with the artifact at its new revision. Declared before the deck host, which
  // calls it and reports its own dirty changes (notifyClean false).
  const adoptSavedArtifact = (saved: CandidateWorkspaceArtifact, notifyClean = true) => {
    setSavedArtifact(saved)
    setDraft(artifactContentText(saved.latest_revision?.content))
    setDraftDirty(false)
    pinDraftBase(null)
    if (saved.latest_revision) {
      setRevisions((current) => [
        ...current.filter((revision) => revision.revision_id !== saved.latest_revision?.revision_id),
        saved.latest_revision!,
      ])
    }
    clientSaveId.current = null
    if (notifyClean) onDirtyChange?.(false)
    onArtifactUpdated?.(saved)
  }

  // Return to editor: the conflicting revision is the newest server truth.
  const takeLatestRevision = (latest: CandidateWorkspaceArtifactRevision) => {
    if (!artifact) return
    const updated = { ...artifact, latest_revision_id: latest.revision_id, latest_revision: latest }
    setSavedArtifact(updated)
    setRevisions((current) => [
      ...current.filter((revision) => revision.revision_id !== latest.revision_id),
      latest,
    ])
    onArtifactUpdated?.(updated)
  }

  const restoreRunning = restore?.state === "running"
  const deckHost = useDeckEditorHost({
    artifact: isDeck ? artifact : null,
    editable: savable,
    demo: tourDemo,
    busy: restoreRunning,
    onSave,
    onReadLatestArtifact,
    onAddContext,
    onDirtyChange,
    onAdopt: (saved) => adoptSavedArtifact(saved, false),
    onLatestRevision: takeLatestRevision,
  })
  const outputHost = useOutputEditorHost({
    artifact: draftKind === "output" ? artifact : null,
    editable: savable,
    demo: tourDemo,
    busy: restoreRunning,
    onSave,
    onReadLatestArtifact,
    onAddContext,
    onDirtyChange,
    onAdopt: (saved) => adoptSavedArtifact(saved, false),
    onLatestRevision: takeLatestRevision,
  })
  // The deck and output editors own their drafts; a text draft lives here.
  const host = draftKind === "deck" ? deckHost : draftKind === "output" ? outputHost : null
  const draftContent = draftDirty ? draft : savedContent
  const dirty = host ? host.dirty : draftDirty
  const saving = saveState === "saving" || deckHost.saving || outputHost.saving
  const visibleRevisions = mergeRevisions(revisions, initialRevisions, artifact?.latest_revision)
  // A deck's Preview and an output's Work are their editors.
  const canEdit = canEditLegacy || Boolean(host?.canEdit)
  const latestRevision = artifact?.latest_revision ?? null

  const restoreWritable = Boolean(artifact && EDITABLE_ARTIFACT_STATUSES.has(artifact.status) && !tourDemo)

  const runRestore = async (revisionId: string) => {
    if (!onRestore || !latestRevision || !restoreWritable || restoreRunning || saving) return
    const previous = restoreRequest.current
    const request = previous?.revisionId === revisionId && previous.baseRevisionId === latestRevision.revision_id
      ? previous
      : { revisionId, baseRevisionId: latestRevision.revision_id, clientSaveId: crypto.randomUUID() }
    restoreRequest.current = request
    setRestore({ revisionId, state: "running" })
    let result: CandidateWorkspaceArtifactRevisionCreateResponse
    try {
      result = await onRestore(revisionId, {
        base_revision_id: latestRevision.revision_id,
        base_content_hash: latestRevision.content_hash,
        client_save_id: request.clientSaveId,
      })
    } catch (caught) {
      // Past the deadline the workspace routes forward and unmounts this pane.
      // While the timer is paused (L743) the workspace shows the paused page.
      if (isCandidateSessionTimeExpired(caught) || isCandidateSessionPaused(caught)) {
        setRestore(null)
        return
      }
      if (
        caught instanceof CandidateApiError &&
        caught.errorCode === "stale_base_revision" &&
        caught.currentRevision &&
        artifact
      ) {
        // Keep the newer revision as the base for the next try; a draft stays
        // on its own base, so its Save still meets the conflict view.
        const current = caught.currentRevision
        setSavedArtifact({ ...artifact, latest_revision_id: current.revision_id, latest_revision: current })
        setRevisions((existing) => [
          ...existing.filter((revision) => revision.revision_id !== current.revision_id),
          current,
        ])
        restoreRequest.current = null
        setRestore({ revisionId, state: "failed", message: RESTORE_COPY.staleBase })
        return
      }
      setRestore({
        revisionId,
        state: "failed",
        // Server-provided, already-sanitized detail passes through; only a
        // transport failure gets the restore-failed copy.
        message: caught instanceof CandidateApiError ? caught.message : RESTORE_COPY.failed,
      })
      return
    }
    restoreRequest.current = null
    setRestore(null)
    setConflict(null)
    setSaveState("clean")
    setSaveError(null)
    deckHost.discard()
    outputHost.discard()
    adoptSavedArtifact(result.artifact)
  }

  const requestRestore = (revisionId: string) => {
    if (dirty) {
      setDiscardPrompt({ kind: "restore", revisionId })
      return
    }
    void runRestore(revisionId)
  }

  const historyRestoreData = historyRestoreControl({
    artifact,
    restore,
    // Absent onRestore means the session has ended: History then offers no restore.
    sessionOpen: Boolean(onRestore),
    writable: restoreWritable,
    saving,
  })
  const historyRestore: RevisionRestoreControl | undefined = historyRestoreData
    ? { ...historyRestoreData, onRestore: requestRestore }
    : undefined

  const applyLegacyDraft = (nextValue: string) => {
    setDraft(nextValue)
    const nextDirty = nextValue !== savedContent
    if (!draftDirty && nextDirty && artifact?.latest_revision) {
      pinDraftBase({
        revision_id: artifact.latest_revision.revision_id,
        revision_number: artifact.latest_revision.revision_number,
        content_hash: artifact.latest_revision.content_hash,
      })
    } else if (!nextDirty) {
      pinDraftBase(null)
    }
    setDraftDirty(nextDirty)
    onDirtyChange?.(nextDirty)
    setSaveState("clean")
    setSaveError(null)
  }

  const cancelLegacyDraft = () => {
    setDraft(savedContent)
    setDraftDirty(false)
    pinDraftBase(null)
    onDirtyChange?.(false)
    setSaveState("clean")
    setSaveError(null)
  }

  return {
    artifact,
    renderer,
    savedContent,
    savedDocument,
    declaredDocument,
    isDeck,
    draftKind,
    host,
    setSavedArtifact,
    setRevisions,
    setDraft,
    setDraftDirty,
    saveState,
    setSaveState,
    saveError,
    setSaveError,
    conflict,
    setConflict,
    loadingLatest,
    setLoadingLatest,
    discardPrompt,
    setDiscardPrompt,
    clientSaveId,
    draftBase,
    draftBaseRevisionNumber,
    pinDraftBase,
    adoptSavedArtifact,
    takeLatestRevision,
    restoreRunning,
    deckHost,
    outputHost,
    draftContent,
    dirty,
    saving,
    visibleRevisions,
    canEditLegacy,
    plainMarkdownEditable,
    canEdit,
    latestRevision,
    runRestore,
    requestRestore,
    historyRestore,
    applyLegacyDraft,
    cancelLegacyDraft,
  }
}

export type FileDraft = ReturnType<typeof useFileDraft>
