import { act, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { vi } from "vitest"

import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { served } from "@/__tests__/factories/server-format"
import { CoworkWorkspace, type CoworkWorkspaceApi } from "@/components/candidate/cowork/cowork-workspace"
import type { CoworkSubmitResult } from "@/components/candidate/cowork/submit-deliverables"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { WorkspaceDictationMode } from "@/lib/aiw/types"

// L743: a Cowork Workspace on a stub server whose clock the test moves, for the
// timer pause tests. A test file that uses it mocks "@/components/ui/resizable".

export type Clock = {
  timebox_state: "running" | "paused" | "expired"
  timebox_deadline_at: string | null
  timebox_remaining_seconds: number | null
  time_remaining_minutes: number | null
}

export function running(seconds = 2472): Clock {
  return {
    timebox_state: "running",
    timebox_deadline_at: new Date(Date.now() + seconds * 1000).toISOString(),
    timebox_remaining_seconds: seconds,
    time_remaining_minutes: Math.ceil(seconds / 60),
  }
}

export function paused(seconds = 2472): Clock {
  return { ...running(seconds), timebox_state: "paused", timebox_deadline_at: null }
}

export function refusal(errorCode: string) {
  return new CandidateApiError("The workspace request could not be completed.", 409, errorCode)
}

// first.txt, an output the candidate can edit as text.
export const FIRST = served({
  artifact_id: "artifact-first",
  tenant_id: "tenant-a",
  session_id: "session-1",
  artifact_type: "txt",
  title: "first.txt",
  status: "active",
  latest_revision_id: "artifact-first-revision",
  latest_revision: {
    revision_id: "artifact-first-revision",
    tenant_id: "tenant-a",
    session_id: "session-1",
    artifact_id: "artifact-first",
    parent_revision_id: null,
    revision_number: 3,
    content: "Contents of first.txt",
    content_hash: "hash",
    metadata: { path: "outputs/first.txt", content_mode: "full" },
    created_by_actor: "candidate",
    created_from_changeset_id: null,
    created_at: "2026-12-13T15:00:00Z",
  },
  created_by_actor: "candidate",
  created_at: "2026-12-13T15:00:00Z",
  updated_at: "2026-12-13T15:00:00Z",
})

export function fileApi(overrides: Partial<CoworkWorkspaceApi>): Partial<CoworkWorkspaceApi> {
  return {
    listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [FIRST] }),
    getWorkspaceArtifact: vi.fn().mockResolvedValue(FIRST),
    listWorkspaceArtifactRevisions: vi.fn().mockResolvedValue({ items: [FIRST.latest_revision!] }),
    pauseTimebox: vi.fn().mockResolvedValue(paused()),
    resumeTimebox: vi.fn(),
    ...overrides,
  }
}

export async function typeInFirst(value: string) {
  fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
  fireEvent.change(await screen.findByRole("textbox", { name: "Work for first.txt" }), { target: { value } })
}

// The clock answers clocks[0] until the test moves it to the next one. With
// linked, every deliverable slot holds first.txt, so Submit opens the confirm.
export function setup({ clocks, api = {}, initialTimebox, linked = false, onSubmit, dictationMode }: {
  clocks: Clock[]
  api?: Partial<CoworkWorkspaceApi>
  initialTimebox?: Clock
  linked?: boolean
  onSubmit?: () => Promise<CoworkSubmitResult>
  dictationMode?: WorkspaceDictationMode
}) {
  const snapshot = buildCoworkSnapshot("active")
  let index = 0
  const getWorkspaceProgress = vi.fn().mockImplementation(async () => ({
    steps: [],
    ...clocks[Math.min(index, clocks.length - 1)],
    deliverables: snapshot.task.deliverables.map((deliverable) => ({
      key: deliverable.key,
      label: deliverable.label,
      selected_artifact_id: linked ? FIRST.artifact_id : null,
      selected_artifact_title: linked ? FIRST.title : null,
      eligible_artifact_ids: linked ? [FIRST.artifact_id] : [],
      linked_elsewhere: [],
    })),
  }))
  const queryClient = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={snapshot}
        sessionId="session-1"
        api={buildCoworkApi({ getWorkspaceProgress, ...api })}
        initialTimebox={initialTimebox}
        onSubmit={onSubmit}
        dictationMode={dictationMode}
        directEditEnabled
      />
    </QueryClientProvider>,
  )
  const nextClock = async () => {
    index += 1
    await act(() => queryClient.refetchQueries())
  }
  return { getWorkspaceProgress, nextClock, moveClock: () => { index += 1 } }
}

export function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}
