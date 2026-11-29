import { afterEach, beforeEach, expect, it, vi } from "vitest"

const { context, client, requestHeaders, notFound } = vi.hoisted(() => ({
  context: vi.fn(),
  client: { getOrgPortalStaff: vi.fn(), getOrgPortalDashboard: vi.fn(), inspectStaffSetup: vi.fn(), inspectEmployeeLink: vi.fn() },
  requestHeaders: vi.fn(),
  notFound: vi.fn(() => { throw new Error("NEXT_NOT_FOUND") }),
}))
vi.mock("@/lib/aiw/staff-api", () => ({ requireStaffApiContext: context }))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => client }))
vi.mock("next/headers", () => ({ headers: requestHeaders }))
vi.mock("next/navigation", () => ({ notFound }))
vi.mock("@/lib/staff-session", () => ({ readStoredStaffToken: async () => "stored" }))

import { loadEmployeeLinkContext, loadOrgPortalDashboard, loadOrgPortalSession, loadOrgPortalStaff, loadStaffSetupContext } from "@/lib/aiw/org-portal-loaders"

beforeEach(() => { vi.clearAllMocks(); requestHeaders.mockResolvedValue(new Headers({ host: "acme.test" })) })
afterEach(() => vi.unstubAllGlobals())
it("forwards the client IP from the setup loader to the API", async () => {
  const { AiwApiClient } = await vi.importActual<typeof import("@/lib/aiw/client")>("@/lib/aiw/client")
  const api = new AiwApiClient({ baseUrl: "https://api.test", bootstrapToken: "", organizationId: "", adminUserId: "", candidateUserId: "" })
  client.inspectStaffSetup.mockImplementation(api.inspectStaffSetup.bind(api))
  requestHeaders.mockResolvedValue(new Headers({ host: "acme.test", "x-forwarded-for": "forged, 198.51.100.7" }))
  const fetcher = vi.fn().mockResolvedValue(Response.json({ email: "admin@acme.test" }))
  vi.stubGlobal("fetch", fetcher)
  await loadStaffSetupContext("setup-token")
  expect(new Headers(fetcher.mock.calls[0][1].headers).get("x-forwarded-for")).toBe("198.51.100.7")
})
it("keeps hidden-feature failures ahead of speculative data errors", async () => {
  context.mockResolvedValue({ client, token: "stored", session: { org_slug: "acme", portal_features: [] } })
  client.getOrgPortalStaff.mockRejectedValue(new Error("data failure"))
  client.getOrgPortalDashboard.mockRejectedValue(new Error("data failure"))
  for (const load of [loadOrgPortalDashboard, loadOrgPortalStaff, () => loadOrgPortalSession("team")]) {
    await expect(load()).rejects.toThrow("NEXT_NOT_FOUND")
  }
  expect(client.getOrgPortalStaff).toHaveBeenCalledOnce()
  expect(client.getOrgPortalDashboard).toHaveBeenCalledOnce()
})
it("uses the token and host assertion for visible features", async () => {
  context.mockResolvedValue({ client, token: "stored", session: { org_slug: "acme", portal_features: ["team"] } })
  client.getOrgPortalStaff.mockResolvedValue({ items: [] })
  await expect(loadOrgPortalStaff()).resolves.toEqual({ items: [] })
  expect(client.getOrgPortalStaff).toHaveBeenCalledWith("stored", "acme")
})
it("inspects employee links without staff auth using the request host", async () => {
  client.inspectEmployeeLink.mockResolvedValue({ organization: { slug: "acme" }, expires_at: "2026-10-14T12:00:00Z" })
  await expect(loadEmployeeLinkContext("stable-token")).resolves.toMatchObject({ organization: { slug: "acme" } })
  expect(client.inspectEmployeeLink).toHaveBeenCalledWith("stable-token", "acme", undefined)
  expect(context).not.toHaveBeenCalled()
  requestHeaders.mockResolvedValue(new Headers({ host: "localhost" }))
  await expect(loadEmployeeLinkContext("stable-token")).rejects.toThrow("NEXT_NOT_FOUND")
  expect(client.inspectEmployeeLink).toHaveBeenCalledTimes(1)
})
it("forwards the client IP from employee-link inspection for rate limiting", async () => {
  const { AiwApiClient } = await vi.importActual<typeof import("@/lib/aiw/client")>("@/lib/aiw/client")
  const api = new AiwApiClient({ baseUrl: "https://api.test", bootstrapToken: "", organizationId: "", adminUserId: "", candidateUserId: "" })
  client.inspectEmployeeLink.mockImplementation(api.inspectEmployeeLink.bind(api))
  requestHeaders.mockResolvedValue(new Headers({ host: "acme.test", "x-forwarded-for": "forged, 198.51.100.7" }))
  const fetcher = vi.fn().mockResolvedValue(Response.json({ organization: { slug: "acme" } }))
  vi.stubGlobal("fetch", fetcher)
  await loadEmployeeLinkContext("employee-token")
  expect(new Headers(fetcher.mock.calls[0][1].headers).get("x-forwarded-for")).toBe("198.51.100.7")
})
