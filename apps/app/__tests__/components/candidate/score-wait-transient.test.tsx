/**
 * C-B1, C-B2: the score wait on /feedback and /reflection, fed by the real
 * loaders over a mocked API client. A 5xx or a transport failure keeps the
 * wait card, the self-assessment draft and the poller. Authentication, session
 * binding and retirement stay final: nothing polls.
 */
import { createHmac } from "node:crypto"
import { act, type ReactElement } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

const { cookieStore, client, mockRefresh } = vi.hoisted(() => ({ cookieStore: vi.fn(), client: vi.fn(), mockRefresh: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: cookieStore, headers: async () => new Headers() }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: client }))
// The loaders' error mapping needs the real unstable_rethrow.
vi.mock("next/navigation", async (importOriginal) => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { ...(await importOriginal<typeof import("next/navigation")>()), useRouter: () => router }
})

import { loadAssessmentDebrief, loadSelfReflection } from "@/actions/assessment-runs"
import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { signSessionBinding } from "@/lib/aiw/session-binding"
import { AiwTransportError } from "@/lib/aiw/transport-error"
import { AiwApiError, type SelfReflectionStatus } from "@/lib/aiw/types"

const SESSION = "session-1"
const REQUIRED = { session_id: SESSION, attempt_index: 1, required: true, recorded: null }
const RECORDED = { ...REQUIRED, required: false, recorded: { rating: 4, comment: "Draft.", recorded_at: "2026-11-10T10:00:00Z" } }
const UNAVAILABLE = /isn’t available yet/

const apiError = (status: number, errorDetail: string) =>
  new AiwApiError(errorDetail, { status, errorCode: errorDetail.split(":")[0], errorDetail })
const transport = () => new AiwTransportError(new TypeError("fetch failed"))
const TRANSIENT: [string, () => Error][] = [["a 503", () => apiError(503, "database_statement_timeout")], ["a transport failure", transport]]
const SECRET = "a".repeat(64)
const FINAL: [string, Record<string, string | undefined>, Error | null][] = [
  ["an invalid session binding", { signature: "invalid" }, null],
  ["a binding to another session", { sessionId: "session-2", signature: createHmac("sha256", SECRET).update("session-2").digest("hex") }, null],
  ["a missing token", { token: undefined }, null],
  ["a 401", {}, apiError(401, "token_expired")],
  ["a retired score", {}, apiError(409, "scoring_protocol_retired:moves_v1")],
  ["a malformed API base URL", {}, new TypeError("Failed to parse URL from not a url/v1/sessions")],
  ["a null dereference", {}, new TypeError("Cannot read properties of null (reading 'status')")],
]

function bindCookies(overrides: Record<string, string | undefined> = {}) {
  const names = assessmentSessionCookieNames(SESSION)
  const values: Record<string, string | undefined> = {
    [names.token]: "jwt", [names.sessionId]: SESSION, [names.signature]: signSessionBinding(SESSION),
    [names.candidateId]: "candidate-1", [names.organizationId]: "org-1",
    ...Object.fromEntries(Object.entries(overrides).map(([key, value]) => [names[key as keyof typeof names], value])),
  }
  cookieStore.mockResolvedValue({ get: (key: string) => (values[key] ? { value: values[key] } : undefined) })
}

function reflection(overrides: Partial<SelfReflectionStatus> = {}): SelfReflectionStatus {
  return {
    self_assessment: REQUIRED, session_id: SESSION, attempt_index: 1, feedback_condition: "self_reflection",
    improvement_bonus: false, overall_score_out_of_5: null, score_state: "pending", score_stage: "summarizing",
    score_error_detail: null, recorded: false, recorded_at: null, reflection: null, feedback_reaction_recorded: false,
    dimensions: [], next_attempt_start_url: "/assessment/start?token=task-2", next_attempt_label: "Start Task 2",
    ...overrides,
  }
}

async function advance(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms))
}

function draft(): void {
  fireEvent.click(screen.getByRole("radio", { name: "4" }))
  fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), { target: { value: "Draft." } })
}

function expectDraft(): void {
  expect(screen.getByRole("radio", { name: "4" })).toHaveAttribute("aria-checked", "true")
  expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveValue("Draft.")
  expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument()
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", SECRET)
  cookieStore.mockReset()
  client.mockReset()
  mockRefresh.mockReset()
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })))
  bindCookies()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

