"use client"

import { useRef, useState } from "react"
import type { QueryClient, QueryKey } from "@tanstack/react-query"

import { useMountEffect } from "@/hooks/use-mount-effect"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import type { CandidateWorkspaceArtifactOpenTrigger } from "@/lib/aiw/candidate-client"
import type { PerformanceMeasurement } from "@/lib/aiw/performance"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import type { CoworkWorkspaceApi } from "./cowork-workspace"
import { backendErrorMessage } from "./cowork-workspace-backend"
import type { FileViewerPaneHandle } from "./file-viewer-pane"

export type ArtifactViewState = {
  active: boolean
  artifact: CandidateWorkspaceArtifact | null
  revisions: NonNullable<CandidateWorkspaceArtifact["latest_revision"]>[]
  requestedTitle: string
  loading: boolean
  error: string | null
  mode: "preview" | "source" | "history"
  openId: number
  // The re-read after an AI change failed, or its retry is running. The pane and
  // any draft stay; the pane shows the failure with a Retry.
  refreshState: "failed" | "retrying" | null
  // The open file is a deck, known from the file list before its detail loads.
  deck: boolean
}

// Which reads a refresh of the open file makes.
type OpenArtifactReads = { detail: boolean; history: boolean }

// One attempt to read the open file: how many of its reads are still running,
// and whether one failed.
type OpenAttempt = { openId: number; pending: number; failed: boolean }

// The open file's content only moves forward: whichever read lands last, an
// older revision never replaces a newer one on screen.
export function newerArtifact(
  current: CandidateWorkspaceArtifact | null,
  incoming: CandidateWorkspaceArtifact | null,
): CandidateWorkspaceArtifact | null {
  if (!incoming) return current
  if (!current || current.artifact_id !== incoming.artifact_id) return incoming
  return (incoming.latest_revision?.revision_number ?? -1) > (current.latest_revision?.revision_number ?? -1)
    ? incoming
    : current
}

function newestRevisionNumber(revisions: Array<{ revision_number: number }>): number {
  return Math.max(0, ...revisions.map((revision) => revision.revision_number))
}

const CLOSED_ARTIFACT_VIEW: ArtifactViewState = {
  active: false,
  artifact: null,
  revisions: [],
  requestedTitle: "",
  loading: false,
  error: null,
  mode: "preview",
  openId: 0,
  refreshState: null,
  deck: false,
}

