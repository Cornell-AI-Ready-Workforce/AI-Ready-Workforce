// The front door's failure log and its header read: the log carries the
// reason and the API error fields, never the pseudonymous Connect ids.
import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockHeaders, mockRedirect, mockStudyEntry } = vi.hoisted(() => ({
  mockHeaders: vi.fn(),
  mockRedirect: vi.fn(),
  mockStudyEntry: vi.fn(),
}))

vi.mock("next/server", () => ({ connection: vi.fn() }))
vi.mock("next/headers", () => ({ headers: mockHeaders }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ studyEntry: mockStudyEntry }) }))

import StudyFrontDoorEntry from "@/app/study-front-door-entry"
import { AiwApiError } from "@/lib/aiw/types"

const IDS = { participantId: "SECRET-PID", assignmentId: "SECRET-AID", projectId: "SECRET-JID" }

async function renderPage() {
  render(await StudyFrontDoorEntry({ searchParams: Promise.resolve(IDS) }))
}

const consoleError = () => vi.mocked(console.error)
const loggedText = () => JSON.stringify(consoleError().mock.calls)

describe("study front door log", () => {
  beforeEach(() => {
    mockHeaders.mockReset()
    mockHeaders.mockResolvedValue(new Headers())
    mockRedirect.mockReset()
    mockStudyEntry.mockReset()
    vi.spyOn(console, "error").mockImplementation(() => {})
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("logs the reason and the API error fields of a failed exchange", async () => {
    mockStudyEntry.mockRejectedValue(
      new AiwApiError("http_error: 409", { status: 409, errorCode: "http_error", errorDetail: "upstream 409", requestId: "req-9" }),
    )

    await renderPage()

    expect(consoleError()).toHaveBeenCalledOnce()
    expect(consoleError()).toHaveBeenCalledWith("[study-entry] launch failed", {
      reason: "closed",
      status: 409,
      errorCode: "http_error",
      requestId: "req-9",
    })
    expect(loggedText()).not.toMatch(/SECRET-/)
  })

  it("logs null API fields for a thrown non-API error", async () => {
    mockStudyEntry.mockRejectedValue(new Error("connect ECONNREFUSED"))

    await renderPage()

    expect(consoleError()).toHaveBeenCalledWith("[study-entry] launch failed", {
      reason: "unavailable",
      status: null,
      errorCode: null,
      requestId: null,
    })
  })

  it("logs a refused start url without the ids", async () => {
    mockStudyEntry.mockResolvedValue({ start_url: "https://evil.test/steal" })

    await renderPage()

    expect(consoleError()).toHaveBeenCalledWith("[study-entry] refused a non-relative start_url from the backend")
    expect(loggedText()).not.toMatch(/SECRET-/)
  })

  it("does not log an expired link", async () => {
    mockRedirect.mockImplementation((url: string) => {
      throw new Error(`NEXT_REDIRECT:${url}`)
    })
    mockStudyEntry.mockRejectedValue(
      new AiwApiError("http_error: 410", { status: 410, errorCode: "http_error", errorDetail: "upstream 410", requestId: "req-1" }),
    )

    await expect(StudyFrontDoorEntry({ searchParams: Promise.resolve(IDS) })).rejects.toThrow("NEXT_REDIRECT:/link-unavailable?reason=expired")
    expect(consoleError()).not.toHaveBeenCalled()
  })

  it("shows the connection-failed state when the request headers cannot be read", async () => {
    mockHeaders.mockRejectedValue(new Error("headers unavailable"))

    await renderPage()

    expect(screen.getByRole("heading", { name: "Connection failed" })).toBeInTheDocument()
    expect(mockStudyEntry).not.toHaveBeenCalled()
    expect(mockRedirect).not.toHaveBeenCalled()
  })
})
