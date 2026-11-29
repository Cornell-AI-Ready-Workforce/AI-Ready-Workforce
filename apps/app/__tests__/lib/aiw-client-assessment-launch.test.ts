import { afterEach, describe, expect, it, vi } from "vitest"

import { AiwApiClient } from "@/lib/aiw/client"

describe("AiwApiClient assessment launch", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("forwards only an explicitly supplied candidate IP on assessment launch", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({
        access_token: "candidate-jwt",
        expires_at: "2099-07-30T12:00:00.000Z",
      }),
    )
    vi.stubGlobal("fetch", fetchMock)
    const client = new AiwApiClient({
      baseUrl: "http://api.example.test",
      bootstrapToken: "bootstrap",
      organizationId: "org-acme",
      adminUserId: "admin-1",
      candidateUserId: "candidate-1",
    })

    await client.launchAssessment("launch-token", "198.51.100.52")

    expect(fetchMock).toHaveBeenCalledWith(
      "http://api.example.test/v1/assessment-launch",
      expect.objectContaining({
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Forwarded-For": "198.51.100.52",
        },
      }),
    )
  })
})
