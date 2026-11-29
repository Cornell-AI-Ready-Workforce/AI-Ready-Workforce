/**
 * The wait card keeps its film across a read that does not know it (L711-L713,
 * review 1 finding 2). A view's `filmName` is a string, null (no film) or
 * undefined (not known in this read: a retry, or a session read that failed).
 * useScoreWait keeps the last known film name, so the film stays mounted: the same
 * drawing node, still paused. The snapshots repeat a small part of
 * session-feedback-view.test.tsx and session-reflection-view.test.tsx on
 * purpose: those files are at their size baseline and their helpers are private.
 */

import type { ReactElement } from "react"
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: vi.fn() }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import type { AssessmentDebriefSnapshot, SelfReflectionSnapshot } from "@/actions/assessment-runs"
import type { SelfReflectionStatus } from "@/lib/aiw/types"

const FILM =
  '<svg xmlns="http://www.w3.org/2000/svg" class="wf" viewBox="0 0 608 342" aria-hidden="true">' +
  "<style>.wf-paused .wf *{animation-play-state:paused}</style>" +
  '<text class="wf-day" x="12" y="24">Day 1</text></svg>'

async function fetchStub(input: RequestInfo | URL): Promise<Response> {
  if (!String(input).startsWith("/wait-films/")) return new Response(null, { status: 200 })
  return new Response(FILM, { status: 200, headers: { "content-type": "image/svg+xml" } })
}

// A new object for each read, as each page refresh gives.
function feedbackPending(): AssessmentDebriefSnapshot {
  return {
    state: "pending",
    selfAssessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    debrief: null,
    participantId: null,
    organizationId: null,
    error: null,
    scoringStage: "evaluating",
  }
}

function feedbackRetry(): AssessmentDebriefSnapshot {
  return {
    state: "error",
    selfAssessment: null,
    debrief: null,
    participantId: null,
    organizationId: null,
    error: "Feedback is temporarily unavailable.",
    retryable: true,
  }
}

function reflectionPending(): SelfReflectionSnapshot {
  const status: SelfReflectionStatus = {
    self_assessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    session_id: "session-1",
    attempt_index: 1,
    feedback_condition: "self_reflection",
    improvement_bonus: true,
    overall_score_out_of_5: null,
    score_state: "pending",
    score_stage: "evaluating",
    score_error_detail: null,
    recorded: false,
    recorded_at: null,
    reflection: null,
    feedback_reaction_recorded: false,
    dimensions: [],
    next_attempt_start_url: null,
    next_attempt_label: null,
  }
  return { state: "ready", status, error: null }
}

function reflectionRetry(): SelfReflectionSnapshot {
  return { state: "error", status: null, error: null, retryable: true, sessionId: "session-1" }
}

// React retries a suspended render only inside an awaited act in tests.
// RTL's act, not React's: it sets IS_REACT_ACT_ENVIRONMENT for the call. Test
// files share a worker (isolate: false) and RTL sets the flag only for the
// first file in a worker that imports it, so React's own act can find it unset
// and log "not configured to support act(...)" to console.error.
async function settle(work: () => void): Promise<void> {
  await act(async () => {
    work()
  })
}

const VIEWS: {
  name: string
  view: (filmName: string | null | undefined, read: "pending" | "retry") => ReactElement
}[] = [
  {
    name: "SessionFeedbackView",
    view: (filmName, read) => (
      <SessionFeedbackView
        sessionId="session-1"
        snapshot={read === "pending" ? feedbackPending() : feedbackRetry()}
        filmName={filmName}
      />
    ),
  },
  {
    name: "SessionReflectionView",
    view: (filmName, read) => (
      <SessionReflectionView snapshot={read === "pending" ? reflectionPending() : reflectionRetry()} filmName={filmName} />
    ),
  },
]

beforeAll(() => {
  vi.stubGlobal("fetch", fetchStub)
})

afterEach(() => {
  cleanup()
})

describe.each(VIEWS)("$name wait film name", ({ view }) => {
  it("keeps the same paused film through reads that do not know the film name, and a later null removes it", async () => {
    let rerender!: (element: ReactElement) => void
    let container!: HTMLElement
    await settle(() => {
      ;({ rerender, container } = render(view("acme-hr", "pending")))
    })
    const drawing = container.querySelector("svg.wf")
    expect(drawing).not.toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Pause animation" }))
    expect(screen.getByTestId("wait-film")).toHaveClass("wf-paused")

    // A good read whose session read failed, then a transient retry.
    for (const read of ["pending", "retry"] as const) {
      await settle(() => rerender(view(undefined, read)))
      expect(container.querySelector("svg.wf")).toBe(drawing)
      expect(screen.getByTestId("wait-film")).toHaveClass("wf-paused")
      expect(screen.getByRole("button", { name: "Play animation" })).toBeInTheDocument()
    }

    await settle(() => rerender(view(null, "pending")))
    expect(screen.queryByTestId("wait-film")).toBeNull()
    expect(container.querySelector("svg.wf")).toBeNull()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
  })

  it("shows no film while the film name is not known, and shows it when a read brings it", async () => {
    let rerender!: (element: ReactElement) => void
    await settle(() => {
      ;({ rerender } = render(view(undefined, "pending")))
    })
    expect(screen.queryByTestId("wait-film")).toBeNull()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()

    await settle(() => rerender(view("acme-hr", "pending")))
    expect(screen.getByTestId("wait-film")).toBeInTheDocument()
  })

  it("replaces the kept film name with a different one", async () => {
    let rerender!: (element: ReactElement) => void
    await settle(() => {
      ;({ rerender } = render(view("recovery-day", "pending")))
    })
    expect(screen.queryByTestId("wait-film")).toBeNull()
    await settle(() => rerender(view("acme-hr", "pending")))
    expect(screen.getByTestId("wait-film")).toBeInTheDocument()
    await settle(() => rerender(view(undefined, "retry")))
    expect(screen.getByTestId("wait-film")).toBeInTheDocument()
    await settle(() => rerender(view("recovery-day", "pending")))
    expect(screen.queryByTestId("wait-film")).toBeNull()
  })
})
