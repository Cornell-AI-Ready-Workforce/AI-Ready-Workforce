/**
 * The Cowork Workspace header timer reads the progress poll's server timebox
 * anchor (split from cowork-workspace-live.test.tsx at its size limit).
 */

import type { ReactElement, ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render as rtlRender, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { backendApi, deferred, liveSession } from "@/__tests__/factories/cowork-workspace-live"
import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import type { CoworkWorkspaceBackendState } from "@/lib/aiw/cowork-workspace"
import { buildCoworkSnapshotFromSession } from "@/lib/aiw/cowork-session"
import type { CandidateSession } from "@/lib/aiw/types"

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe("Cowork Workspace — the header timer follows the poll's server timebox anchor", () => {
  const TOUR_SEEN_KEY = "aiw:cowork-tour-seen:session-live"

  // The progress poll now carries `timebox_deadline_at`: null while the Attempt-1
  // timebox is deferred (server has not anchored), the anchored ISO deadline once
  // it has. The chip reads only that anchor — never a client-local countdown.
  function timedProgress(remaining: { value: number; deadline: string | null; fail?: boolean }) {
    return vi.fn().mockImplementation(async () => {
      if (remaining.fail) {
        throw new Error("progress read failed")
      }
      return {
        steps: [],
        time_remaining_minutes: remaining.value,
        timebox_deadline_at: remaining.deadline,
        deliverables: [
          {
            key: "proposal_summary",
            label: "Proposal summary",
            selected_artifact_id: null,
            selected_artifact_title: null,
            eligible_artifact_ids: ["art-summary"],
            linked_elsewhere: [],
          },
          {
            key: "kickoff_email",
            label: "Kickoff email",
            selected_artifact_id: null,
            selected_artifact_title: null,
            eligible_artifact_ids: ["art-email"],
            linked_elsewhere: [],
          },
        ],
      }
    })
  }

  // Cases that drive a background poll or force a remount need a QueryClient this
  // test controls, so the deferred/anchored state lives in the query cache the
  // way it does in production.
  const workspaceQueryKey = ["candidate", "session-live", "cowork-workspace"] as const
  function renderControlled(ui: ReactElement) {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { gcTime: Infinity, retry: false } },
    })
    function Wrapper({ children }: { children: ReactNode }) {
      return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    }
    const view = rtlRender(ui, { wrapper: Wrapper })
    return { ...view, queryClient }
  }
  async function pollWorkspace(queryClient: QueryClient) {
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: workspaceQueryKey })
    })
  }

  it("holds the full allocation static while the timebox is deferred, through the tour and past its end", async () => {
    window.localStorage.clear()
    const remaining: { value: number; deadline: string | null } = { value: 30, deadline: null }
    const termination = deferred<void>()
    const onTerminate = vi.fn().mockReturnValue(termination.promise)
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi({ getWorkspaceProgress: timedProgress(remaining) })}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={onTerminate}
      />,
    )

    // Tour on screen, poll reports no deadline → the chip is static at the full
    // allocation (30:00), with no ticking interval running behind it.
    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("30:00")).toBeInTheDocument()

    // Skip the tour; the termination ingestion is still in flight and the server
    // has not anchored yet, so the poll still carries no deadline.
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    expect(onTerminate).toHaveBeenCalledWith("skipped")
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()

    // Ingestion settles and the immediate refetch lands, but the deadline is still
    // null (anchor not yet observed): the chip stays static at the full allocation
    // — it never fabricates a client-local countdown once the tour ends.
    await act(async () => {
      termination.resolve()
    })
    expect(screen.getByText("30:00")).toBeInTheDocument()
    expect(screen.queryByText("29:59")).toBeNull()
  })

  it("starts ticking off the server anchor as soon as a poll carries it, even mid-tour", async () => {
    window.localStorage.clear()
    const remaining: { value: number; deadline: string | null } = { value: 30, deadline: null }
    const { queryClient } = renderControlled(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi({ getWorkspaceProgress: timedProgress(remaining) })}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={vi.fn()}
      />,
    )

    // Deferred (no deadline): tour up, the chip is static at the full allocation.
    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("30:00")).toBeInTheDocument()

    // Pin the clock, then anchor the server mid-tour (180s cap): land the deadline
    // 27:30 out in the query cache the way the next successful poll would. Prove
    // the whole seam — cache → merge → keyed remount → interval — starts ticking
    // from the exact server MM:SS.
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date("2026-08-31T12:00:00Z"))
      // Keep the mock consistent with the injected anchor so the background poll
      // that fires while we advance the clock does not clobber the deadline.
      remaining.deadline = "2026-08-31T12:27:30Z"
      await act(async () => {
        queryClient.setQueryData<CoworkWorkspaceBackendState>(workspaceQueryKey, (prev) =>
          prev
            ? { ...prev, progress: { ...prev.progress, timebox_deadline_at: "2026-08-31T12:27:30Z" } }
            : prev,
        )
        // Flush React Query's (timer-scheduled) observer notification so the
        // keyed remount happens before we assert.
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText("27:30")).toBeInTheDocument()
      expect(screen.queryByText("30:00")).toBeNull()
      // Anchored now, so the tour-raise gate (!deadline) drops the tour.
      expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()

      // Advance several seconds → the freshly mounted interval decrements.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000)
      })
      expect(screen.getByText("27:25")).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it("never raises the tour and renders the live deadline when the session is already anchored", async () => {
    window.localStorage.clear()
    const deadline = new Date(Date.now() + 20 * 60_000 + 30_000).toISOString()
    const anchoredSession: CandidateSession = {
      ...liveSession(),
      timebox_deadline_at: deadline,
    }
    const remaining: { value: number; deadline: string | null } = { value: 28, deadline }
    render(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(anchoredSession)}
        sessionId="session-live"
        api={backendApi({ getWorkspaceProgress: timedProgress(remaining) })}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={vi.fn()}
      />,
    )

    // The chip counts from the anchored server deadline (~20 min), not the poll's
    // time_remaining (28) and not the full allocation.
    expect(await screen.findByText("20 minutes remaining")).toBeInTheDocument()
    // An already-anchored payload is stale-suppression territory: no tour.
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(TOUR_SEEN_KEY)).toBeNull()
  })

  it("keeps the chip static across a remount taken before the anchor lands", async () => {
    // The seen-flag is set so the tour stays down and this isolates the timer.
    window.localStorage.setItem(TOUR_SEEN_KEY, "1")
    const remaining: { value: number; deadline: string | null } = { value: 30, deadline: null }
    const api = backendApi({ getWorkspaceProgress: timedProgress(remaining) })
    const { rerender } = renderControlled(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        key="mount-a"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
      />,
    )

    expect(await screen.findByText("30:00")).toBeInTheDocument()

    // Force a full remount of the workspace (key change). The deferred (null)
    // deadline lives in the query cache, so there is no client freeze state to
    // lose — the chip is still static at the full allocation, not a countdown.
    rerender(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        key="mount-b"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={api}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
      />,
    )

    expect(await screen.findByText("30:00")).toBeInTheDocument()
    expect(screen.queryByText("29:59")).toBeNull()
  })

  it("stays static when the termination ingestion is rejected, until a poll carries the anchor", async () => {
    window.localStorage.clear()
    const remaining: { value: number; deadline: string | null } = { value: 30, deadline: null }
    // The termination ingestion fails: no client-local clock may take over — the
    // chip stays static at the full allocation until a poll carries the anchor.
    const onTerminate = vi.fn().mockRejectedValue(new Error("ingest failed"))
    const { queryClient } = renderControlled(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi({ getWorkspaceProgress: timedProgress(remaining) })}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={onTerminate}
      />,
    )

    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("30:00")).toBeInTheDocument()

    // Skip the tour; the ingestion rejects. Let the rejected promise settle.
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    })
    expect(onTerminate).toHaveBeenCalledWith("skipped")
    // Still static at the full allocation — the rejected ingestion did NOT hand
    // over to a client-local countdown.
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(screen.getByText("30:00")).toBeInTheDocument()

    // A later poll finally carries the anchor (the server anchored despite the
    // failed client ingest): the chip flips to ticking from the server deadline.
    remaining.deadline = new Date(Date.now() + 27 * 60_000 + 30_000).toISOString()
    await pollWorkspace(queryClient)
    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
  })

  it("shows the blocked surface when the post-termination read rejects, then recovers on a later poll", async () => {
    window.localStorage.clear()
    const remaining: { value: number; deadline: string | null; fail?: boolean } = { value: 30, deadline: null }
    const onTerminate = vi.fn().mockResolvedValue(undefined)
    const { queryClient } = renderControlled(
      <CoworkWorkspace
        feedbackCondition="ai_feedback"
        snapshot={buildCoworkSnapshotFromSession(liveSession())}
        sessionId="session-live"
        api={backendApi({ getWorkspaceProgress: timedProgress(remaining) })}
        onSubmit={vi.fn().mockResolvedValue({ ok: true })}
        attemptOneTourSeenKey={TOUR_SEEN_KEY}
        onAttemptOneTourTerminate={onTerminate}
      />,
    )

    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("30:00")).toBeInTheDocument()

    // The ingestion succeeds, but the immediate post-termination refetch rejects.
    // A failed background read drives the whole surface to the blocked state — never
    // a fabricated local countdown behind it.
    remaining.fail = true
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    })
    expect(onTerminate).toHaveBeenCalledWith("skipped")
    expect(await screen.findByTestId("cowork-workspace-blocked")).toBeInTheDocument()
    expect(screen.queryByText("30:00")).toBeNull()

    // A later poll recovers and carries the anchor: the surface unblocks and the
    // chip ticks from the server deadline.
    remaining.fail = false
    remaining.deadline = new Date(Date.now() + 27 * 60_000 + 30_000).toISOString()
    await pollWorkspace(queryClient)
    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByTestId("cowork-workspace-blocked")).toBeNull()
  })
})