describe("/reflection score wait", () => {
  const read = (getSelfReflection: () => Promise<unknown>) => {
    client.mockReturnValue({ getSelfReflection })
    return loadSelfReflection(SESSION)
  }

  it("keeps the self-assessment draft and the poller through a 5xx and a transport failure, then shows the score", async () => {
    const view = render(<SessionReflectionView snapshot={await read(async () => reflection())} />)
    draft()
    for (const [, failure] of TRANSIENT) {
      const polls = mockRefresh.mock.calls.length
      await advance(3000)
      expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
      view.rerender(<SessionReflectionView snapshot={await read(async () => { throw failure() })} />)
      expectDraft()
      expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(1)
    }
    const polls = mockRefresh.mock.calls.length
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
    view.rerender(<SessionReflectionView snapshot={await read(async () => reflection({ score_state: "ready", score_stage: null, overall_score_out_of_5: 3, self_assessment: RECORDED }))} />)
    expect(screen.getByText("/5 overall")).toBeInTheDocument()
    expect(screen.getByText("3")).toBeInTheDocument()
  })

  it("shows the wait card for a transient first read and polls until a read succeeds", async () => {
    const view = render(<SessionReflectionView snapshot={await read(async () => { throw transport() })} />)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your overall score$/)
    expect(screen.queryByText(UNAVAILABLE)).not.toBeInTheDocument()
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(<SessionReflectionView snapshot={await read(async () => reflection())} />)
    expect(screen.getByRole("radio", { name: "4" })).toBeInTheDocument()
  })

  it("keeps the reached wait phase after the error card and its Refresh", async () => {
    const view = render(<SessionReflectionView snapshot={await read(async () => reflection({ self_assessment: RECORDED }))} />)
    await advance(90_000)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Your reviewers are reading your session$/)
    view.rerender(<SessionReflectionView snapshot={await read(async () => { throw apiError(403, "forbidden") })} />)
    expect(screen.getByText(UNAVAILABLE)).toBeInTheDocument()
    mockRefresh.mockReset()
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(<SessionReflectionView snapshot={await read(async () => reflection({ self_assessment: RECORDED }))} />)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Your reviewers are reading your session$/)
  })

  it.each(FINAL)("keeps %s final with no polling", async (_name, cookies, failure) => {
    bindCookies(cookies)
    render(<SessionReflectionView snapshot={await read(async () => { throw failure })} />)
    expect(screen.queryByRole("status")).not.toBeInTheDocument()
    await advance(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })
})

describe("/feedback score wait", () => {
  const pending = () => apiError(409, "debrief_pending")
  const read = (
    getAssessmentDebrief: () => Promise<unknown>,
    job: () => Promise<unknown> = async () => ({ status: "running", stage: "summarizing" }),
    getSelfAssessment: () => Promise<unknown> = async () => REQUIRED,
  ) => {
    client.mockReturnValue({ getAssessmentDebrief, getSessionScoringJob: job, getSelfAssessment })
    return loadAssessmentDebrief(SESSION)
  }
  const waiting = (getSelfAssessment?: () => Promise<unknown>, stage = "summarizing") =>
    read(async () => { throw pending() }, async () => ({ status: "running", stage }), getSelfAssessment)

  it("keeps the rating draft and the poller through transient self-assessment reads, then continues", async () => {
    const view = render(<SessionFeedbackView sessionId={SESSION} snapshot={await waiting()} />)
    draft()
    for (const [, failure] of TRANSIENT) {
      const polls = mockRefresh.mock.calls.length
      await advance(3000)
      expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
      view.rerender(<SessionFeedbackView sessionId={SESSION} snapshot={await waiting(async () => { throw failure() })} />)
      expectDraft()
      expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(1)
    }
    const polls = mockRefresh.mock.calls.length
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
    view.rerender(<SessionFeedbackView sessionId={SESSION} snapshot={await waiting(undefined, "reviewing")} />)
    expectDraft()
    expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(2)
  })

  it("keeps the existing read-error card for a final self-assessment read error", async () => {
    const view = render(<SessionFeedbackView sessionId={SESSION} snapshot={await waiting()} />)
    view.rerender(<SessionFeedbackView sessionId={SESSION} snapshot={await waiting(async () => { throw apiError(403, "forbidden") })} />)
    expect(screen.getByRole("alert")).toHaveTextContent(/^Your self-assessment couldn’t be loaded\. Refresh and try again\.$/)
    expect(screen.queryByRole("radio", { name: "4" })).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument()
  })

  it.each([
    ["debrief", (failure: Error) => read(async () => { throw failure })],
    ["scoring-job", (failure: Error) => read(async () => { throw pending() }, async () => { throw failure })],
  ])("keeps the wait card, the draft and the poller through transient %s reads until scoring ends", async (_source, failing) => {
    const view = render(<SessionFeedbackView sessionId={SESSION} snapshot={await read(async () => { throw pending() })} />)
    draft()
    for (const [, failure] of TRANSIENT) {
      const polls = mockRefresh.mock.calls.length
      await advance(3000)
      expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
      view.rerender(<SessionFeedbackView sessionId={SESSION} snapshot={await failing(failure())} />)
      expectDraft()
      expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(1)
    }
    const polls = mockRefresh.mock.calls.length
    await advance(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(polls + 1)
    client.mockReturnValue({ getAssessmentDebrief: async () => { throw apiError(409, "self_assessment_required") }, getSelfAssessment: async () => REQUIRED })
    view.rerender(<SessionFeedbackView sessionId={SESSION} snapshot={await loadAssessmentDebrief(SESSION)} />)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Your feedback is ready$/)
    expectDraft()
  })

  it.each(FINAL)("keeps %s final with no polling", async (_name, cookies, failure) => {
    bindCookies(cookies)
    render(<SessionFeedbackView sessionId={SESSION} snapshot={await read(async () => { throw failure })} />)
    expect(screen.queryByRole("status")).not.toBeInTheDocument()
    await advance(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })
})

// Each page over the real loader: a null failure is a pending read.
const PAGES: [string, (failure: Error | null) => Promise<ReactElement>][] = [
  ["/reflection", async (failure) => {
    client.mockReturnValue({ getSelfReflection: async () => { if (failure) throw failure; return reflection() } })
    return <SessionReflectionView snapshot={await loadSelfReflection(SESSION)} />
  }],
  ["/feedback", async (failure) => {
    client.mockReturnValue({
      getAssessmentDebrief: async () => { throw failure ?? apiError(409, "debrief_pending") },
      getSessionScoringJob: async () => ({ status: "running", stage: "summarizing" }),
      getSelfAssessment: async () => REQUIRED,
    })
    return <SessionFeedbackView sessionId={SESSION} snapshot={await loadAssessmentDebrief(SESSION)} />
  }],
]

// Two probes overlap; the newer one refreshes into a final result. The older
// probe lands after it and must not refresh, and a 503 read that lands after
// the final result must not start another wait. Only Refresh restarts it.
describe("a probe that lands after a final result", () => {
  it.each(PAGES)("keeps the final card on %s", async (_page, page) => {
    const probes: ((response: Response) => void)[] = []
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => probes.push(resolve))))
    const view = render(await page(null))
    await advance(3000)
    await advance(3000)
    expect(probes).toHaveLength(2)
    await act(async () => probes[1](new Response(null, { status: 200 })))
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(await page(apiError(401, "token_expired")))
    const final = document.body.textContent
    await act(async () => probes[0](new Response(null, { status: 200 })))
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(await page(apiError(503, "database_statement_timeout")))
    expect(document.body.textContent).toBe(final)
    await advance(60_000)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(mockRefresh).toHaveBeenCalledOnce()
  })
})

