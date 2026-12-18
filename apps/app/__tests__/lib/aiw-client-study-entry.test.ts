import { afterEach, describe, expect, it, vi } from "vitest"

import { AiwApiClient } from "@/lib/aiw/client"
import { AiwApiError } from "@/lib/aiw/types"

function client(): AiwApiClient {
  return new AiwApiClient({
    baseUrl: "http://api.example.test",
    bootstrapToken: "bootstrap",
    organizationId: "org-acme",
    adminUserId: "admin-1",
    candidateUserId: "candidate-1",
  })
}

describe("AiwApiClient study entry", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("posts the three pseudonymous ids unauthenticated and returns the start url", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ start_url: "/assessment/start?token=launch-1" }), {
        status: 201,
        headers: { "Content-Type": "application/json" },
      }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const result = await client().studyEntry({
      participantId: "p-1",
      assignmentId: "a-1",
      projectId: "j-1",
    })

    expect(result).toEqual({ start_url: "/assessment/start?token=launch-1" })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://api.example.test/v1/assessment-study-entry")
    expect(init.method).toBe("POST")
    // No Authorization header — this is the unauthenticated front door.
    expect(init.headers).not.toHaveProperty("Authorization")
    expect(JSON.parse(init.body as string)).toEqual({
      participant_id: "p-1",
      assignment_id: "a-1",
      project_id: "j-1",
    })
  })

  it("sends host context separately from public tryout keys", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ start_url: "/assessment/start?token=org-launch" })))
    vi.stubGlobal("fetch", fetchMock)
    await client().studyEntry({ participantId: "p", assignmentId: "a", projectId: "j", orgSlug: "cc" })
    await client().openEntry({ visitorId: "visitor", orgSlug: "cc" })
    await client().openEntry({ visitorId: "other", key: "customer-faq" })
    expect(fetchMock.mock.calls[1][1].headers["x-aiw-org-slug"]).toBe("cc")
    expect(fetchMock.mock.calls[2][1].headers["x-aiw-org-slug"]).toBeUndefined()
    expect(fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body))).toEqual([
      { participant_id: "p", assignment_id: "a", project_id: "j", org_slug: "cc" },
      { visitor_id: "visitor", key: null },
      { visitor_id: "other", key: "customer-faq" },
    ])
  })

  it("forwards only an explicitly supplied client IP for rate limiting", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ start_url: "/assessment/start?token=launch-1" }, { status: 200 }),
    )
    vi.stubGlobal("fetch", fetchMock)

    await client().studyEntry(
      { participantId: "p-1", assignmentId: "a-1", projectId: "j-1" },
      "198.51.100.7",
    )

    const [, init] = fetchMock.mock.calls[0]
    expect(init.headers).toMatchObject({ "X-Forwarded-For": "198.51.100.7" })
  })

  it("surfaces the backend status as a typed AiwApiError (503 not configured)", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "study entry is not configured" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      }),
    )
    vi.stubGlobal("fetch", fetchMock)

    await expect(
      client().studyEntry({ participantId: "p-1", assignmentId: "a-1", projectId: "j-1" }),
    ).rejects.toMatchObject({ status: 503 } satisfies Partial<AiwApiError>)
  })
})
