"use client"

import { useState } from "react"

import {
  mergeCoworkWorkspaceBackendState,
  type CoworkDeliverable,
  type CoworkWorkspaceSnapshot,
} from "@/lib/aiw/cowork-workspace"
import {
  CandidateApiError,
  CANDIDATE_DELIVERABLE_ARTIFACT_INELIGIBLE_ERROR_CODE,
  CANDIDATE_DELIVERABLE_DUPLICATE_ERROR_CODE,
  CANDIDATE_DELIVERABLE_UNLINKED_ERROR_CODE,
  CANDIDATE_REQUEST_FAILED_MESSAGE,
  CANDIDATE_SESSION_SUBMIT_PAUSED_ERROR_CODE,
  CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE,
  CANDIDATE_WORKSPACE_CHANGED_DURING_SUBMIT_ERROR_CODE,
  isCandidateSessionPaused,
  isCandidateSessionTimeExpired,
} from "@/lib/aiw/candidate-client"

import type { CoworkWorkspaceApi } from "./cowork-workspace"
import {
  backendErrorMessage,
  WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE,
  type RefetchBackendState,
} from "./cowork-workspace-backend"
import type { CoworkSubmitResult } from "./submit-deliverables"

// L115 wording (owner pick, 4 Oct 2026)
const DELIVERABLE_LINK_REFUSED_MESSAGE = "This file is already linked to another deliverable."

// A CandidateApiError keeps its sanitized detail; anything else gets the
// workspace-unavailable message, never a raw browser error.
function linkReReadError(error: unknown): Error {
  return error instanceof CandidateApiError ? error : new Error(WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE)
}

function isDeliverableLinkRefused(error: unknown): boolean {
  return (
    error instanceof CandidateApiError &&
    error.status === 409 &&
    error.errorCode === CANDIDATE_DELIVERABLE_ARTIFACT_INELIGIBLE_ERROR_CODE
  )
}

export function deliverableContractMatches(
  frozen: CoworkWorkspaceSnapshot["task"]["deliverables"],
  projected: CoworkWorkspaceSnapshot["task"]["deliverables"],
): boolean {
  if (frozen.length === 0 || projected.length !== frozen.length) return false
  const frozenKeys = new Set(frozen.map((deliverable) => deliverable.key))
  const projectedKeys = new Set(projected.map((deliverable) => deliverable.key))
  return (
    frozenKeys.size === frozen.length &&
    projectedKeys.size === projected.length &&
    [...frozenKeys].every((key) => projectedKeys.has(key))
  )
}

export function deliverableValidationKey(deliverables: CoworkDeliverable[]): string {
  return deliverables
    .map(
      (deliverable) =>
        `${deliverable.key}:${deliverable.selectedArtifactId ?? ""}`,
    )
    .join("|")
}

