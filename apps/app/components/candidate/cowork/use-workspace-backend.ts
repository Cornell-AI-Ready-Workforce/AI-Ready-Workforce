"use client"

import { useCallback, useRef, useState, useSyncExternalStore } from "react"
import { onlineManager, useQuery, type QueryClient, type QueryKey } from "@tanstack/react-query"
import { useCandidateTelemetry } from "@/hooks/use-candidate-telemetry"
import { useMountEffect } from "@/hooks/use-mount-effect"

import { mergeCoworkWorkspaceBackendState, type CoworkWorkspaceSnapshot } from "@/lib/aiw/cowork-workspace"
import type { CandidateApiClient } from "@/lib/aiw/candidate-client"
import {
  navigationStartTime,
  startPerformanceMeasurement,
  type PerformanceMeasurement,
  type PerformanceOutcome,
} from "@/lib/aiw/performance"

import {
  isTransientPollError,
  workspaceRefetchInterval,
  WORKSPACE_POLL_FAILURE_LIMIT,
  WORKSPACE_REFRESH_INTERVAL_MS,
} from "./cowork-poll"
import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { backendErrorMessage, loadBackendState } from "./cowork-workspace-backend"
import type { OpenArtifactReadsState } from "./use-open-artifact-reads"

// Stable module-level store handles for useSyncExternalStore, React's own
// subscription primitive; onlineManager.subscribe returns its unsubscribe.
const subscribeToOnline = (onOnlineChange: () => void) => onlineManager.subscribe(onOnlineChange)
const readOnline = () => onlineManager.isOnline()
const readServerOnline = () => true

