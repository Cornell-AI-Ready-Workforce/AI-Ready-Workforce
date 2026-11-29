import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))

vi.mock("next/headers", () => ({ cookies: mockCookies }))

import { POST as postWorkspaceMessage } from "@/app/api/candidate/[sessionId]/workspace/messages/route"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"

// The same cookie setup as candidate-proxy-save-refusals.test.ts, kept local so
// each refusal file reads on its own.
describe("candidate message attachment proxy (L346)", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    const values = candidateSessionCookies("session-1")
    mockCookies.mockResolvedValue({
      get: (name: string) => values[name] === undefined ? undefined : { value: values[name] },
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  function send(upstream: Response) {
    const fetchMock = vi.fn().mockResolvedValue(upstream)
    vi.stubGlobal("fetch", fetchMock)
    const response = postWorkspaceMessage(new Request("https://app.test/api/candidate/session-1/workspace/messages", {
      method: "POST",
      headers: { "X-CSRF-Token": "csrf-session-1", "Content-Type": "application/json" },
      body: JSON.stringify({ body: "Read these", attached_artifact_ids: ["artifact-1", "artifact-2"] }),
    }), { params: Promise.resolve({ sessionId: "session-1" }) })
    return { fetchMock, response }
  }

  it("forwards the attached ids to the API", async () => {
    const { fetchMock, response } = send(Response.json({ message_id: "message-1" }, { status: 201 }))
    expect((await response).status).toBe(201)
    const forwarded = JSON.parse(new TextDecoder().decode(fetchMock.mock.calls[0][1].body))
    expect(forwarded).toEqual({ body: "Read these", attached_artifact_ids: ["artifact-1", "artifact-2"] })
  })

  it("names a non-source attachment with an actionable detail", async () => {
    const { response } = send(Response.json({
      detail: "workspace_attachment_not_source",
      error_code: "validation_error",
      error_detail: "workspace_attachment_not_source",
      request_id: "upstream-request-id",
    }, { status: 422 }))

    const refused = await response
    expect(refused.status).toBe(422)
    await expect(refused.json()).resolves.toEqual({
      detail: "That file can’t be attached. Attach a file from Sources and send again.",
      error_code: "workspace_attachment_not_source",
      request_id: expect.any(String),
    })
  })

  it("keeps other 422s generic", async () => {
    const { response } = send(Response.json({
      detail: "attached_artifact_ids has duplicates",
      error_code: "validation_error",
      request_id: "upstream-request-id",
    }, { status: 422 }))

    await expect((await response).json()).resolves.toEqual({
      detail: "The workspace request is invalid.",
      error_code: "candidate_request_invalid",
      request_id: expect.any(String),
    })
  })
})
