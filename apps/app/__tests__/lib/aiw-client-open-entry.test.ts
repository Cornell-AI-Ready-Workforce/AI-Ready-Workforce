import { afterEach, describe, expect, it, vi } from "vitest"

import { AiwApiClient } from "@/lib/aiw/client"

describe("AiwApiClient open entry", () => {
  afterEach(() => vi.unstubAllGlobals())

  it.each([201])("posts the visitor id without authentication and accepts %s", async (status) => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ start_url: "/assessment/start?token=launch-1" }, { status }),
    )
    vi.stubGlobal("fetch", fetchMock)
    const client = new AiwApiClient({
      baseUrl: "http://api.example.test",
      bootstrapToken: "bootstrap",
      organizationId: "org-acme",
      adminUserId: "admin-1",
      candidateUserId: "candidate-1",
    })
    const visitorId = "7f3b9921-179a-4b38-ab38-8bba067d7e4f"

    const result = await client.openEntry({ visitorId }, "198.51.100.7")

    expect(result).toEqual({ start_url: "/assessment/start?token=launch-1" })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("http://api.example.test/v1/assessment-open-entry")
    expect(init.method).toBe("POST")
    expect(init.headers).not.toHaveProperty("Authorization")
    expect(init.headers).toMatchObject({ "X-Forwarded-For": "198.51.100.7" })
    expect(JSON.parse(init.body)).toEqual({ visitor_id: visitorId })
    expect(init.cache).toBe("no-store")
  })
})