// Refresh results can land out of order, so a later read is no proof of newer
// server state: a final card (an error or a retired score) stays until Refresh.
describe("a final result holds against every later read", () => {
  it.each(PAGES)("keeps the 401 card on %s over a later pending read until Refresh", async (_page, page) => {
    const view = render(await page(apiError(401, "token_expired")))
    const final = document.body.textContent
    view.rerender(await page(null))
    expect(document.body.textContent).toBe(final)
    await advance(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
    expect(mockRefresh).toHaveBeenCalledOnce()
    view.rerender(await page(null))
    expect(document.body.textContent).not.toBe(final)
    await advance(3000)
    expect(fetch).toHaveBeenCalledOnce()
  })

  it.each(PAGES)("keeps the retired card on %s over a later 503, also past the cap", async (_page, page) => {
    const view = render(await page(apiError(409, "scoring_protocol_retired:moves_v1")))
    const final = document.body.textContent
    view.rerender(await page(apiError(503, "database_statement_timeout")))
    expect(document.body.textContent).toBe(final)
    await advance(35 * 60_000)
    expect(document.body.textContent).toBe(final)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })
})

// A loader failure that is not an API error shows the card's generic text, never its raw message.
describe("an unexpected loader failure", () => {
  const UNEXPECTED: [string, Error][] = [
    ["a malformed API base URL", new TypeError("Failed to parse URL from api.internal:8000/v1/assessment-sessions/session-1/debrief")],
    ["a null dereference", new TypeError("Cannot read properties of null (reading 'getSelfReflection')")],
  ]

  it.each(PAGES.flatMap(([name, page]) => UNEXPECTED.map(([failureName, failure]) => [name, failureName, page, failure] as const)))(
    "keeps %s final with no raw detail for %s",
    async (_name, _failureName, page, failure) => {
      render(await page(failure))
      expect(screen.queryByRole("status")).not.toBeInTheDocument()
      expect(screen.getByText(/^(Your feedback|This step) isn’t ready for this session yet\.$/)).toBeInTheDocument()
      expect(document.body.textContent).not.toMatch(/api\.internal|\/v1\/|Cannot read|reading|getSelfReflection/)
      await advance(60_000)
      expect(mockRefresh).not.toHaveBeenCalled()
    },
  )
})
