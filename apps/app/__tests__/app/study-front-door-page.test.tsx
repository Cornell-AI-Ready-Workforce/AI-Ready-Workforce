import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockConnection, mockHeaders, mockRedirect, mockCreateAiwClientFromEnv, mockStudyEntry } =
  vi.hoisted(() => ({
    mockConnection: vi.fn(),
    mockHeaders: vi.fn(),
    mockRedirect: vi.fn(),
    mockCreateAiwClientFromEnv: vi.fn(),
    mockStudyEntry: vi.fn(),
  }))

vi.mock("next/server", () => ({ connection: mockConnection }))
vi.mock("next/headers", () => ({ headers: mockHeaders }))
vi.mock("next/navigation", () => ({ redirect: mockRedirect }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: mockCreateAiwClientFromEnv }))
vi.mock("@/components/theme-control", () => ({ ThemeControl: () => <div data-testid="theme-control" /> }))

import StudyFrontDoorEntry from "@/app/study-front-door-entry"
import { AiwApiError } from "@/lib/aiw/types"

const REDIRECT_SENTINEL = "NEXT_REDIRECT"

function apiError(status: number): AiwApiError {
  return new AiwApiError(`http_error: ${status}`, {
    status,
    errorCode: "http_error",
    errorDetail: `upstream ${status}`,
    requestId: "req-1",
  })
}

function validParams() {
  return { participantId: "p-1", assignmentId: "a-1", projectId: "j-1" }
}

async function renderPage(params: Record<string, string | string[] | undefined>) {
  render(await StudyFrontDoorEntry({ searchParams: Promise.resolve(params) }))
}

