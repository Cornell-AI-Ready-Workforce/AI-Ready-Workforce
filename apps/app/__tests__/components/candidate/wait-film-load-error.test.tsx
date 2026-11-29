/**
 * A wait film file that does not load (L711, L712). The card shows without the
 * film, the console gets one error, and the wait keeps polling. The film read
 * is cached per page load, so this file holds only failed reads, one film URL
 * for each: a 404 for acme-hr, and a 200 that is not SVG for acme-finance. The
 * snapshot repeats a small part of session-feedback-view.test.tsx on purpose:
 * that file is at its size baseline and its helpers are private.
 */

import type { ReactElement } from "react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { act, render, screen } from "@testing-library/react"

const { mockRefresh } = vi.hoisted(() => ({ mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"

const FILM_URL = "/wait-films/acme-hr.svg"
// A 200 HTML page, for example a sign-in page or the proxy's 503 page.
const HTML_URL = "/wait-films/acme-finance.svg"

const PENDING: AssessmentDebriefSnapshot = {
  state: "pending",
  selfAssessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
  debrief: null,
  participantId: null,
  organizationId: null,
  error: null,
  scoringStage: "evaluating",
}

let filmReads = 0

async function fetchStub(input: RequestInfo | URL): Promise<Response> {
  if (String(input) === HTML_URL) {
    return new Response("<html><body><svg class=\"wf\"></svg>Sign in</body></html>", {
      status: 200,
      headers: { "content-type": "text/html" },
    })
  }
  if (String(input) !== FILM_URL) return new Response(null, { status: 200 })
  filmReads += 1
  return new Response("Not found", { status: 404, headers: { "content-type": "text/html" } })
}

// React retries a suspended render only inside an awaited act in tests.
// RTL's act, not React's: it sets IS_REACT_ACT_ENVIRONMENT for the call. Test
// files share a worker (isolate: false) and RTL sets the flag only for the
// first file in a worker that imports it, so React's own act can find it unset
// and log "not configured to support act(...)" to console.error.
async function renderSettled(element: ReactElement): Promise<void> {
  await act(async () => {
    render(element)
  })
}

beforeEach(() => {
  mockRefresh.mockReset()
  window.sessionStorage.clear()
  vi.stubGlobal("fetch", fetchStub)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it("shows the card without the film, logs one console error, and keeps polling", async () => {
  vi.useFakeTimers()
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {})
  await renderSettled(<SessionFeedbackView sessionId="session-1" snapshot={PENDING} filmName="acme-hr" />)

  expect(filmReads).toBe(1)
  expect(consoleError).toHaveBeenCalledTimes(1)
  expect(String(consoleError.mock.calls[0][0])).toContain(FILM_URL)
  expect(screen.queryByTestId("wait-film")).toBeNull()
  expect(screen.queryByRole("button", { name: "Pause animation" })).toBeNull()
  // No empty frame stays behind: the film's wrapper is empty and takes no space.
  const wrapper = screen.getByRole("status").querySelector('[aria-live="off"]')
  expect(wrapper).toBeEmptyDOMElement()
  expect(wrapper).toHaveClass("empty:hidden")
  expect(screen.getByRole("heading", { name: "Preparing your feedback" })).toBeInTheDocument()
  expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()

  // The polls go on, and their re-renders neither read the film again nor log again.
  await act(() => vi.advanceTimersByTimeAsync(95 * 1000))
  expect(mockRefresh).toHaveBeenCalled()
  expect(screen.getByRole("heading", { name: "Your reviewers are reading your session" })).toBeInTheDocument()
  expect(filmReads).toBe(1)
  expect(consoleError).toHaveBeenCalledTimes(1)
  expect(screen.queryByTestId("wait-film")).toBeNull()
})

it("does not inject a 200 answer that is not image/svg+xml, and logs one console error", async () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {})
  await renderSettled(<SessionFeedbackView sessionId="session-1" snapshot={PENDING} filmName="acme-finance" />)

  expect(consoleError).toHaveBeenCalledTimes(1)
  expect(String(consoleError.mock.calls[0][0])).toContain(HTML_URL)
  expect(screen.queryByTestId("wait-film")).toBeNull()
  expect(screen.queryByRole("button", { name: "Pause animation" })).toBeNull()
  expect(document.querySelector("svg.wf")).toBeNull()
  expect(screen.queryByText("Sign in")).toBeNull()
  expect(screen.getByRole("status").querySelector('[aria-live="off"]')).toBeEmptyDOMElement()
  expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
})
