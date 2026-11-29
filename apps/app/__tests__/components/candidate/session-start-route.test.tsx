import { readFileSync } from "node:fs"
import { join } from "node:path"

import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const {
  mockCookies,
  mockCreateAiwClientFromEnv,
  mockGetSession,
  mockIo,
  mockListSessionEvents,
  mockRedirect,
} = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockCreateAiwClientFromEnv: vi.fn(),
  mockGetSession: vi.fn(),
  mockIo: vi.fn(),
  mockListSessionEvents: vi.fn(),
  mockRedirect: vi.fn(),
}))

vi.mock("next/cache", () => ({ io: mockIo }))
vi.mock("next/headers", () => ({ cookies: mockCookies }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: mockCreateAiwClientFromEnv }))

import CandidateSessionLaunchPage from "@/app/(candidate)/session/[id]/launch/page"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { candidateSessionCookies, legacyCandidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { AiwApiError } from "@/lib/aiw/types"

const cookieNames = assessmentSessionCookieNames("session-1")

function installAssessmentCookies(overrides: Record<string, string | undefined> = {}) {
  const values: Record<string, string | undefined> = {
    [cookieNames.token]: "candidate-token",
    [cookieNames.sessionId]: "session-1",
    [cookieNames.signature]: signSessionBinding(overrides[cookieNames.sessionId] ?? "session-1"),
    [cookieNames.candidateId]: "candidate-1",
    [cookieNames.organizationId]: "tenant_a",
    [cookieNames.expiresAt]: "2099-07-30T18:00:00.000Z",
    ...overrides,
  }
  mockCookies.mockResolvedValue({
    get: (name: string) => values[name] === undefined ? undefined : { name, value: values[name] },
  })
}

describe("candidate session start route", () => {
  beforeEach(() => {
    mockCookies.mockReset()
    mockCreateAiwClientFromEnv.mockReset()
    mockGetSession.mockReset()
    mockIo.mockReset()
    mockListSessionEvents.mockReset()
    mockRedirect.mockReset()
    // redirect() throws NEXT_REDIRECT in real Next; mirror that so the component
    // stops at the redirect and tests can assert the destination.
    mockRedirect.mockImplementation((url: string) => {
      throw new Error(`NEXT_REDIRECT:${url}`)
    })
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    mockCookies.mockResolvedValue({ get: () => undefined })
    mockIo.mockResolvedValue(undefined)
    // Default: no candidate activity in the current attempt (fresh session).
    mockListSessionEvents.mockResolvedValue({
      items: [
        { event_type: "candidate_preflight_acknowledged", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "preflight_completed", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
      ],
      next_cursor: null,
      limit: 500,
      total: 3,
    })
    mockCreateAiwClientFromEnv.mockReturnValue({
      getSession: mockGetSession,
      listSessionEvents: mockListSessionEvents,
    })
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it("renders the simulation title, verbatim copy and a bare start action with two sessions' cookies", async () => {
    installAssessmentCookies(candidateSessionCookies("other"))
    mockGetSession.mockResolvedValue({ id: "session-1", policy: { time_limit_minutes: 30 } })
    const { container } = render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )
    expect(mockGetSession).toHaveBeenCalledWith("candidate-token", "session-1")
    expect(screen.getByRole("heading", {
      level: 1, name: "Cornell AI-Ready Workforce Initiative Simulation Center",
    })).toBeInTheDocument()
    expect(screen.getAllByRole("heading")).toHaveLength(1)
    expect(container.querySelectorAll("input, select, textarea")).toHaveLength(0)
    const submit = screen.getByRole("button", { name: "Begin the task" })
    expect(submit).toBeEnabled()
    expect(submit.closest("form")).toHaveAttribute("method", "post")
    expect(submit.closest("form")).toHaveAttribute(
      "action",
      "/session/session-1/start",
    )
    expect(container.querySelector("img")).toHaveAttribute("src", "/brand/logo.png")
    expect(container.querySelector("img")).toHaveAttribute("aria-hidden", "true")
    expect(container.querySelector("img")).toHaveAttribute("width", "86")
    expect(container.querySelector("img")).toHaveAttribute("height", "86")
    expect(Array.from(container.querySelectorAll("p"), (p) => p.textContent?.trim())).toEqual([
      "In the following simulation, you will step into a role and work through a realistic task inside a workspace that looks like a common AI tool (e.g., Claude, ChatGPT). You will receive a scenario, a set of source materials, and a deliverable or final work product to complete. Everything you need is provided here in the simulation center, so you should not consult outside sources and you do not need prior background.",
      "Carefully read the task description on the next page and use your best judgement on how to work through the task. You can read the source materials and produce the requested output directly in your workspace. You will have access to an AI assistant within the workspace which you should use to help you with the task.",
      "The AI Assistant reads only the sources you attach. Use + or drag a file from Files.",
      "You have up to 30 minutes to work on the task. The clock starts once you begin. Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity. Then, you receive another similar task to complete to give you an opportunity to improve.",
      "Feedback covers the quality of your deliverable and how you work with the AI assistant. We evaluate this using the 4D AI-fluency framework, which covers the following skills related to working with AI:",
      "Delegation: Decide wisely what to ask AI to do, what to do yourself, and when to take back control.",
      "Description: Give the AI clear context, goals, constraints, and feedback so it can help effectively.",
      "Discernment: Critically judge whether the AI’s responses are accurate, useful, and appropriate for the task.",
      "Diligence: Verify, refine, and improve the AI’s work rather than accepting it at face value.",
    ])
    expect(Array.from(container.querySelectorAll("strong"), (el) => el.textContent)).toEqual([
      "Delegation:", "Description:", "Discernment:", "Diligence:",
    ])
  })

  it("renders the continue page for a genuine resume (current attempt has candidate activity)", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true },
    })
    // Candidate has worked in this attempt → a real resume, so "Welcome back" stays.
    mockListSessionEvents.mockResolvedValue({
      items: [
        { event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "assistant_turn_started", payload: {}, timestamp: "2026-08-25T00:01:00Z" },
      ],
      next_cursor: null,
      limit: 500,
      total: 2,
    })

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByRole("heading", { level: 1, name: "Welcome back" })).toBeInTheDocument()
    const submit = screen.getByRole("button", { name: "Continue your assessment" })
    expect(submit.closest("form")).toHaveAttribute("method", "post")
    expect(submit.closest("form")).toHaveAttribute(
      "action",
      "/session/session-1/start",
    )
    expect(new FormData(submit.closest("form")!).entries().next().done).toBe(true)
    expect(mockRedirect).not.toHaveBeenCalled()
    expect(mockGetSession).toHaveBeenCalledWith("candidate-token", "session-1")
  })

  it("defers the bound-session expiry check to request time", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true },
    })
    mockListSessionEvents.mockResolvedValue({
      items: [{ event_type: "assistant_turn_started", payload: {}, timestamp: "2026-08-25T00:01:00Z" }],
      next_cursor: null,
      limit: 500,
      total: 1,
    })

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(mockIo).toHaveBeenCalledOnce()
    expect(screen.getByRole("heading", { level: 1, name: "Welcome back" })).toBeInTheDocument()
  })

  it("drops a fresh Attempt 2 (acknowledged, no A2 activity) straight into the workspace, not Welcome back", async () => {
    installAssessmentCookies()
    // Fresh A2: preflight inherited from A1 (acknowledged) but no candidate work yet.
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true, attempt_index: 2 },
    })
    mockListSessionEvents.mockResolvedValue({
      items: [
        { event_type: "candidate_preflight_acknowledged", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "preflight_completed", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "workspace_deliverable_selection_changed", payload: { actor_type: "system" }, timestamp: "2026-08-25T00:00:00Z" },
      ],
      next_cursor: null,
      limit: 500,
      total: 4,
    })

    await expect(
      CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/session-1?attempt=2")

    expect(mockRedirect).toHaveBeenCalledWith("/session/session-1?attempt=2")
  })

  it("drops an acknowledged Attempt 1 with only lifecycle and tour events straight into the workspace", async () => {
    installAssessmentCookies()
    // The server records the timebox deferral/start itself, and finishing the
    // onboarding tour is not work either.
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true, attempt_index: 1 },
    })
    mockListSessionEvents.mockResolvedValue({
      items: [
        { event_type: "candidate_preflight_acknowledged", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "preflight_completed", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "session_timebox_tour_deferred", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "cowork_tour_terminated", payload: { reason: "completed" }, timestamp: "2026-08-25T00:01:00Z" },
        { event_type: "session_timebox_started", payload: {}, timestamp: "2026-08-25T00:01:00Z" },
      ],
      next_cursor: null,
      limit: 500,
      total: 6,
    })

    await expect(
      CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/session-1?attempt=1")

    expect(mockRedirect).toHaveBeenCalledWith("/session/session-1?attempt=1")
  })

  it("keeps the resume gate when the candidate changed a deliverable link (same event type, candidate actor)", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true, attempt_index: 2 },
    })
    mockListSessionEvents.mockResolvedValue({
      items: [
        { event_type: "candidate_preflight_acknowledged", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" },
        { event_type: "workspace_deliverable_selection_changed", payload: { actor_type: "candidate" }, timestamp: "2026-08-25T00:01:00Z" },
      ],
      next_cursor: null,
      limit: 500,
      total: 3,
    })

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByRole("heading", { level: 1, name: "Welcome back" })).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("drops an acknowledged-but-unworked Attempt 1 straight into the workspace with attempt=1", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true, attempt_index: 1 },
    })

    await expect(
      CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("NEXT_REDIRECT:/session/session-1?attempt=1")

    expect(mockRedirect).toHaveBeenCalledWith("/session/session-1?attempt=1")
  })

  it("pages past a full lifecycle-only first page to detect later candidate activity (resume, not redirect)", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: true, attempt_index: 2 },
    })
    // Page 1 is entirely lifecycle events with a next_cursor; the real work sits on
    // page 2. Reading only page 1 would misclassify this worked-on attempt as fresh.
    mockListSessionEvents.mockImplementation(async (_token: string, _id: string, options?: { cursor?: number }) => {
      if ((options?.cursor ?? 0) === 0) {
        return {
          items: [{ event_type: "session_started", payload: {}, timestamp: "2026-08-25T00:00:00Z" }],
          next_cursor: 500,
          limit: 500,
          total: 501,
        }
      }
      return {
        items: [{ event_type: "assistant_turn_started", payload: {}, timestamp: "2026-08-25T00:05:00Z" }],
        next_cursor: null,
        limit: 500,
        total: 501,
      }
    })

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByRole("heading", { level: 1, name: "Welcome back" })).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
    expect(mockListSessionEvents).toHaveBeenCalledTimes(2)
    expect(mockListSessionEvents).toHaveBeenLastCalledWith("candidate-token", "session-1", {
      limit: 500,
      cursor: 500,
    })
  })

  it("states the run's own time limit and drops the second-task sentence for a single-attempt run", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "single", time_limit_minutes: 45 },
    })
    const { container } = render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )
    expect(Array.from(container.querySelectorAll("p"), (p) => p.textContent?.trim())[3]).toBe(
      "You have up to 45 minutes to work on the task. The clock starts once you begin. Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.",
    )
  })

  it("states no time limit for a run without one", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "single", time_limit_minutes: null },
    })
    const { container } = render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )
    expect(Array.from(container.querySelectorAll("p"), (p) => p.textContent?.trim())[3]).toBe(
      "Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.",
    )
  })

  // L217: no invented 30 minutes and no assumed second task.
  it("states no time limit and no second task when the session is unreadable", async () => {
    installAssessmentCookies()
    mockGetSession.mockRejectedValue(
      new AiwApiError("unauthorized", {
        status: 401,
        errorCode: "unauthorized",
        errorDetail: "Invalid assessment session token.",
      }),
    )
    const { container } = render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )
    expect(Array.from(container.querySelectorAll("p"), (p) => p.textContent?.trim())[3]).toBe(
      "Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.",
    )
  })

  it("keeps the second-task sentence for a two-attempt run", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "baseline_evidence", time_limit_minutes: 30 },
    })
    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )
    expect(screen.getByText(/Then, you receive another similar task to complete to give you an opportunity to improve\.$/)).toBeInTheDocument()
  })

  it("keeps an unacknowledged bound session on the landing page", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { preflight_acknowledged: false },
    })

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByRole("heading", { name: "Cornell AI-Ready Workforce Initiative Simulation Center" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Begin the task" })).toBeEnabled()
  })

  it("renders the landing page when a bound session token is unauthorized", async () => {
    installAssessmentCookies()
    mockGetSession.mockRejectedValue(
      new AiwApiError("unauthorized", {
        status: 401,
        errorCode: "unauthorized",
        errorDetail: "Invalid assessment session token.",
      }),
    )

    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve({}),
      }),
    )

    expect(screen.getByRole("heading", { name: "Cornell AI-Ready Workforce Initiative Simulation Center" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Begin the task" })).toBeEnabled()
    expect(mockGetSession).toHaveBeenCalledWith("candidate-token", "session-1")
  })

  it("renders MinimalLaunch for a bare URL without bound cookies", async () => {
    render(await CandidateSessionLaunchPage({
      params: Promise.resolve({ id: "session-1" }),
      searchParams: Promise.resolve({}),
    }))
    expect(screen.getByRole("heading", { name: "Candidate Workspace" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Start assessment" }).closest("form"))
      .toHaveAttribute("action", "/session/session-1/start")
    expect(mockGetSession).not.toHaveBeenCalled()
  })

  it("keeps next and repeated pass-through params on the assessment form", async () => {
    installAssessmentCookies()
    mockGetSession.mockResolvedValue({ id: "session-1", policy: {} })
    render(await CandidateSessionLaunchPage({
      params: Promise.resolve({ id: "session-1" }),
      searchParams: Promise.resolve({ next: "/session/session-1", source: ["one", "two"] }),
    }))
    expect(screen.getByRole("button", { name: "Begin the task" }).closest("form"))
      .toHaveAttribute("action", "/session/session-1/start?next=%2Fsession%2Fsession-1&source=one&source=two")
  })

  it.each(["other session only", "legacy only"])("does not authorize the launch page from %s", async (kind) => {
    const values = kind === "legacy only" ? legacyCandidateSessionCookies("session-1") : candidateSessionCookies("other")
    mockCookies.mockResolvedValue({ get: (name: string) => values[name] === undefined ? undefined : { value: values[name] } })
    render(await CandidateSessionLaunchPage({
      params: Promise.resolve({ id: "session-1" }), searchParams: Promise.resolve({}),
    }))
    expect(screen.getByRole("button", { name: "Start assessment" })).toBeInTheDocument()
    expect(mockGetSession).not.toHaveBeenCalled()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it.each([
    ["missing cookies", null],
    ["forged signature", { [cookieNames.signature]: "forged" }],
    ["different session", { [cookieNames.sessionId]: "other-session" }],
    ["missing token", { [cookieNames.token]: undefined }],
    ["missing candidate", { [cookieNames.candidateId]: undefined }],
    ["missing organization", { [cookieNames.organizationId]: undefined }],
    ["missing expiry", { [cookieNames.expiresAt]: undefined }],
    ["expired token", { [cookieNames.expiresAt]: "2000-01-01T00:00:00Z" }],
  ])("renders the assessment landing without resuming for %s with the explicit flag", async (_case, overrides) => {
    if (overrides) installAssessmentCookies(overrides)
    render(await CandidateSessionLaunchPage({
      params: Promise.resolve({ id: "session-1" }),
      searchParams: Promise.resolve({ assessment: "1" }),
    }))
    expect(screen.getByRole("button", { name: "Begin the task" })).toBeInTheDocument()
    expect(mockGetSession).not.toHaveBeenCalled()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("keeps the minimal launch confirmation for a non-assessment request", async () => {
    const searchParams = { candidate_id: "candidate-1" }
    render(
      await CandidateSessionLaunchPage({
        params: Promise.resolve({ id: "session-1" }),
        searchParams: Promise.resolve(searchParams),
      }),
    )

    expect(screen.getByRole("heading", { name: "Candidate Workspace" })).toBeInTheDocument()
    const submit = screen.getByRole("button", { name: "Start assessment" })
    expect(submit).toHaveAttribute("type", "submit")
    expect(submit.closest("form")).toHaveAttribute("method", "post")
    expect(submit.closest("form")).toHaveAttribute(
      "action",
      "/session/session-1/start?candidate_id=candidate-1",
    )
    expect(screen.queryByText("Continue to your timed Candidate Workspace.")).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /switch to (?:light|dark) theme/i })).not.toBeInTheDocument()
  })

  it("pins the expired-link recovery copy without changing the not-found variant", () => {
    const source = readFileSync(
      join(process.cwd(), "app/(candidate)/link-unavailable/page.tsx"),
      "utf-8",
    )

    expect(source).toContain(': "Contact your facilitator for a new invitation."')
    expect(source).toContain('"This link has expired or been used"')
    expect(source).toContain(
      "We couldn’t open a session from this link. Contact your facilitator for a new invitation.",
    )
    expect(source).not.toContain('"This link is no longer available"')
    expect(source).not.toContain("The link you used to open this session isn’t valid anymore")
    expect(source).not.toContain("ThemeControl")
  })
})