// The open file's view and the reads behind it: the open, a retry of a failed
// read, and the refresh to each newer revision a turn or a poll reports.
export function useOpenArtifactReads({
  api,
  queryClient,
  workspaceQueryKey,
}: {
  api: CoworkWorkspaceApi | null
  queryClient: QueryClient
  workspaceQueryKey: QueryKey
}) {
  const [artifactView, setArtifactView] = useState<ArtifactViewState>(CLOSED_ARTIFACT_VIEW)
  // The open file's draft has changes. Render reads this copy; refreshes read
  // artifactDraftDirtyRef, because a turn or poll closure outlives its render.
  const [artifactDraftDirty, setArtifactDraftDirty] = useState(false)
  const artifactDraftDirtyRef = useRef(false)
  const fileViewerRef = useRef<FileViewerPaneHandle | null>(null)
  // Open id of the pane currently on screen, readable synchronously. A pane the
  // key has already unmounted can still resolve an in-flight read and run its
  // parent callbacks; without this they would write the closed or newly opened
  // file's state from the stale instance.
  const liveArtifactOpenIdRef = useRef<number | null>(null)
  // Artifact id of that pane, for the turn-end refresh: a turn can outlive the
  // render that started it, so its closure cannot read the open file from state.
  const liveOpenArtifactIdRef = useRef<string | null>(null)
  // Each marker is written only from the response of its own read. Shown: the
  // revision the open put on screen from the polled list, or the newest one a
  // detail read (or the pane's own save, restore or "Load latest") returned.
  // History: the newest revision a History read returned; null when there is no
  // History API or the file is a Source, so History never drives a read.
  const shownOpenRevisionRef = useRef<number | null>(null)
  const historyOpenRevisionRef = useRef<number | null>(null)
  // The latest attempt to read the open file: its open, or a click on it that
  // retries a failed attempt. Only that attempt's reads reach the pane; a read
  // from an older attempt is ignored, as one from another open is.
  const openAttemptRef = useRef<OpenAttempt | null>(null)
  // Each refresh takes a sequence number; only the newest may write its result,
  // so a slow older read cannot replace a newer History or a success. The
  // pending guard stops a second read for a revision a running one covers; the
  // failed record stops polls from retrying until Retry or a newer revision.
  const refreshSeqRef = useRef(0)
  const pendingRefreshRef = useRef<{ seq: number; revision: number } | null>(null)
  const failedRefreshRef = useRef<{
    revision: number
    reads: OpenArtifactReads
    trigger: CandidateWorkspaceArtifactOpenTrigger
  } | null>(null)
  // The candidate's latest file open and the open id it belongs to
  // (lib/aiw/performance). Leaving the workspace cancels an open not yet on
  // screen, even with its paint already scheduled.
  const fileMeasurementRef = useRef<{ openId: number; measurement: PerformanceMeasurement } | null>(null)
  useMountEffect(() => () => fileMeasurementRef.current?.measurement.end("cancelled"))

  const resetOpenArtifactRefresh = () => {
    shownOpenRevisionRef.current = null
    historyOpenRevisionRef.current = null
    refreshSeqRef.current += 1
    pendingRefreshRef.current = null
    failedRefreshRef.current = null
  }

  // Reload the open file's full History and, for a revision not yet shown,
  // re-read the file with the given trigger, so the server records that open:
  // assistant_update for an automatic refresh, candidate for a click on the
  // open file. A failure keeps the pane and the draft and shows a Retry in the
  // pane.
  const refreshOpenArtifact = async (
    openId: number,
    artifactId: string,
    revisionNumber: number,
    reads: OpenArtifactReads,
    trigger: CandidateWorkspaceArtifactOpenTrigger,
  ) => {
    const readDetail = reads.detail ? api?.getWorkspaceArtifact?.bind(api) : undefined
    const readHistory = reads.history ? api?.listWorkspaceArtifactRevisions?.bind(api) : undefined
    if (!readDetail && !readHistory) return
    refreshSeqRef.current += 1
    const seq = refreshSeqRef.current
    pendingRefreshRef.current = { seq, revision: revisionNumber }
    failedRefreshRef.current = null
    // Any refresh, from Retry or from a newer revision, takes over a failed banner.
    setArtifactView((current) =>
      current.active && current.openId === openId && current.refreshState === "failed"
        ? { ...current, refreshState: "retrying" }
        : current,
    )
    const read = await Promise.all([
      readDetail ? readDetail(artifactId, { openTrigger: trigger }) : Promise.resolve(null),
      readHistory ? readHistory(artifactId) : Promise.resolve(null),
    ]).then((value) => value, () => null)
    // A newer refresh, or another open, owns the result now.
    if (refreshSeqRef.current !== seq || liveArtifactOpenIdRef.current !== openId) return
    pendingRefreshRef.current = null
    if (!read) {
      failedRefreshRef.current = { revision: revisionNumber, reads, trigger }
      setArtifactView((current) =>
        current.active && current.openId === openId ? { ...current, refreshState: "failed" } : current,
      )
      return
    }
    const [artifact, history] = read
    if (artifact) {
      shownOpenRevisionRef.current = Math.max(
        shownOpenRevisionRef.current ?? 0,
        artifact.latest_revision?.revision_number ?? 0,
      )
    }
    if (history) historyOpenRevisionRef.current = newestRevisionNumber(history.items)
    setArtifactView((current) => {
      if (!current.active || current.openId !== openId) return current
      return {
        ...current,
        artifact: newerArtifact(current.artifact, artifact),
        refreshState: null,
        revisions: history?.items ?? (artifact?.latest_revision
          ? [
              ...current.revisions.filter(
                (revision) => revision.revision_id !== artifact.latest_revision?.revision_id,
              ),
              artifact.latest_revision,
            ]
          : current.revisions),
      }
    })
  }

  // The one owner for a newer revision of the open file, whether a settled turn
  // or a poll saw it. The refs, not render state, name the open file: a turn's
  // closure is older than the file the candidate may have opened since. A clean
  // pane shows the newer revision only once this read returns it (see
  // paneArtifact). `retryFailed` is for the candidate's own request (Cancel):
  // it reads again a revision whose earlier read failed, which polls do not.
  const refreshOpenArtifactFromState = async (
    state: CoworkWorkspaceBackendState,
    { retryFailed = false }: { retryFailed?: boolean } = {},
  ) => {
    const openId = liveArtifactOpenIdRef.current
    const artifactId = liveOpenArtifactIdRef.current
    const shown = shownOpenRevisionRef.current
    if (openId === null || artifactId === null || shown === null) return
    const revision = state.artifacts.items.find((artifact) => artifact.artifact_id === artifactId)?.latest_revision
    if (!revision) return
    // A dirty manual draft stays on its own base: the pane floats "Load latest"
    // and the next save 409s. Cancel, or the first poll after the draft is
    // clean, refreshes.
    if (artifactDraftDirtyRef.current) return
    const pending = pendingRefreshRef.current
    if (pending && revision.revision_number <= pending.revision) return
    const failed = failedRefreshRef.current
    if (failed && !retryFailed && revision.revision_number <= failed.revision) return
    const historyRevision = historyOpenRevisionRef.current
    const reads = {
      // Every revision not yet shown is re-read as an assistant update, so the
      // server records an open for each revision the pane shows.
      detail: revision.revision_number > shown,
      history: historyRevision !== null && revision.revision_number > historyRevision,
    }
    await refreshOpenArtifact(openId, artifactId, revision.revision_number, reads, "assistant_update")
  }

  const retryOpenArtifactRefresh = () => {
    const openId = liveArtifactOpenIdRef.current
    const artifactId = liveOpenArtifactIdRef.current
    const failed = failedRefreshRef.current
    if (openId === null || artifactId === null || !failed) return
    void refreshOpenArtifact(openId, artifactId, failed.revision, failed.reads, failed.trigger)
  }

  // Cancel discarded the draft: a newer revision that waited behind it is read
  // now, from the latest polled list, not at the next poll, even if an earlier
  // read of it failed. A read already running for it is not repeated.
  const refreshOpenArtifactAfterCancel = () => {
    const state = queryClient.getQueryData<CoworkWorkspaceBackendState>(workspaceQueryKey)
    if (state) void refreshOpenArtifactFromState(state, { retryFailed: true })
  }

  const startOpenAttempt = (openId: number) => {
    const attempt: OpenAttempt = { openId, pending: 0, failed: false }
    openAttemptRef.current = attempt
    return attempt
  }

  // One read of the open file under an attempt. A failure of the latest
  // attempt's read shows its error (in the pane unless onFail is given); the
  // error clears once every read of the latest attempt has succeeded. onFail
  // has no default value: React Compiler cannot lower an arrow function as a
  // parameter default.
  const attemptRead = <T,>(
    attempt: OpenAttempt,
    read: Promise<T>,
    onRead: (value: T) => void,
    onFail?: (message: string) => void,
  ): Promise<T | null> => {
    attempt.pending += 1
    return read.then(
      (value) => {
        if (openAttemptRef.current !== attempt) return null
        attempt.pending -= 1
        onRead(value)
        if (attempt.pending === 0 && !attempt.failed) {
          setArtifactView((current) => (current.openId === attempt.openId ? { ...current, error: null } : current))
        }
        return value
      },
      (error) => {
        if (openAttemptRef.current !== attempt) return null
        attempt.pending -= 1
        attempt.failed = true
        const message = backendErrorMessage(error)
        if (onFail) onFail(message)
        else setArtifactView((current) => (current.openId === attempt.openId ? { ...current, error: message } : current))
        return null
      },
    )
  }

  // The detail read of a candidate open. Only the open's reads carry its trace;
  // an untraced read keeps its usual arguments.
  const readArtifact = (artifactId: string, traceParent?: string) =>
    traceParent ? api!.getWorkspaceArtifact!(artifactId, { traceParent }) : api!.getWorkspaceArtifact!(artifactId)

  // Every candidate click on a file already on screen still reads the detail,
  // which the server records as the open; nothing on screen waits on it. A
  // newer revision it returns replaces the shown one.
  const readOpenedArtifact = (attempt: OpenAttempt, artifactId: string, traceParent?: string) =>
    attemptRead(attempt, readArtifact(artifactId, traceParent), (artifact) => {
      if (liveArtifactOpenIdRef.current === attempt.openId) {
        shownOpenRevisionRef.current = Math.max(
          shownOpenRevisionRef.current ?? 0,
          artifact.latest_revision?.revision_number ?? 0,
        )
      }
      setArtifactView((current) =>
        current.openId === attempt.openId ? { ...current, artifact: newerArtifact(current.artifact, artifact) } : current,
      )
    })

  // Only an Output has History to read; a Source never changes.
  const readOpenHistory = (attempt: OpenAttempt, artifact: CandidateWorkspaceArtifact, traceParent?: string) => {
    const readHistory = api?.listWorkspaceArtifactRevisions?.bind(api)
    if (!readHistory || artifact.status === "source" || artifact.status === "read_only") return
    const read = traceParent ? readHistory(artifact.artifact_id, undefined, traceParent) : readHistory(artifact.artifact_id)
    void attemptRead(attempt, read, (history) => {
      if (liveArtifactOpenIdRef.current !== attempt.openId) return
      historyOpenRevisionRef.current = newestRevisionNumber(history.items)
      setArtifactView((current) => (current.openId === attempt.openId ? { ...current, revisions: history.items } : current))
    })
  }

  // The reads of a file already on screen, in a new attempt: the candidate's
  // open of it, or a click that retries a failed attempt.
  const readOpenFile = (openId: number, artifact: CandidateWorkspaceArtifact, traceParent?: string) => {
    const attempt = startOpenAttempt(openId)
    readOpenHistory(attempt, artifact, traceParent)
    return readOpenedArtifact(attempt, artifact.artifact_id, traceParent)
  }

  // A file open is usable once its content is on screen, or ends as an error
  // when the read that should show it fails. A callback ref on the pane.
  const endFileMeasurement = (node: HTMLDivElement | null) => {
    const open = fileMeasurementRef.current
    if (!node || open?.openId !== artifactView.openId || artifactView.loading) return
    if (artifactView.artifact) open.measurement.endAfterPaint("ok")
    else if (artifactView.error) open.measurement.endAfterPaint("error")
  }

  return {
    artifactView,
    setArtifactView,
    artifactDraftDirty,
    setArtifactDraftDirty,
    artifactDraftDirtyRef,
    fileViewerRef,
    liveArtifactOpenIdRef,
    liveOpenArtifactIdRef,
    shownOpenRevisionRef,
    openAttemptRef,
    resetOpenArtifactRefresh,
    refreshOpenArtifact,
    refreshOpenArtifactFromState,
    retryOpenArtifactRefresh,
    refreshOpenArtifactAfterCancel,
    startOpenAttempt,
    attemptRead,
    readArtifact,
    readOpenHistory,
    readOpenFile,
    fileMeasurementRef,
    endFileMeasurement,
  }
}

export type OpenArtifactReadsState = ReturnType<typeof useOpenArtifactReads>
