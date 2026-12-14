"use client"

// The output_html_v1 editor's draft adapter: the draft and the saved revision
// it was made on, the identity its selections carry to chat, the check before
// Save, the save itself (output_transaction_v1), and the conflict view's
// Return to editor. It follows the deck editor's host (deck-editor-host.tsx);
// the pane calls it, so the draft survives the Work tab leaving and returning.

import { useRef, useState } from "react"

import { CandidateApiError, isCandidateSessionPaused, isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceArtifactRevision,
  CandidateWorkspaceArtifactRevisionCreateInput,
  CandidateWorkspaceArtifactRevisionCreateResponse,
} from "@/lib/aiw/types"

import type { AddWorkspaceContext, ContextSelectionSource } from "@/components/candidate/cowork/context-selection"
import { SAVE_FAILED_MESSAGE } from "@/components/candidate/cowork/deck-editor-host"
import {
  isOutputDirty,
  outputElement,
  outputOps,
  type OutputDraft,
  resetOutputDraft,
  validateOutputDraft,
} from "./output-editor"
import { type OutputParallelEdit, rebaseOutputDraft } from "./output-rebase"
import { outputRefusalMessage } from "./output-refusals"
import { useOutputView } from "./output-view-state"

type Revision = CandidateWorkspaceArtifactRevision
/** A refused save's rule and location fields, as the server (or the browser mirror) names them. */
export type OutputRefusal = { rule: string; elementId: string | null; ruleDetail: string | null; hint: string | null }

// error is the candidate's sentence for the refusal (outputRefusalMessage); the
// refusal keeps the rule and its location fields with it.
type SaveStatus = { state: "clean" | "saving" } | { state: "failed"; error: string | null; refusal?: OutputRefusal }

function bodyOf(revision: Revision | null): string | null {
  return typeof revision?.content === "string" ? revision.content : null
}

/** Marks the element a save refusal names (null clears the mark). Answers its slide, if any. */
function markElement(draft: OutputDraft, id: string | null): number | null {
  for (const marked of Array.from(draft.main.querySelectorAll("[data-output-highlight]"))) marked.removeAttribute("data-output-highlight")
  const element = id === null ? null : outputElement(draft, id)
  element?.setAttribute("data-output-highlight", "")
  const slide = element?.closest("section[data-slide]")?.getAttribute("data-slide")
  return slide ? Number(slide) : null
}


