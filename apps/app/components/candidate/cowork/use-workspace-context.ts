"use client"

import { useState } from "react"
import type { QueryClient, QueryKey } from "@tanstack/react-query"

import { isCandidateSessionTimeExpired } from "@/lib/aiw/candidate-client"
import type {
  CandidateWorkspaceContextItemCreateInput,
  CandidateWorkspaceContextItemListResponse,
} from "@/lib/aiw/types"

import type { CoworkWorkspaceApi } from "./cowork-workspace"

// The chat context: text the candidate adds from a selection, and removes from
// the composer before it goes out with the next message.
export function useWorkspaceContext({
  api,
  queryClient,
  contextQueryKey,
  contextApiReady,
  workspaceContext,
  workspaceMutable,
  setBackendActionError,
  routeForwardOnTimeExpiry,
}: {
  api: CoworkWorkspaceApi | null
  queryClient: QueryClient
  contextQueryKey: QueryKey
  contextApiReady: boolean
  workspaceContext: CandidateWorkspaceContextItemListResponse | undefined
  workspaceMutable: boolean
  setBackendActionError: (error: string | null) => void
  routeForwardOnTimeExpiry: () => void
}) {
  const [removingContextId, setRemovingContextId] = useState<string | null>(null)
  const pendingContextItems = workspaceContext?.items ?? []
  const addWorkspaceContext = contextApiReady && workspaceMutable && workspaceContext
    ? async (input: CandidateWorkspaceContextItemCreateInput) => {
        setBackendActionError(null)
        try {
          const item = await api!.addWorkspaceContext!(input)
          queryClient.setQueryData<CandidateWorkspaceContextItemListResponse>(
            contextQueryKey,
            (current) => ({
              items: [
                ...(current?.items ?? []).filter(
                  (candidate) => candidate.context_item_id !== item.context_item_id,
                ),
                item,
              ],
            }),
          )
          queueMicrotask(() => {
            document.querySelector<HTMLTextAreaElement>("#cowork-tour-composer textarea")?.focus()
          })
          return item
        } catch (error) {
          if (isCandidateSessionTimeExpired(error)) routeForwardOnTimeExpiry()
          setBackendActionError("Couldn’t add the selected text to chat. Select it again and retry.")
          throw error
        }
      }
    : undefined

  const removeWorkspaceContext = async (contextItemId: string) => {
    if (!api?.removeWorkspaceContext || removingContextId) return
    setRemovingContextId(contextItemId)
    setBackendActionError(null)
    // The reset is mirrored on both paths instead of a finally clause, which
    // React Compiler cannot lower.
    try {
      await api.removeWorkspaceContext(contextItemId)
      queryClient.setQueryData<CandidateWorkspaceContextItemListResponse>(
        contextQueryKey,
        (current) => ({
          items: (current?.items ?? []).filter(
            (item) => item.context_item_id !== contextItemId,
          ),
        }),
      )
      setRemovingContextId(null)
    } catch (error) {
      if (isCandidateSessionTimeExpired(error)) routeForwardOnTimeExpiry()
      setBackendActionError("Couldn’t remove that chat context. Try again.")
      setRemovingContextId(null)
    }
  }

  return { pendingContextItems, addWorkspaceContext, removingContextId, removeWorkspaceContext }
}

export type WorkspaceContextState = ReturnType<typeof useWorkspaceContext>
