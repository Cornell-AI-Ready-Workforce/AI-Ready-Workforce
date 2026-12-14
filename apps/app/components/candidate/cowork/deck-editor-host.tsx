"use client"

// The deck editor's host in the file pane: the draft and the saved revision it
// was made on, the identity its selections carry to chat, the check before
// Save, the save itself, and the conflict view with Return to editor. The
// state lives in useDeckEditorHost, which the pane calls, so the draft
// survives the Preview tab leaving (History) and coming back.

import { useRef, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { CandidateApiError, isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactRevision,
  CandidateWorkspaceArtifactRevisionCreateInput,
  CandidateWorkspaceArtifactRevisionCreateResponse,
} from "@/lib/aiw/types"

import type { AddWorkspaceContext, ContextSelectionSource } from "./context-selection"
import {
  type DeckDraft,
  deckRefusalMessage,
  draftOps,
  isDraftDirty,
  markDraftElement,
  MAX_DECK_OPS,
  type ParallelEdit,
  rebaseDraft,
  resetDraft,
  validateDraft,
} from "./deck-editor"
import { DeckConflictView, DeckPreview, useDeckView } from "./deck-preview"
import { DeckSaveRow } from "./save-row"

// A browser TypeError like "Failed to fetch" never reaches the candidate
// verbatim: every editor in the file pane mirrors the send-failure rule with this copy.
export const SAVE_FAILED_MESSAGE = "Your changes weren’t saved. Check your connection and try again."

type Revision = CandidateWorkspaceArtifactRevision

type SaveStatus = { state: "clean" | "saving" } | { state: "failed"; error: string | null }

function deckSource(revision: Revision | null): string | null {
  return typeof revision?.content === "string" ? revision.content : null
}

export type DeckEditorHostOptions = {
  // The open file when it is a deck, else null.
  artifact: CandidateWorkspaceArtifact | null
  // An editable Output in a running session.
  editable: boolean
  // The tour is demonstrating the editor: the draft is a throwaway, so no
  // save path (Save, Cmd+S, Send, Add to chat) writes a revision from it.
  demo: boolean
  // A History restore is running: no save starts until it settles.
  busy: boolean
  onSave?: (input: CandidateWorkspaceArtifactRevisionCreateInput) => Promise<CandidateWorkspaceArtifactRevisionCreateResponse>
  onReadLatestArtifact?: () => Promise<CandidateWorkspaceArtifact>
  onAddContext?: AddWorkspaceContext
  onDirtyChange?: (dirty: boolean) => void
  // A save or Load latest answered with this artifact; the draft is gone.
  // The host reports its own dirty changes, so adoption reports none.
  onAdopt: (artifact: CandidateWorkspaceArtifact) => void
  // Return to editor made this revision the newest saved one.
  onLatestRevision: (revision: Revision) => void
}

export type DeckEditorHost = ReturnType<typeof useDeckEditorHost>

export function useDeckEditorHost({
  artifact,
  editable,
  demo,
  busy,
  onSave,
  onReadLatestArtifact,
  onAddContext,
  onDirtyChange,
  onAdopt,
  onLatestRevision,
}: DeckEditorHostOptions) {
  // The saved revision the draft was made on, pinned while the draft is dirty:
  // its deck is the one the draft is compared with, and its id and hash name
  // the selections sent to chat. A newer revision waits behind Load latest.
  const [pinned, setPinned] = useState<Revision | null>(null)
  // Return to editor's draft on the newer revision, and the elements both sides changed.
  const [rebased, setRebased] = useState<{ draft: DeckDraft; parallel: ParallelEdit[] } | null>(null)
  // Return to editor's changes with no place in the newer revision. They are
  // not in the draft, so the editor stays dirty until Cancel discards them.
  const [unresolved, setUnresolved] = useState<ParallelEdit[]>([])
  const [conflict, setConflict] = useState<Revision | null>(null)
  const [status, setStatus] = useState<SaveStatus>({ state: "clean" })
  const [loadingLatest, setLoadingLatest] = useState(false)
  // A retry of the same ops on the same base keeps its client save id; changed ops get a new one.
  const saveRequest = useRef<{ payload: string; clientSaveId: string } | null>(null)
  // The save that is running. A Send or an Add to chat during it waits for that
  // save, so it never finds Save blocked and drops the message without a reason.
  const runningSave = useRef<Promise<CandidateWorkspaceArtifact | null> | null>(null)

  const baseline = pinned ?? artifact?.latest_revision ?? null
  // The draft differs from its saved revision.
  const draftDirty = pinned !== null
  const dirty = draftDirty || unresolved.length > 0
  // One check for the Save button and Ctrl/Cmd+S: a running restore or save excludes another save.
  const saveBlocked = busy || status.state === "saving"

  // The draft and the unresolved changes change only here, so the pane hears each dirty change once.
  const settle = (next: { pinned: Revision | null; rebased: typeof rebased; unresolved: ParallelEdit[] }) => {
    setPinned(next.pinned)
    setRebased(next.rebased)
    setUnresolved(next.unresolved)
    const nextDirty = next.pinned !== null || next.unresolved.length > 0
    if (nextDirty !== dirty) onDirtyChange?.(nextDirty)
  }

  // Every edit of the draft lands here; the first pins the revision it was made on.
  const changeDraft = (nextDraftDirty: boolean) => {
    settle(nextDraftDirty ? { pinned: pinned ?? baseline, rebased, unresolved } : { pinned: null, rebased: null, unresolved })
    setStatus({ state: "clean" })
  }

  const reserved = new Set(unresolved.map((edit) => edit.id))
  const view = useDeckView(deckSource(baseline), changeDraft, rebased?.draft ?? null, reserved)
  const conflictView = useDeckView(deckSource(conflict))
  const canEdit = Boolean(editable && onSave && baseline && view.draft)
  const contextSource: ContextSelectionSource | null = artifact && baseline && onAddContext
    ? {
        sourceKind: "artifact_revision",
        sourceId: artifact.artifact_id,
        sourceRevisionId: baseline.revision_id,
        sourceContentHash: baseline.content_hash,
        // A deck selection names its element id, as a document one names its block.
        selectionMode: "document",
      }
    : null

  // Clears the draft's state; the unresolved changes go only when discarded too.
  const clear = (keepUnresolved: boolean) => {
    setPinned(null)
    setRebased(null)
    if (!keepUnresolved) setUnresolved([])
    setConflict(null)
    setStatus({ state: "clean" })
    saveRequest.current = null
  }

  // Answers the adopted artifact, or null when nothing was saved.
  const save = (): Promise<CandidateWorkspaceArtifact | null> => {
    if (!runningSave.current) {
      runningSave.current = saveDraft().finally(() => {
        runningSave.current = null
      })
    }
    return runningSave.current
  }

  const saveDraft = async (): Promise<CandidateWorkspaceArtifact | null> => {
    const draft = view.draft
    if (demo || !canEdit || !draftDirty || saveBlocked || !draft || !baseline || !onSave) return null
    markDraftElement(draft, null)
    const ops = draftOps(draft)
    // The edited deck passes the sanitizer's own rules before any op is sent.
    const refusal = validateDraft(draft) ?? (ops.length > MAX_DECK_OPS ? "op_count" : null)
    if (refusal) {
      setStatus({ state: "failed", error: deckRefusalMessage(refusal) })
      return null
    }
    const payload = JSON.stringify([baseline.revision_id, ops])
    const request = saveRequest.current?.payload === payload
      ? saveRequest.current
      : { payload, clientSaveId: crypto.randomUUID() }
    saveRequest.current = request
    setStatus({ state: "saving" })
    let result: CandidateWorkspaceArtifactRevisionCreateResponse
    try {
      result = await onSave({ base_revision_id: baseline.revision_id, client_save_id: request.clientSaveId, ops })
    } catch (caught) {
      // Past the attempt deadline the workspace routes forward and unmounts this editor read-only.
      // While the timer is paused (L743) the workspace shows the paused page; the draft stays.
      if (isCandidateSessionTimeExpired(caught) || isCandidateSessionPaused(caught)) {
        setStatus({ state: "clean" })
        return null
      }
      if (caught instanceof CandidateApiError && caught.errorCode === "stale_base_revision" && caught.currentRevision) {
        setConflict(caught.currentRevision)
        setStatus({ state: "failed", error: null })
        return null
      }
      if (caught instanceof CandidateApiError && caught.errorCode === "deck_html_invalid" && caught.rule) {
        // The refused element is marked on its slide; the draft stays.
        const slide = markDraftElement(draft, caught.elementId)
        if (slide !== null) view.setSlide(slide)
        setStatus({ state: "failed", error: deckRefusalMessage(caught.rule) })
        return null
      }
      // Server-provided, already-sanitized detail passes through.
      setStatus({ state: "failed", error: caught instanceof CandidateApiError ? caught.message : SAVE_FAILED_MESSAGE })
      return null
    }
    clear(true)
    onAdopt(result.artifact)
    // Unresolved changes keep the editor dirty through the save.
    if (unresolved.length === 0) onDirtyChange?.(false)
    return result.artifact
  }

  // Add to chat on a draft with changes saves it first, so the item names the
  // new revision, whose text is the quoted text. A failed save adds nothing;
  // its reason shows in the Save row or the conflict view.
  const addContext: AddWorkspaceContext | undefined = onAddContext
    ? async (input) => {
        if (!draftDirty) return onAddContext(input)
        const saved = (await save())?.latest_revision
        if (!saved) throw new Error("The deck draft was not saved.")
        return onAddContext({ ...input, source_revision_id: saved.revision_id, source_content_hash: saved.content_hash })
      }
    : undefined

  // A failed read keeps the draft and any conflict.
  const readLatest = async (): Promise<CandidateWorkspaceArtifact | null> => {
    if (!onReadLatestArtifact || loadingLatest) return null
    setLoadingLatest(true)
    let updated: CandidateWorkspaceArtifact | null = null
    try {
      updated = await onReadLatestArtifact()
    } catch {
      updated = null
    }
    setLoadingLatest(false)
    if (!updated?.latest_revision) {
      setStatus({ state: "failed", error: SAVE_FAILED_MESSAGE })
      return null
    }
    return updated
  }

  // Load latest in the conflict view: the server is re-read, not the cached conflict.
  const loadLatest = async () => {
    const updated = await readLatest()
    if (!updated) return
    clear(false)
    onAdopt(updated)
    if (dirty) onDirtyChange?.(false)
  }

  // The floating notice's Load latest routes into the same conflict view.
  const loadNewer = async () => {
    const updated = await readLatest()
    if (updated?.latest_revision) setConflict(updated.latest_revision)
  }

  // Return to editor: the conflicting revision becomes the draft's saved deck,
  // and the candidate's changes move onto it, so expected_text and the
  // selection identity come from that revision.
  const returnToEditor = () => {
    const latestSource = deckSource(conflict)
    if (!conflict || !view.draft || !conflictView.deck || latestSource === null) {
      setConflict(null)
      return
    }
    const next = rebaseDraft(view.draft, conflictView.deck, latestSource, reserved)
    setConflict(null)
    setStatus({ state: "clean" })
    saveRequest.current = null
    onLatestRevision(conflict)
    // Unresolved changes stay, whether or not anything of the draft is left to
    // save. Each row has its own key: an element id can come back.
    const kept = [...unresolved, ...next.unresolved]
    if (isDraftDirty(next.draft)) settle({ pinned: conflict, rebased: next, unresolved: kept })
    else settle({ pinned: null, rebased: null, unresolved: kept })
  }

  // Cancel discards the draft's changes and the unresolved ones.
  const cancel = () => {
    if (view.draft) resetDraft(view.draft)
    view.edited()
    if (unresolved.length > 0) settle({ pinned: null, rebased: null, unresolved: [] })
  }

  return {
    view,
    conflictView,
    dirty,
    draftDirty,
    canEdit,
    contextSource,
    onAddContext: addContext,
    conflict,
    status,
    saving: status.state === "saving",
    saveBlocked,
    loadingLatest,
    canReadLatest: Boolean(onReadLatestArtifact),
    parallel: rebased?.parallel ?? [],
    unresolved,
    baseRevisionNumber: pinned?.revision_number ?? null,
    // The revision a dirty draft was made on; null while the draft is clean.
    baseRevision: pinned,
    save,
    cancel,
    discard: () => clear(false),
    loadLatest,
    loadNewer,
    returnToEditor,
  }
}

// A deck's row names its slide; an output document's has none.
type EditRow = Omit<ParallelEdit, "slide"> & { slide: number | null }

function ParallelEditRow({ edit }: { edit: EditRow }) {
  return (
    <TableRow>
      <TableCell className="align-top">{edit.slide === null ? null : `Slide ${edit.slide}`}</TableCell>
      <TableCell className="whitespace-pre-wrap align-top">{edit.mine ?? "—"}</TableCell>
      <TableCell className="whitespace-pre-wrap align-top">{edit.latest ?? "—"}</TableCell>
    </TableRow>
  )
}

// What Return to editor found changed on both sides (the draft keeps the
// candidate's version; the latest saved one stays in History), and the
// changes with no place in the latest version (kept here until Cancel).
// Shared with the output_html_v1 editor.
export function DeckParallelEdits({ parallel, unresolved }: { parallel: EditRow[]; unresolved: EditRow[] }) {
  return (
    <div role="alert" className="rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-4">
      <Table className="text-[14px]">
        <TableHeader>
          <TableRow>
            <TableHead><span className="sr-only">Slide</span></TableHead>
            <TableHead>
              Your draft{" "}
              <Badge
                variant="warn"
                title="Your version is kept for these elements"
              >
                ?
              </Badge>
            </TableHead>
            <TableHead>Latest saved version</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {[...parallel, ...unresolved].map((edit) => <ParallelEditRow key={edit.key} edit={edit} />)}
        </TableBody>
      </Table>
    </div>
  )
}

// onCancel runs after Cancel has discarded the draft.
export function DeckEditorHost({ host, tourDemo = false, onCancel }: { host: DeckEditorHost; tourDemo?: boolean; onCancel?: () => void }) {
  const { conflict, status } = host
  const error = status.state === "failed" ? status.error : null
  return (
    <div className="flex flex-col gap-3">
      {/* The draft stays below the conflict view. */}
      {conflict && host.canEdit ? (
        <DeckConflictView
          loading={host.loadingLatest}
          error={error}
          onReturn={host.returnToEditor}
          onLoadLatest={host.canReadLatest ? () => void host.loadLatest() : undefined}
        >
          <DeckPreview view={host.conflictView} contextSource={null} />
        </DeckConflictView>
      ) : null}
      {host.parallel.length + host.unresolved.length > 0 && !conflict
        ? <DeckParallelEdits parallel={host.parallel} unresolved={host.unresolved} />
        : null}
      <DeckPreview
        view={host.view}
        contextSource={host.contextSource}
        onAddContext={host.onAddContext}
        editable={host.canEdit && !host.saveBlocked}
        footer={host.canEdit && host.dirty && !conflict ? (
          <DeckSaveRow
            saving={host.saving}
            failed={status.state === "failed"}
            error={error}
            // Unresolved changes alone leave nothing to save; Cancel discards them.
            // The tour's draft is never saved.
            disabled={host.saveBlocked || !host.draftDirty || tourDemo}
            onCancel={() => {
              host.cancel()
              onCancel?.()
            }}
            onSave={() => void host.save()}
          />
        ) : null}
      />
    </div>
  )
}
