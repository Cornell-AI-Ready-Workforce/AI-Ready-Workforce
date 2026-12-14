import type { UseQueryResult } from "@tanstack/react-query"

import type { components } from "@/lib/aiw/api-schema"
import {
  CoworkWorkspaceStateError,
  parseCoworkWorkspaceBackendState,
  type CoworkWorkspaceBackendState,
} from "@/lib/aiw/cowork-workspace"
import { CandidateApiError } from "@/lib/aiw/candidate-client"

import type { CoworkWorkspaceApi } from "./cowork-workspace"

// The workspace query's refetch, which the workspace hooks call after a write.
export type RefetchBackendState = UseQueryResult<CoworkWorkspaceBackendState>["refetch"]

// A CandidateApiError carries server-provided, already-sanitized detail, so it
// passes through; every other error (a browser TypeError like "Failed to fetch",
// a malformed-payload Error) is never shown to the candidate verbatim and
// collapses to the caller's fallback sentence.
export function candidateErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof CandidateApiError) return error.message || fallback
  return fallback
}

export const WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE = "Workspace backend is unavailable."

export function backendErrorMessage(error: unknown): string {
  return candidateErrorMessage(error, WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE)
}

export async function loadBackendState(
  api: CoworkWorkspaceApi,
  signal?: AbortSignal,
  traceParent?: string,
): Promise<WorkspaceBackendState> {
  const [artifacts, conversation, progress] = await Promise.all([
    api.listWorkspaceArtifacts(signal, traceParent),
    api.getWorkspaceConversation(signal, traceParent),
    api.getWorkspaceProgress(signal, traceParent),
  ])
  return withTimeboxState(parseCoworkWorkspaceBackendState({ artifacts, conversation, progress }))
}

type TimeboxState = components["schemas"]["CandidateWorkspaceProgressResponse"]["timebox_state"]
const TIMEBOX_STATES: readonly unknown[] = ["running", "paused", "expired"] satisfies TimeboxState[]

// The progress state with its timebox state checked. The check lives here, not
// beside the timebox_deadline_at check in lib/aiw/cowork-workspace.ts, because
// that file and lib/aiw/types.ts are at their file-size limits.
export type WorkspaceBackendState = CoworkWorkspaceBackendState & {
  progress: { timebox_state: TimeboxState }
}

// The time-up dialog (L615) reads timebox_state, so a missing or unknown value
// blocks the surface the way a bad timebox_deadline_at does. The paused page
// (L743) shows the seconds left, so a paused clock must carry them.
function withTimeboxState(state: CoworkWorkspaceBackendState): WorkspaceBackendState {
  const progress = state.progress as { timebox_state?: unknown; timebox_remaining_seconds?: unknown }
  if (!TIMEBOX_STATES.includes(progress.timebox_state)) {
    throw new CoworkWorkspaceStateError(
      'Malformed workspace progress response: "timebox_state" must be "running", "paused" or "expired"',
    )
  }
  const seconds = progress.timebox_remaining_seconds
  if (progress.timebox_state === "paused" && !(Number.isInteger(seconds) && (seconds as number) >= 0)) {
    throw new CoworkWorkspaceStateError(
      'Malformed workspace progress response: a paused clock needs "timebox_remaining_seconds" as a non-negative integer',
    )
  }
  return state as WorkspaceBackendState
}
