import { describe, expect, it } from "vitest"

import { GET } from "@/app/health/route"

describe("app health route handler", () => {
  it("returns a stable successful JSON response", async () => {
    const response = GET()

    expect(response.status).toBe(200)
    expect(response.headers.get("content-type")).toContain("application/json")
    expect(await response.json()).toEqual({ status: "ok" })
  })
})