export function useOutputEditorHost({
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
}: {
  // The open file when it is an output, else null.
  artifact: CandidateWorkspaceArtifact | null
  // The candidate can save this file now (the server's read_only, in a running session).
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
  onAdopt: (artifact: CandidateWorkspaceArtifact) => void
  // Return to editor made this revision the newest saved one.
  onLatestRevision: (revision: Revision) => void
}) {
  // The saved revision the draft was made on, pinned while the draft is dirty.
  const [pinned, setPinned] = useState<Revision | null>(null)
  // Return to editor's draft on the newer revision, and the elements both sides changed.
  const [rebased, setRebased] = useState<{ draft: OutputDraft; parallel: OutputParallelEdit[] } | null>(null)
  // Return to editor's changes with no place in the newer revision. They are
  // not in the draft, so the editor stays dirty until Cancel discards them.
  const [unresolved, setUnresolved] = useState<OutputParallelEdit[]>([])
  const [conflict, setConflict] = useState<Revision | null>(null)
  const [status, setStatus] = useState<SaveStatus>({ state: "clean" })
  const [loadingLatest, setLoadingLatest] = useState(false)
  // A retry of the same ops on the same base keeps its client save id.
  const saveRequest = useRef<{ payload: string; clientSaveId: string } | null>(null)
  // The save that is running; a Send or an Add to chat during it waits for it.
  const runningSave = useRef<Promise<CandidateWorkspaceArtifact | null> | null>(null)

  const baseline = pinned ?? artifact?.latest_revision ?? null
  // The draft differs from its saved revision.
  const draftDirty = pinned !== null
  const dirty = draftDirty || unresolved.length > 0
  const saveBlocked = busy || status.state === "saving"

  // The draft and the unresolved changes change only here, so the pane hears each dirty change once.
  const settle = (next: { pinned: Revision | null; rebased: typeof rebased; unresolved: OutputParallelEdit[] }) => {
    setPinned(next.pinned)
    setRebased(next.rebased)
    setUnresolved(next.unresolved)
    const nextDirty = next.pinned !== null || next.unresolved.length > 0
    if (nextDirty !== dirty) onDirtyChange?.(nextDirty)
  }

  const changeDraft = (nextDraftDirty: boolean) => {
    // A rebased draft that becomes clean stays, with its undo history; what it
    // reported about both sides' changes no longer holds.
    settle(nextDraftDirty
      ? { pinned: pinned ?? baseline, rebased, unresolved }
      : { pinned: null, rebased: rebased && { draft: rebased.draft, parallel: [] }, unresolved })
    setStatus({ state: "clean" })
  }

  const reserved = new Set(unresolved.map((edit) => edit.id))
  const view = useOutputView(bodyOf(baseline), changeDraft, rebased?.draft ?? null, reserved)
  const conflictView = useOutputView(bodyOf(conflict))
  const canEdit = Boolean(editable && onSave && baseline && view.draft)
  const contextSource: ContextSelectionSource | null = artifact && baseline && onAddContext
    ? {
        sourceKind: "artifact_revision",
        sourceId: artifact.artifact_id,
        sourceRevisionId: baseline.revision_id,
        sourceContentHash: baseline.content_hash,
        // An output selection names its element id, as a deck one does.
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

  const saveDraft = async (): Promise<CandidateWorkspaceArtifact | null> => {
    const draft = view.draft
    if (demo || !canEdit || !draftDirty || saveBlocked || !draft || !baseline || !onSave) return null
    markElement(draft, null)
    const rule = validateOutputDraft(draft)
    if (rule) {
      setStatus({ state: "failed", error: outputRefusalMessage(rule), refusal: { rule, elementId: null, ruleDetail: null, hint: null } })
      return null
    }
    const ops = outputOps(draft)
    const payload = JSON.stringify([baseline.revision_id, ops])
    const request = saveRequest.current?.payload === payload ? saveRequest.current : { payload, clientSaveId: crypto.randomUUID() }
    saveRequest.current = request
    setStatus({ state: "saving" })
    let result: CandidateWorkspaceArtifactRevisionCreateResponse
    try {
      result = await onSave({ schema_version: "output_transaction_v1", base_revision_id: baseline.revision_id, client_save_id: request.clientSaveId, ops })
    } catch (caught) {
      // Past the deadline, or while the timer is paused (L743), the workspace
      // moves on by itself; neither is a save error, and the draft stays.
      if (isCandidateSessionTimeExpired(caught) || isCandidateSessionPaused(caught)) {
        setStatus({ state: "clean" })
        return null
      }
      if (caught instanceof CandidateApiError && caught.errorCode === "stale_base_revision" && caught.currentRevision) {
        setConflict(caught.currentRevision)
        setStatus({ state: "failed", error: null })
        return null
      }
      if (caught instanceof CandidateApiError && caught.errorCode === "output_html_invalid" && caught.rule) {
        // The refused element is marked; the draft stays.
        const slide = markElement(draft, caught.elementId)
        if (slide !== null) view.setSlide(slide)
        setStatus({
          state: "failed",
          error: outputRefusalMessage(caught.rule),
          refusal: { rule: caught.rule, elementId: caught.elementId, ruleDetail: caught.ruleDetail, hint: caught.hint },
        })
        return null
      }
      setStatus({ state: "failed", error: caught instanceof CandidateApiError ? caught.message : SAVE_FAILED_MESSAGE })
      return null
    }
    clear(true)
    onAdopt(result.artifact)
    // Unresolved changes keep the editor dirty through the save.
    if (unresolved.length === 0) onDirtyChange?.(false)
    return result.artifact
  }

  const save = (): Promise<CandidateWorkspaceArtifact | null> => {
    if (!runningSave.current) {
      runningSave.current = saveDraft().finally(() => {
        runningSave.current = null
      })
    }
    return runningSave.current
  }

  // Add to chat on a draft with changes saves it first, so the item names the
  // new revision, whose text is the quoted text.
  const addContext: AddWorkspaceContext | undefined = onAddContext
    ? async (input) => {
        if (!draftDirty) return onAddContext(input)
        const saved = (await save())?.latest_revision
        if (!saved) throw new Error("The draft was not saved.")
        return onAddContext({ ...input, source_revision_id: saved.revision_id, source_content_hash: saved.content_hash })
      }
    : undefined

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

  const loadLatest = async () => {
    const updated = await readLatest()
    if (!updated) return
    clear(false)
    onAdopt(updated)
    if (dirty) onDirtyChange?.(false)
  }

  const loadNewer = async () => {
    const updated = await readLatest()
    if (updated?.latest_revision) setConflict(updated.latest_revision)
  }

  // Return to editor: the conflicting revision becomes the draft's saved
  // file, and the candidate's changes move onto it.
  const returnToEditor = () => {
    const latestSource = bodyOf(conflict)
    if (!conflict || !view.draft || !conflictView.document || latestSource === null) {
      setConflict(null)
      return
    }
    const next = rebaseOutputDraft(view.draft, conflictView.document, latestSource, reserved)
    setConflict(null)
    setStatus({ state: "clean" })
    saveRequest.current = null
    onLatestRevision(conflict)
    const kept = [...unresolved, ...next.unresolved]
    if (isOutputDirty(next.draft)) settle({ pinned: conflict, rebased: next, unresolved: kept })
    else settle({ pinned: null, rebased: null, unresolved: kept })
  }

  // Cancel discards the draft's changes and the unresolved ones.
  const cancel = () => {
    if (view.draft) resetOutputDraft(view.draft)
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
    baseRevision: pinned,
    save,
    cancel,
    discard: () => clear(false),
    loadLatest,
    loadNewer,
    returnToEditor,
  }
}
