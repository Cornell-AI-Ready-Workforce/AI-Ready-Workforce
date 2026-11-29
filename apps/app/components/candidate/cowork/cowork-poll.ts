import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"

// The workspace poll's cadence and its failure rules, kept out of the
// component file so it stays component-only (Fast Refresh).

export const WORKSPACE_REFRESH_INTERVAL_MS = 4000
// While an assistant turn is in progress the conversation is changing (turn
// progress, imminent reply), so poll twice as fast; fall back to the idle
// cadence once no turn is active.
const WORKSPACE_ACTIVE_TURN_REFRESH_INTERVAL_MS = 2000

export function workspaceRefetchInterval(
  state: CoworkWorkspaceBackendState | undefined,
): number {
  return state?.conversation.active_turn
    ? WORKSPACE_ACTIVE_TURN_REFRESH_INTERVAL_MS
    : WORKSPACE_REFRESH_INTERVAL_MS
}

// A poll failure a loaded workspace can ride out on its cached state: the
// browser could not reach the app at all (fetch rejects with a TypeError), a
// read passed the candidate client's deadline (a TimeoutError DOMException),
// the proxy or a gateway reported overload (429) or any 5xx, or the API refused a
// read with candidate_workspace_conversation_malformed (409) because a concurrent
// write left the conversation briefly inconsistent (#412). All other 409s,
// including the attempt deadline, stay final. Everything else —
// an expired session (401), forbidden, not found, gone, or any other status —
// is a real workspace failure and still blocks the surface.
export function isTransientPollError(error: unknown): boolean {
  if (error instanceof CandidateApiError) {
    if (error.status === 409) return error.errorCode === "candidate_workspace_conversation_malformed"
    return error.status === 429 || error.status >= 500
  }
  return error instanceof TypeError || (error instanceof DOMException && error.name === "TimeoutError")
}

// Consecutive transient poll failures a loaded workspace rides out before the
// "Workspace connection lost" banner disables the composer. The failed polls
// run one cadence apart, so the banner shows about 8 s after the first failure:
// one or two isolated failures recover behind the Reconnecting strip, and a
// real outage still stops new input within seconds.
export const WORKSPACE_POLL_FAILURE_LIMIT = 3
