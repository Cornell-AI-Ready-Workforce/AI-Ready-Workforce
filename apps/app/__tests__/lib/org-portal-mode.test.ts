import { beforeEach, describe, expect, it, vi } from "vitest"

const m = vi.hoisted(() => ({ host: "acme.localhost:3000", getOrgPublic: vi.fn() }))
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: m.host }) }))
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => ({ getOrgPublic: m.getOrgPublic }) }))

import { AiwApiError } from "@/lib/aiw/types"
import { usesOrgPortal } from "@/lib/org-portal-mode"

beforeEach(() => {
  vi.clearAllMocks()
  m.host = "acme.localhost:3000"
})

describe("usesOrgPortal", () => {
  it("is true only for a password-auth organization host", async () => {
    m.getOrgPublic.mockResolvedValue({ staff_auth_mode: "password" })
    await expect(usesOrgPortal()).resolves.toBe(true)
    expect(m.getOrgPublic).toHaveBeenCalledWith("acme")

    m.getOrgPublic.mockResolvedValue({ staff_auth_mode: "sso" })
    await expect(usesOrgPortal()).resolves.toBe(false)
  })

  it("keeps the platform host on the legacy console without asking the API", async () => {
    m.host = "localhost:3000"
    await expect(usesOrgPortal()).resolves.toBe(false)
    expect(m.getOrgPublic).not.toHaveBeenCalled()
  })

  it("404s an unknown organization and surfaces an outage", async () => {
    m.getOrgPublic.mockRejectedValue(new AiwApiError("missing", { status: 404, errorCode: "not_found", errorDetail: "missing" }))
    await expect(usesOrgPortal()).rejects.toThrow("NEXT_NOT_FOUND")

    m.getOrgPublic.mockRejectedValue(new AiwApiError("down", { status: 503, errorCode: "unavailable", errorDetail: "down" }))
    await expect(usesOrgPortal()).rejects.toMatchObject({ status: 503 })
  })
})
