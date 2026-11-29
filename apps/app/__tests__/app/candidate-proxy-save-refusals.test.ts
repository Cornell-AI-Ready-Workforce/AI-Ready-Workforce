import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))

vi.mock("next/headers", () => ({ cookies: mockCookies }))

import { POST as saveCandidateArtifactRevision } from "@/app/api/candidate/[sessionId]/workspace/artifacts/[artifactId]/revisions/route"
import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"

describe("candidate artifact save refusal proxy", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", "https://api.aiw.example.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    // Keep this setup local so refusal coverage stays beside the candidate proxy.
    const values = candidateSessionCookies("session-1")
    mockCookies.mockResolvedValue({
      get: (name: string) => values[name] === undefined ? undefined : { value: values[name] },
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it.each([
    { rule: "expected_text", element_id: "s1-title", op_kind: "set_text" },
    { rule: "file_size", element_id: null, op_kind: null },
  ])("forwards deck refusal fields verbatim for $rule", async (refusal) => {
    const fields = {
      error_code: "deck_html_invalid",
      error_detail: `deck_html_invalid:${refusal.rule}`,
      ...refusal,
    }
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "upstream detail must stay private",
      request_id: "upstream-request-id",
      ...fields,
      internal_debug: "upstream debug must stay private",
    }, { status: 409 })))

    const response = await saveCandidateArtifactRevision(new Request(
      "https://app.test/api/candidate/session-1/workspace/artifacts/artifact-1/revisions",
      { method: "POST", headers: { "X-CSRF-Token": "csrf-session-1" } },
    ), { params: Promise.resolve({ sessionId: "session-1", artifactId: "artifact-1" }) })

    expect(response.status).toBe(409)
    const body = await response.json()
    expect(body).toEqual({
      detail: "The workspace request could not be completed.",
      request_id: expect.any(String),
      ...fields,
    })
    expect(body).not.toHaveProperty("internal_debug")
    expect(body.request_id).not.toBe("upstream-request-id")
    expect(response.headers.get("X-Request-Id")).toBe(body.request_id)
  })

  it("forwards the stale base and current revision without unrelated upstream fields", async () => {
    const currentRevision = {
      revision_id: "revision-2",
      content: "<section data-slide><p data-id=\"s1-title\">Saved draft</p></section>",
      content_hash: "saved-content-hash",
      metadata: { content_mode: "deck_html_v1" },
    }
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "upstream detail must stay private",
      error_code: "stale_base_revision",
      error_detail: "stale_base_revision",
      request_id: "upstream-request-id",
      current_revision: currentRevision,
      internal_debug: "upstream debug must stay private",
    }, { status: 409 })))

    const response = await saveCandidateArtifactRevision(new Request(
      "https://app.test/api/candidate/session-1/workspace/artifacts/artifact-1/revisions",
      { method: "POST", headers: { "X-CSRF-Token": "csrf-session-1" } },
    ), { params: Promise.resolve({ sessionId: "session-1", artifactId: "artifact-1" }) })

    expect(response.status).toBe(409)
    const body = await response.json()
    expect(body).toEqual({
      detail: "The file changed since you started editing.",
      error_code: "stale_base_revision",
      error_detail: "stale_base_revision",
      request_id: expect.any(String),
      current_revision: currentRevision,
    })
    expect(body).not.toHaveProperty("internal_debug")
    expect(body.request_id).not.toBe("upstream-request-id")
    expect(response.headers.get("X-Request-Id")).toBe(body.request_id)
  })

  it.each([
    { subPath: "workspace/artifacts/artifact-1/revisions", method: "POST", status: 422 },
    { subPath: "workspace/artifacts/artifact-1/revisions", method: "GET", status: 409 },
    { subPath: "workspace/messages", method: "POST", status: 409 },
  ])("keeps sanitization for $method $subPath with status $status", async ({ subPath, method, status }) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "upstream detail must stay private",
      error_code: "deck_html_invalid",
      error_detail: "deck_html_invalid:expected_text",
      rule: "expected_text",
      element_id: "s1-title",
      op_kind: "set_text",
      current_revision: { revision_id: "revision-2" },
      internal_debug: "upstream debug must stay private",
    }, { status })))
    const handler = createCandidateRouteHandler(subPath)

    const response = await handler(new Request(
      `https://app.test/api/candidate/session-1/${subPath}`,
      { method, headers: { "X-CSRF-Token": "csrf-session-1" } },
    ), { params: Promise.resolve({ sessionId: "session-1" }) })

    expect(response.status).toBe(status)
    await expect(response.json()).resolves.toEqual({
      detail: status === 422 ? "The workspace request is invalid." : "The workspace request could not be completed.",
      error_code: status === 422 ? "candidate_request_invalid" : "deck_html_invalid",
      request_id: expect.any(String),
    })
  })
})
