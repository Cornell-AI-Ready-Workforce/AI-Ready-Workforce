import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCreateAiwClientFromEnv } = vi.hoisted(() => ({
  mockCreateAiwClientFromEnv: vi.fn(),
}))

vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: mockCreateAiwClientFromEnv,
}))

import { GET as launchAssessment } from "@/app/assessment/start/route"
import { AiwApiError } from "@/lib/aiw/types"

function apiError(status: number): AiwApiError {
  return new AiwApiError(`http_error: upstream ${status}`, {
    status,
    errorCode: "http_error",
    errorDetail: `upstream ${status}`,
    requestId: "req-123",
  })
}

const REQUEST_ID = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"

describe("assessment start route handler", () => {
  beforeEach(() => {
    mockCreateAiwClientFromEnv.mockReset()
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it.each([
    [404, "/link-unavailable?reason=not_found"],
    [410, "/link-unavailable?reason=expired"],
    [409, "/link-unavailable?reason=not_ready"],
  ])("maps backend status %i to the branded unavailable route", async (status, location) => {
    mockCreateAiwClientFromEnv.mockReturnValue({
      launchAssessment: vi.fn().mockRejectedValue(apiError(status)),
    })

    const response = await launchAssessment(
      new Request("http://localhost:3024/assessment/start?token=invalid-token"),
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe(location)
    expect(response.headers.get("content-type")).toBeNull()
  })

  // A refused launch shares one candidate page, so the server log must tell the
  // refusals apart. It carries the code and request id, never the detail text.
  it.each([
    ["feedback_arm_requires_two_tasks", "feedback_arm_requires_two_tasks", REQUEST_ID, REQUEST_ID],
    ["unknown_error", "unknown_error", REQUEST_ID, REQUEST_ID],
    ["run closed for jane@example.com", "unclassified", REQUEST_ID, REQUEST_ID],
    // An identifier-shaped request id that is not a UUID can still carry a name.
    ["feedback_arm_requires_two_tasks", "feedback_arm_requires_two_tasks", "candidate:jane.doe", null],
  ])("logs the refused launch's code %s as %s before the not_ready redirect", async (errorCode, logged, requestId, loggedRequestId) => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {})
    mockCreateAiwClientFromEnv.mockReturnValue({
      launchAssessment: vi.fn().mockRejectedValue(
        new AiwApiError(`${errorCode}: Feedback arm needs a family with two tasks.`, {
          status: 409,
          errorCode,
          errorDetail: "Feedback arm needs a family with two tasks.",
          requestId,
        }),
      ),
    })

    const response = await launchAssessment(
      new Request("http://localhost:3024/assessment/start?token=refused-token"),
    )

    expect(response.headers.get("location")).toBe("/link-unavailable?reason=not_ready")
    expect(consoleError).toHaveBeenCalledWith("[candidate/launch] link unavailable", {
      reason: "not_ready",
      sessionId: null,
      status: 409,
      errorCode: logged,
      requestId: loggedRequestId,
    })
    consoleError.mockRestore()
  })

  it("preserves rate-limit failures as explicit JSON", async () => {
    mockCreateAiwClientFromEnv.mockReturnValue({
      launchAssessment: vi.fn().mockRejectedValue(apiError(429)),
    })

    const response = await launchAssessment(
      new Request("http://localhost:3024/assessment/start?token=rate-limited-token"),
    )

    expect(response.status).toBe(429)
    expect(await response.json()).toEqual({ detail: "upstream 429" })
    expect(response.headers.get("location")).toBeNull()
  })

  it("maps an invalid or expired launch JWT expiry to the branded expired-link route", async () => {
    mockCreateAiwClientFromEnv.mockReturnValue({
      launchAssessment: vi.fn().mockResolvedValue({
        access_token: "already-expired-jwt",
        expires_at: "not-a-timestamp",
        session_id: "session-1",
        candidate_id: "candidate-1",
        organization_id: "tenant-a",
        organization_slug: "tenant-a",
        session_start_url:
          "/session/session-1/start",
      }),
    })

    const response = await launchAssessment(
      new Request("http://localhost:3024/assessment/start?token=expired-token"),
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe(
      "/link-unavailable?reason=expired",
    )
    expect(response.headers.get("set-cookie")).toBeNull()
  })
})
