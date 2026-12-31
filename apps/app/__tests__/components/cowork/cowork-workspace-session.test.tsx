/**
 * The real candidate Cowork Workspace route (WS2 finding 2): a live PRO Intake
 * CandidateSession renders the workspace surface with its brief seeded from the
 * session — no Aurora fixture, no dev-preview guard — and Submit exercises the
 * REAL submitCoworkSession action (submit → preflight → score → debrief
 * redirect) with fetch mocked at the HTTP boundary.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { finishTour } from "@/__tests__/components/cowork/finish-tour"
const { mockCookies, mockCreateAiwClientFromEnv } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

vi.mock("next/headers", () => ({
  cookies: mockCookies,
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import { CoworkWorkspaceSession } from "@/components/candidate/cowork/cowork-workspace-session"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import type { CandidateSession } from "@/lib/aiw/types"

import {
  BASE,
  installFetchRouter,
  proIntakeSession,
  seededOutput,
  SESSION_ID,
} from "@/__tests__/factories/cowork-session-route"

const cookieNames = assessmentSessionCookieNames(SESSION_ID)

const originalBindingSecret = process.env.AIW_SESSION_BINDING_SECRET
const originalLocation = window.location

beforeEach(() => {
  window.localStorage.clear()
  process.env.AIW_SESSION_BINDING_SECRET = "a".repeat(64)
  mockCookies.mockReset()
  mockCreateAiwClientFromEnv.mockReset()
  mockCookies.mockResolvedValue({
    get: (name: string) => {
      const values: Record<string, string> = {
        [cookieNames.sessionId]: SESSION_ID,
        [cookieNames.signature]: signSessionBinding(SESSION_ID),
        [cookieNames.token]: "jwt-1",
        [cookieNames.candidateId]: "cand-1",
        [cookieNames.organizationId]: "org-1",
      }
      return values[name] === undefined ? undefined : { name, value: values[name] }
    },
    set: vi.fn(),
  })
  mockCreateAiwClientFromEnv.mockReturnValue({
    config: {
      baseUrl: BASE,
      candidateUserId: "cand-1",
      organizationId: "org-1",
    },
    preflightCandidateScoring: vi.fn().mockResolvedValue({
      status: "ready",
      detail: "Live scoring worker is ready for this candidate assessment session.",
      missing_event_groups: [],
      expected_event_groups: [],
    }),
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  Object.defineProperty(window, "location", { value: originalLocation, writable: true })
  if (originalBindingSecret === undefined) {
    delete process.env.AIW_SESSION_BINDING_SECRET
  } else {
    process.env.AIW_SESSION_BINDING_SECRET = originalBindingSecret
  }
})

describe("CoworkWorkspaceSession — real candidate route", () => {
  it("posts composer paste counts without sending clipboard text", async () => {
    const session = proIntakeSession()
    session.policy.time_limit_minutes = 30
    const deadline = new Date(Date.now() + 29 * 60_000).toISOString()
    session.timebox_deadline_at = deadline
    const calls = installFetchRouter({ deadline, resumed: true })
    render(<CoworkWorkspaceSession session={session} />)
    const composer = await screen.findByRole("textbox", { name: "Ask the AI Assistant" })
    fireEvent.paste(composer, { clipboardData: { getData: () => "PRIVATE CLIPBOARD\nsecond line" } })
    await waitFor(() => expect(calls.some(call => call.url.endsWith("/events"))).toBe(true))
    const eventCalls = calls.filter(call => call.url.endsWith("/events"))
    expect(eventCalls).toHaveLength(1)
    expect(eventCalls[0].body).toEqual({ events: [{ event_type: "candidate_paste", payload: {
      target: "composer", chars: 29, lines: 2, at_ms_from_start: expect.any(Number),
    } }] })
    expect(JSON.stringify(eventCalls)).not.toContain("PRIVATE CLIPBOARD")
  })
  it("seeds the brief from the live session and offers the AI Assistant + Submit surface", async () => {
    // Resumed, so the one-time tour (which aria-hides the workspace) stays down.
    installFetchRouter({ resumed: true })
    render(<CoworkWorkspaceSession session={proIntakeSession()} />)

    expect(
      screen.getByRole("heading", { name: /PRO Intake & Kickoff Email/ }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Prepare a first internal kickoff note/)).toBeInTheDocument()
    expect(screen.getAllByText("Bowers Research Office").length).toBeGreaterThan(0)
    expect(screen.getByText("Proposal summary")).toBeInTheDocument()
    expect(screen.getByText("Kickoff email")).toBeInTheDocument()
    expect(screen.queryByText("AI Assistant active")).toBeNull()
    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByText("Progress")).toBeNull()
    expect(screen.queryByText(/Aurora Outfitters/)).toBeNull()
    // Deliverable Submit control is present on the real route, and clickable —
    // the server's 409 decides, not the client.
    expect(screen.getByRole("button", { name: /^submit$/i })).toBeEnabled()
    expect(screen.queryByText("Revise every required deliverable before submitting.")).toBeNull()
  })

  it.each(["internal_test", "participant"] as const)(
    "shows dictation when the server returns the %s mode",
    (mode) => {
      installFetchRouter()
      const enabled = proIntakeSession()
      enabled.policy.dictation_mode = mode
      render(<CoworkWorkspaceSession session={enabled} />)

      expect(screen.getByRole("button", { name: "Start dictation" })).toBeInTheDocument()
    },
  )

  it("hides dictation when the server returns off", () => {
    installFetchRouter()
    const disabled = proIntakeSession()
    disabled.policy.dictation_mode = "off"
    render(<CoworkWorkspaceSession session={disabled} />)

    expect(screen.queryByRole("button", { name: "Start dictation" })).toBeNull()
  })

  it.each(["baseline_evidence"])(
    "shows the one-time attempt-1 onboarding tour for attempt_role=%s once preflight is completed here",
    async (attemptRole) => {
      window.localStorage.clear()
      const calls = installFetchRouter()
      const base = unacknowledgedSession()
      const session = {
        ...base,
        policy: { ...base.policy, attempt_role: attemptRole } as CandidateSession["policy"],
      }
      render(<CoworkWorkspaceSession session={session} />)

      // No tour while the preflight gate is still up.
      expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()

      fireEvent.click(screen.getByRole("checkbox"))
      fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

      expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
      expect(
        screen.getByText("Read the task here."),
      ).toBeInTheDocument()

      await finishTour()
      await waitFor(() => {
        expect(
          calls.some(
            (call) =>
              call.url.endsWith("/events") &&
              call.method === "POST" &&
              JSON.stringify(call.body).includes('"event_type":"cowork_tour_terminated"') &&
              JSON.stringify(call.body).includes('"reason":"completed"'),
          ),
        ).toBe(true)
      })
    },
  )

  it.each(["single"])(
    "never re-raises the tour on a resume for attempt_role=%s, even with storage cleared",
    async (attemptRole) => {
      // A resumed mid-attempt session carries prior candidate activity in its
      // live payload. The tour traps focus and aria-hides the workspace, so it
      // must stay down on every reload — decided from that activity, not from
      // localStorage (which can be cleared or blocked) or the preflight lifecycle.
      window.localStorage.clear()
      installFetchRouter({ resumed: true })
      const base = proIntakeSession()
      const session = {
        ...base,
        policy: { ...base.policy, attempt_role: attemptRole } as CandidateSession["policy"],
      }
      expect(session.policy?.preflight_acknowledged).toBe(true)
      render(<CoworkWorkspaceSession session={session} />)

      // The workspace renders and stays reachable; the tour never mounts.
      expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
      expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
      expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
      expect(window.localStorage.getItem(`aiw:cowork-tour-seen:${SESSION_ID}`)).toBeNull()
    },
  )

  it("never shows the tour on attempt 2 (final_memo)", async () => {
    window.localStorage.clear()
    installFetchRouter()
    const base = unacknowledgedSession()
    const finalMemo = {
      ...base,
      policy: { ...base.policy, attempt_role: "final_memo" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={finalMemo} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    // The workspace still renders; the tour does not, even coming through
    // preflight in this page load.
    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("shows the tour on a fresh session even when an output template is pre-seeded at revision 1", async () => {
    // Pilot-family regression: a candidate_owned output template at revision 1 is
    // the untouched seed, not candidate work, so it must not suppress the tour.
    window.localStorage.clear()
    installFetchRouter({ preSeededOutputs: [seededOutput(1, "system")] })
    const base = unacknowledgedSession()
    const session = {
      ...base,
      policy: { ...base.policy, attempt_role: "single" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={session} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
  })

  it("shows the tour when a system-seeded output has a noncanonical revision number", async () => {
    // Freshness follows who changed the output, not a brittle revision-number
    // convention. A seed/import pipeline may normalize a template into revision
    // 2 without the candidate doing any work.
    window.localStorage.clear()
    installFetchRouter({ preSeededOutputs: [seededOutput(2, "system")] })
    const base = unacknowledgedSession()
    const session = {
      ...base,
      policy: { ...base.policy, attempt_role: "single" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={session} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    expect(await screen.findByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("Read the task here.")).toBeInTheDocument()
  })

  it("keeps the tour down once the candidate has revised the pre-seeded output past revision 1", async () => {
    window.localStorage.clear()
    installFetchRouter({ preSeededOutputs: [seededOutput(2)] })
    const base = unacknowledgedSession()
    const session = {
      ...base,
      policy: { ...base.policy, attempt_role: "single" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={session} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    // The workspace loads (backend read settled), and the tour never mounts.
    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("keeps the tour down once the candidate has applied a Change Set", async () => {
    window.localStorage.clear()
    installFetchRouter({
      preSeededOutputs: [seededOutput(2, "assistant", "changeset-1")],
    })
    const base = unacknowledgedSession()
    const session = {
      ...base,
      policy: { ...base.policy, attempt_role: "single" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={session} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("keeps the tour down when the candidate has already sent a message, even with a revision-1 output", async () => {
    window.localStorage.clear()
    installFetchRouter({ preSeededOutputs: [seededOutput(1)], resumed: true })
    const base = unacknowledgedSession()
    const session = {
      ...base,
      policy: { ...base.policy, attempt_role: "single" } as CandidateSession["policy"],
    }
    render(<CoworkWorkspaceSession session={session} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    expect(await screen.findByText("27 minutes remaining")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("runs the real submit action through one submit-and-score mutation", async () => {
    const calls = installFetchRouter({ deliverablesReady: true })
    const assignSpy = vi.fn()
    Object.defineProperty(window, "location", {
      value: { ...originalLocation, assign: assignSpy },
      writable: true,
    })

    render(<CoworkWorkspaceSession session={proIntakeSession()} />)
    const submit = screen.getByRole("button", { name: /^submit$/i })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    fireEvent.click(screen.getByRole("button", { name: "Submit now" }))

    // Completion state. (The transient "Submitting…" job-running state is pinned
    // by the deferred-promise test in cowork-workspace-live.test.tsx; with the
    // boundary mocked the action resolves within a single render batch here.)
    expect(await screen.findByText("Submitted")).toBeInTheDocument()

    // The backend owns selection resolution and canonical response assembly.
    const submitCall = calls.find((call) => call.url.endsWith("/submit") && call.method === "POST")
    expect(submitCall).toBeDefined()
    expect(submitCall!.body).toEqual({})

    // The submit response owns the live-score job and feedback redirect.
    const client = mockCreateAiwClientFromEnv.mock.results[0]!.value
    expect(client.preflightCandidateScoring).toHaveBeenCalledWith("jwt-1", SESSION_ID)
    expect(assignSpy).toHaveBeenCalledWith(`/session/${SESSION_ID}/feedback?score_job_id=job-1`)
  })

  it.each<[string, Partial<CandidateSession["policy"]>, string, string]>([
    ["a pre-RCT session", {}, "View your feedback", "feedback"],
    ["the treatment arm", { feedback_condition: "ai_feedback" }, "View your feedback", "feedback"],
    ["a Task 2 study exit in the chat arm", { attempt_index: 2, feedback_condition: "ai_feedback_chat", study_exit: true }, "Continue", "feedback"],
    ["a Task 2 study exit in the control arm", { attempt_index: 2, feedback_condition: "self_reflection", study_exit: true }, "Continue", "feedback"],
    ["Task 1 in the chat arm", { attempt_index: 1, feedback_condition: "ai_feedback_chat" }, "View your feedback", "feedback"],
    ["Task 1 in the control arm", { attempt_index: 1, feedback_condition: "self_reflection" }, "Continue", "reflection"],
    ["a non-study Task 2 in the chat arm", { attempt_index: 2, feedback_condition: "ai_feedback_chat" }, "View your feedback", "feedback"],
  ])("routes the submitted footer from the session policy for %s", async (_case, policy, label, page) => {
    installFetchRouter()
    const base = proIntakeSession()
    const session: CandidateSession = { ...base, status: "submitted", policy: { ...base.policy, ...policy } }
    render(<CoworkWorkspaceSession session={session} />)

    expect(await screen.findByRole("link", { name: label })).toHaveAttribute("href", `/session/${SESSION_ID}/${page}`)
    expect(screen.queryByRole("button", { name: /^submit$/i })).toBeNull()
  })
})

function unacknowledgedSession(): CandidateSession {
  const session = proIntakeSession()
  return {
    ...session,
    policy: { ...session.policy, preflight_acknowledged: false } as CandidateSession["policy"],
  }
}

describe("CoworkWorkspaceSession — preflight gate (WS2 finding 2)", () => {
  it("blocks the AI Assistant and Submit behind a preflight step until acknowledged", () => {
    installFetchRouter()
    render(<CoworkWorkspaceSession session={unacknowledgedSession()} />)

    // The preflight overview is shown, not the workspace.
    expect(screen.getByRole("button", { name: /start the task/i })).toBeInTheDocument()
    // The assessment-gated surfaces are unreachable before acknowledgement.
    expect(screen.queryByLabelText("Ask the AI Assistant")).toBeNull()
    expect(screen.queryByRole("button", { name: /^submit$/i })).toBeNull()
  })

  it("posts the preflight acknowledgement, then reveals the AI Assistant + Submit surface", async () => {
    const calls = installFetchRouter()
    render(<CoworkWorkspaceSession session={unacknowledgedSession()} />)

    fireEvent.click(screen.getByRole("checkbox"))
    fireEvent.click(screen.getByRole("button", { name: /start the task/i }))

    // The acknowledgement is posted the same way the assessment surface acks it: an
    // events POST carrying candidate_preflight_acknowledged.
    await screen.findByLabelText("Ask the AI Assistant")
    const ackCall = calls.find(
      (call) => call.url.endsWith("/events") && call.method === "POST",
    )
    expect(ackCall).toBeDefined()
    const eventTypes = (ackCall!.body as { events: Array<{ event_type: string }> }).events.map(
      (event) => event.event_type,
    )
    expect(eventTypes).toContain("candidate_preflight_acknowledged")

    // The AI Assistant composer and the Submit control are now reachable.
    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^submit$/i })).toBeInTheDocument()
  })

  it("skips the preflight for a session already acknowledged", () => {
    installFetchRouter()
    render(<CoworkWorkspaceSession session={proIntakeSession()} />)

    expect(screen.getByLabelText("Ask the AI Assistant")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /start the task/i })).toBeNull()
  })
})