// The deliverable slots: linking a file to a slot, and the submit that checks
// every slot is linked.
export function useDeliverableSelection({
  api,
  snapshot,
  onSubmit,
  refetchBackendState,
  routeForwardOnTimeExpiry,
}: {
  api: CoworkWorkspaceApi | null
  snapshot: CoworkWorkspaceSnapshot
  onSubmit?: () => Promise<CoworkSubmitResult>
  refetchBackendState: RefetchBackendState
  routeForwardOnTimeExpiry: () => void
}) {
  const [deliverableSelection, setDeliverableSelection] = useState<{
    pendingKey: string | null
    error: string | null
  }>({ pendingKey: null, error: null })

  // WS19 P-3: the terminal submit is a server action, so a submit racing the
  // freeze surfaces the marker as a plain detail STRING (not a CandidateApiError).
  // The session is being finalized as submitted, so route forward and report
  // success rather than letting SubmitDeliverables render a raw error.
  const handleSubmitWithExpiry = onSubmit
    ? async (): Promise<CoworkSubmitResult> => {
        const result = await onSubmit()
        if (!result.ok && result.error?.includes(CANDIDATE_SESSION_TIME_EXPIRED_ERROR_CODE)) {
          routeForwardOnTimeExpiry()
          return { ok: true }
        }
        // L743: another tab paused the timer. The re-read shows the paused page,
        // so the submit shows no error.
        if (!result.ok && result.error?.includes(CANDIDATE_SESSION_SUBMIT_PAUSED_ERROR_CODE)) {
          await refetchBackendState()
          return { ok: false, paused: true }
        }
        // Card 71: the server refuses a submit with an unlinked slot or with two
        // slots on one file. Re-read the slots first. An unlinked slot reopens its
        // linking dialog with no error; a duplicate shows the refused-link sentence
        // against the re-read slots. A failed re-read shows its own error.
        const unlinked = !result.ok && result.error?.includes(CANDIDATE_DELIVERABLE_UNLINKED_ERROR_CODE)
        const duplicate = !result.ok && result.error?.includes(CANDIDATE_DELIVERABLE_DUPLICATE_ERROR_CODE)
        if (unlinked || duplicate) {
          const refreshed = await refetchBackendState()
          if (refreshed.isError || !refreshed.data) {
            return { ok: false, error: backendErrorMessage(refreshed.error) }
          }
          if (unlinked) return { ok: false, deliverableUnlinked: true }
          return {
            ok: false,
            error: DELIVERABLE_LINK_REFUSED_MESSAGE,
            validationKey: deliverableValidationKey(
              mergeCoworkWorkspaceBackendState(snapshot, refreshed.data).task.deliverables,
            ),
          }
        }
        // A submit that raced a file or link change shows a sentence, never the
        // raw code; Submit can run again.
        if (!result.ok && result.error?.includes(CANDIDATE_WORKSPACE_CHANGED_DURING_SUBMIT_ERROR_CODE)) {
          return { ok: false, error: CANDIDATE_REQUEST_FAILED_MESSAGE }
        }
        return result
      }
    : undefined

  const selectDeliverable = (deliverableKey: string, artifactId: string | null) => {
    if (!api?.selectWorkspaceDeliverable || deliverableSelection.pendingKey) return
    setDeliverableSelection({ pendingKey: deliverableKey, error: null })
    void api.selectWorkspaceDeliverable(deliverableKey, artifactId)
      .then(() => refetchBackendState())
      .catch((error) => {
        if (isCandidateSessionTimeExpired(error)) {
          routeForwardOnTimeExpiry()
          return
        }
        // Paused from another tab (L743): the re-read shows the paused page.
        if (isCandidateSessionPaused(error)) {
          void refetchBackendState()
          return
        }
        if (isDeliverableLinkRefused(error)) {
          // Another slot took the file first: show why, then re-read the slots.
          setDeliverableSelection({ pendingKey: null, error: DELIVERABLE_LINK_REFUSED_MESSAGE })
          void refetchBackendState()
          return
        }
        setDeliverableSelection({ pendingKey: null, error: backendErrorMessage(error) })
      })
      .finally(() => {
        setDeliverableSelection((current) =>
          current.pendingKey === deliverableKey ? { ...current, pendingKey: null } : current,
        )
      })
  }

  // Awaitable link for the Submit fallback (owner design B): link the slot and
  // return the re-read slots, so SubmitDeliverables opens the next unlinked slot
  // or submits once every slot is linked (card 71). It takes the SAME selection
  // lock as a direct slot link (pendingKey), so slots and Submit stay inert until
  // it settles and a slow link can't race a second selection. A deadline race
  // routes forward.
  const linkDeliverable = async (deliverableKey: string, artifactId: string) => {
    if (!api?.selectWorkspaceDeliverable) throw new Error("Deliverable linking is unavailable.")
    setDeliverableSelection({ pendingKey: deliverableKey, error: null })
    let refreshed: Awaited<ReturnType<typeof refetchBackendState>>
    try {
      await api.selectWorkspaceDeliverable(deliverableKey, artifactId)
      refreshed = await refetchBackendState()
    } catch (error) {
      if (isCandidateSessionTimeExpired(error)) routeForwardOnTimeExpiry()
      // L743: the re-read shows the paused page; the caller closes its dialog.
      if (isCandidateSessionPaused(error)) void refetchBackendState()
      if (isDeliverableLinkRefused(error)) {
        void refetchBackendState()
        throw new Error(DELIVERABLE_LINK_REFUSED_MESSAGE)
      }
      throw error
    } finally {
      setDeliverableSelection((current) =>
        current.pendingKey === deliverableKey ? { ...current, pendingKey: null } : current,
      )
    }
    // A failed re-read keeps the cached slots, where the link just made looks
    // undone; show the failure instead of offering the same link again.
    if (refreshed.isError || !refreshed.data) throw linkReReadError(refreshed.error)
    const deliverables = mergeCoworkWorkspaceBackendState(snapshot, refreshed.data).task.deliverables
    return { validationKey: deliverableValidationKey(deliverables), deliverables }
  }

  return { deliverableSelection, handleSubmitWithExpiry, selectDeliverable, linkDeliverable }
}