describe("study front door page", () => {
  beforeEach(() => {
    mockConnection.mockReset()
    mockHeaders.mockReset()
    mockHeaders.mockResolvedValue(new Headers({ host: "localhost:3000" }))
    mockRedirect.mockReset()
    mockRedirect.mockImplementation((url: string) => {
      throw new Error(`${REDIRECT_SENTINEL}:${url}`)
    })
    mockCreateAiwClientFromEnv.mockReset()
    mockStudyEntry.mockReset()
    mockCreateAiwClientFromEnv.mockReturnValue({ studyEntry: mockStudyEntry })
    vi.spyOn(console, "error").mockImplementation(() => {})
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("exchanges the three ids and redirects to the returned start url", async () => {
    mockStudyEntry.mockResolvedValue({ start_url: "/assessment/start?token=launch-1" })

    await expect(
      StudyFrontDoorEntry({ searchParams: Promise.resolve(validParams()) }),
    ).rejects.toThrow(`${REDIRECT_SENTINEL}:/assessment/start?token=launch-1`)

    expect(mockConnection).toHaveBeenCalledOnce()
    expect(mockStudyEntry).toHaveBeenCalledWith(
      { participantId: "p-1", assignmentId: "a-1", projectId: "j-1" },
      undefined,
    )
    expect(mockRedirect).toHaveBeenCalledWith("/assessment/start?token=launch-1")
  })

  it("forwards the proxy org slug for a study arrival", async () => {
    mockHeaders.mockResolvedValue(new Headers({ "x-aiw-org-slug": "cc" }))
    mockStudyEntry.mockResolvedValue({ start_url: "/assessment/start?token=org-launch" })
    await expect(StudyFrontDoorEntry({ searchParams: Promise.resolve(validParams()) })).rejects.toThrow(REDIRECT_SENTINEL)
    expect(mockStudyEntry).toHaveBeenCalledWith({ ...validParams(), orgSlug: "cc" }, undefined)
  })

  it("forwards a valid client IP for rate limiting", async () => {
    mockHeaders.mockResolvedValue(
      new Headers({ host: "localhost:3000", "x-forwarded-for": "198.51.100.9" }),
    )
    mockStudyEntry.mockResolvedValue({ start_url: "/assessment/start?token=launch-1" })

    await expect(
      StudyFrontDoorEntry({ searchParams: Promise.resolve(validParams()) }),
    ).rejects.toThrow(REDIRECT_SENTINEL)

    expect(mockStudyEntry).toHaveBeenCalledWith(expect.anything(), "198.51.100.9")
  })

  it.each([
    ["participantId"],
    ["assignmentId"],
    ["projectId"],
  ])("shows the missing-information state and never calls the API when %s is absent", async (missing) => {
    const params: Record<string, string> = validParams()
    delete params[missing]

    await renderPage(params)

    expect(screen.getByRole("heading", { name: /invalid assessment link/i })).toBeInTheDocument()
    expect(screen.queryByTestId("theme-control")).not.toBeInTheDocument()
    expect(mockStudyEntry).not.toHaveBeenCalled()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("treats a blank (whitespace) id as missing", async () => {
    await renderPage({ participantId: "  ", assignmentId: "a-1", projectId: "j-1" })

    expect(screen.getByRole("heading", { name: /invalid assessment link/i })).toBeInTheDocument()
    expect(mockStudyEntry).not.toHaveBeenCalled()
  })

  it("maps 422 to the missing-information state", async () => {
    mockStudyEntry.mockRejectedValue(apiError(422))
    await renderPage(validParams())
    expect(screen.getByRole("heading", { name: /invalid assessment link/i })).toBeInTheDocument()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  // A 404 is "unknown link or mismatched study ids" — a bad link, not a
  // transport failure. It must not borrow the network-failure heading.
  it("maps a 404 not_found to the invalid-link state, not connection failed", async () => {
    mockStudyEntry.mockRejectedValue(
      new AiwApiError("not_found: assessment link not found", {
        status: 404,
        errorCode: "not_found",
        errorDetail: "assessment link not found",
        requestId: "req-1",
      }),
    )

    await renderPage(validParams())

    expect(screen.getByRole("heading", { name: /invalid assessment link/i })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: /connection failed/i })).toBeNull()
    expect(mockRedirect).not.toHaveBeenCalled()
  })

  it("maps 409 to the closed state", async () => {
    mockStudyEntry.mockRejectedValue(apiError(409))
    await renderPage(validParams())
    expect(screen.getByRole("heading", { name: /this assessment has ended/i })).toBeInTheDocument()
  })

  it("redirects revoked study entries to the existing expired-link page", async () => {
    mockStudyEntry.mockRejectedValue(apiError(410))
    await expect(
      StudyFrontDoorEntry({ searchParams: Promise.resolve(validParams()) }),
    ).rejects.toThrow(`${REDIRECT_SENTINEL}:/link-unavailable?reason=expired`)
  })

  it("maps 429 to the too-many-attempts state", async () => {
    mockStudyEntry.mockRejectedValue(apiError(429))
    await renderPage(validParams())
    expect(screen.getByRole("heading", { name: /too many attempts/i })).toBeInTheDocument()
  })

  it.each([[503]])("maps %i to the unavailable state", async (status) => {
    mockStudyEntry.mockRejectedValue(apiError(status))
    await renderPage(validParams())
    expect(screen.getByRole("heading", { name: /connection failed/i })).toBeInTheDocument()
  })

  it("maps a network/thrown error to the unavailable state", async () => {
    mockStudyEntry.mockRejectedValue(new Error("connect ECONNREFUSED"))
    await renderPage(validParams())
    expect(screen.getByRole("heading", { name: /connection failed/i })).toBeInTheDocument()
  })

  it("refuses a non-relative start url instead of redirecting off-origin", async () => {
    mockStudyEntry.mockResolvedValue({ start_url: "https://evil.test/steal" })
    await renderPage(validParams())
    expect(mockRedirect).not.toHaveBeenCalled()
    expect(screen.getByRole("heading", { name: /connection failed/i })).toBeInTheDocument()
  })

  it.each([
    "//evil.test/steal",
    "/\\evil.test/steal",
    "/\\/evil.test/steal",
    "\\/\\/evil.test/steal",
    "/assessment/start/../../etc",
    "/elsewhere?token=launch-1",
  ])("refuses redirect bypass variant %s", async (startUrl) => {
    mockStudyEntry.mockResolvedValue({ start_url: startUrl })
    await renderPage(validParams())
    expect(mockRedirect).not.toHaveBeenCalled()
    expect(screen.getByRole("heading", { name: /connection failed/i })).toBeInTheDocument()
  })

  it("never renders the pseudonymous ids in an error state", async () => {
    mockStudyEntry.mockRejectedValue(apiError(503))
    const { container } = render(
      await StudyFrontDoorEntry({
        searchParams: Promise.resolve({
          participantId: "SECRET-PID",
          assignmentId: "SECRET-AID",
          projectId: "SECRET-JID",
        }),
      }),
    )
    expect(container.textContent).not.toContain("SECRET-PID")
    expect(container.textContent).not.toContain("SECRET-AID")
    expect(container.textContent).not.toContain("SECRET-JID")
  })
})