// The workspace's server state: the polled workspace and chat context, whether
// the attempt can still change, the connection state, and the action error strip.
export function useWorkspaceBackend({
  snapshot,
  sessionId,
  api,
  queryClient,
  workspaceQueryKey,
  contextQueryKey,
  timeLimitMinutes,
  refreshOpenArtifactFromState,
  measureLoad,
}: {
  snapshot: CoworkWorkspaceSnapshot
  sessionId?: string
  api: CoworkWorkspaceApi | null
  queryClient: QueryClient
  workspaceQueryKey: QueryKey
  contextQueryKey: QueryKey
  timeLimitMinutes?: number | null
  refreshOpenArtifactFromState: OpenArtifactReadsState["refreshOpenArtifactFromState"]
  // Measure the first load from the navigation that opened the workspace.
  measureLoad: boolean
}) {
  // Not compiled; see CoworkWorkspace.
  "use no memo"
  // This visit's load (lib/aiw/performance). The candidate left the workspace:
  // a load still waiting did not finish for them, even with its paint already
  // scheduled. A preserved route (Activity) keeps this instance, so its next
  // visit starts a new load.
  const loadMeasurementRef = useRef<PerformanceMeasurement | null>(null)
  const mountedRef = useRef(false)
  useMountEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      // React's development double mount remounts before this task's
      // microtasks run; that load goes on.
      queueMicrotask(() => {
        if (mountedRef.current) return
        loadMeasurementRef.current?.end("cancelled")
        loadMeasurementRef.current = null
      })
    }
  })
  const [backendActionError, setBackendActionError] = useState<string | null>(null)
  // WS19 P-3: a synchronous, one-way terminal flag set the instant a mutation
  // reports the attempt deadline. It flips the surface read-only deterministically
  // even if the follow-up re-read fails — the refetch is best-effort enrichment.
  const [attemptExpired, setAttemptExpired] = useState(false)
  const contextApiReady = Boolean(
    api?.listWorkspaceContext && api.addWorkspaceContext && api.removeWorkspaceContext,
  )
  const {
    data: backendState,
    error: backendStateError,
    failureCount: backendStateFailureCount,
    isError: backendStateIsError,
    isFetching: backendStateFetching,
    isLoading: backendStateLoading,
    refetch: refetchBackendState,
  } = useQuery({
    queryKey: workspaceQueryKey,
    queryFn: async ({ signal }) => {
      // A visit with nothing cached starts its load here, and only these reads
      // carry its trace; polls and the refetch behind a cached state carry none.
      const firstLoad =
        measureLoad && !loadMeasurementRef.current && queryClient.getQueryData(workspaceQueryKey) === undefined
      if (firstLoad) loadMeasurementRef.current = startPerformanceMeasurement("workspace.ready", navigationStartTime())
      const state = await loadBackendState(api!, signal, firstLoad ? loadMeasurementRef.current?.traceParent : undefined)
      // A turn that ends by poll (after a reload) has no client promise, so
      // each poll result goes through the same refresh owner as a settled turn.
      void refreshOpenArtifactFromState(state)
      return state
    },
    enabled: Boolean(api),
    refetchInterval: api ? (query) => workspaceRefetchInterval(query.state.data) : false,
    // A poll that fails transiently over an already-loaded workspace is retried
    // at the poll cadence rather than blocking the surface, so the failure that
    // reaches WORKSPACE_POLL_FAILURE_LIMIT is what turns the reconnecting strip
    // into the recoverable banner. `failureCount` counts the failures before
    // this one. A failure with no cached state (the initial load) is never
    // retried — it blocks immediately, as it always has.
    retry: (failureCount, error) =>
      failureCount + 1 < WORKSPACE_POLL_FAILURE_LIMIT &&
      isTransientPollError(error) &&
      queryClient.getQueryData(workspaceQueryKey) !== undefined,
    retryDelay: WORKSPACE_REFRESH_INTERVAL_MS,
  })
  const {
    data: workspaceContext,
    isError: workspaceContextIsError,
    refetch: refetchWorkspaceContext,
  } = useQuery({
    queryKey: contextQueryKey,
    queryFn: ({ signal }) => api!.listWorkspaceContext!(signal),
    enabled: contextApiReady,
    // The workspace's own add, remove, and send keep this cache current, so
    // focus never re-reads it: a failed focus read would replace loaded chips
    // with the unavailable alert.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: false,
  })
  const liveSnapshot = backendState ? mergeCoworkWorkspaceBackendState(snapshot, backendState) : snapshot
  // WS19 P-2/P-3: the progress poll freezes an over-deadline session server-side,
  // and time_remaining_minutes clamps to 0 once the deadline passes. Treat that as
  // no-longer-mutable so the surface transitions to the submitted footer on the
  // poll — the merge never carries session status forward, so this is the signal.
  const attemptTimeExpired = liveSnapshot.task.timeRemainingMinutes === 0
  const workspaceMutable =
    liveSnapshot.task.status === "in_progress" && !attemptTimeExpired && !attemptExpired
  const onTelemetryPaste = useCandidateTelemetry({
    api: api?.ingestEvents ? api as Pick<CandidateApiClient, "ingestEvents"> : null,
    sessionId,
    running: workspaceMutable,
    deadline: liveSnapshot.task.timeboxDeadlineAt,
    timeLimitMinutes,
  })
  // A transient poll failure over a loaded workspace never unmounts it: the
  // cached state stays rendered while the retries run (strip), and the exhausted
  // retryer surfaces the recoverable banner instead of the blocked view. Both
  // clear on the next success, because that resets status and the failure count.
  const transientPollFailure =
    backendStateIsError && backendState !== undefined && isTransientPollError(backendStateError)
  const workspaceConnectionLost = Boolean(api) && transientPollFailure
  // An offline browser pauses queries rather than failing them (networkMode
  // "online"), so a paused poll raises no failure count and would otherwise
  // leave the workspace looking live while nothing is reaching the server.
  const browserOffline = !useSyncExternalStore(subscribeToOnline, readOnline, readServerOnline)
  const workspaceReconnecting =
    Boolean(api) &&
    !transientPollFailure &&
    backendState !== undefined &&
    (browserOffline || (backendStateFailureCount > 0 && backendStateFetching))
  const workspaceLoadError =
    api && backendStateIsError && !transientPollFailure ? backendErrorMessage(backendStateError) : null
  const workspaceLoading = Boolean(api) && backendStateLoading

  // A visit is usable once its live state has loaded and the workspace
  // (brief, conversation, Files, composer) is on screen; the blocked view ends
  // it as an error. A visit that shows the cached state starts its load at
  // that commit. Callback refs: they run at the commit that shows them.
  const endLoadMeasurement = (node: HTMLElement | null, outcome: PerformanceOutcome) => {
    if (!node || !measureLoad || workspaceLoading) return
    if (!loadMeasurementRef.current) {
      loadMeasurementRef.current = startPerformanceMeasurement("workspace.ready", navigationStartTime())
    }
    loadMeasurementRef.current?.endAfterPaint(outcome)
  }
  const endLoadOnWorkspace = (node: HTMLElement | null) => endLoadMeasurement(node, "ok")
  const endLoadOnBlocked = (node: HTMLDivElement | null) => endLoadMeasurement(node, "error")

  // WS19 P-3: a mutation past the attempt deadline is not a workspace error — the
  // session is being frozen server-side. Set the terminal flag synchronously so the
  // surface flips read-only to the submitted footer ("View your feedback") right
  // away, then re-read (best-effort) to enrich the frozen state. The flip never
  // depends on the re-read succeeding. This hook is not compiled, so useCallback
  // keeps one identity for the compiled consumers (useWorkspaceContext memoizes
  // removeWorkspaceContext on it). The setter is stable, and refetch is bound once
  // per QueryObserver, which keeps its instance across a change of query key.
  const routeForwardOnTimeExpiry = useCallback(() => {
    setAttemptExpired(true)
    void refetchBackendState()
  }, [refetchBackendState])

  return {
    backendActionError,
    setBackendActionError,
    attemptExpired,
    routeForwardOnTimeExpiry,
    contextApiReady,
    backendState,
    backendStateFetching,
    backendStateLoading,
    refetchBackendState,
    workspaceContext,
    workspaceContextIsError,
    refetchWorkspaceContext,
    liveSnapshot,
    workspaceMutable,
    onTelemetryPaste,
    workspaceConnectionLost,
    workspaceReconnecting,
    workspaceLoadError,
    workspaceLoading,
    endLoadOnWorkspace,
    endLoadOnBlocked,
  }
}

export type WorkspaceBackend = ReturnType<typeof useWorkspaceBackend>
