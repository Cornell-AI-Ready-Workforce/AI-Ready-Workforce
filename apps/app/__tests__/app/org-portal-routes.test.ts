import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"
import { GET as dashboard } from "@/app/api/org-portal/dashboard/route"
import { GET, POST } from "@/app/api/org-portal/staff/route"
import { POST as operatorAddStaff } from "@/app/api/operator/organizations/[id]/staff/route"
import { POST as disableStaff } from "@/app/api/org-portal/staff/[membershipId]/disable/route"
import { POST as operatorDisableStaff } from "@/app/api/operator/organizations/[id]/staff/[membershipId]/disable/route"

beforeEach(() => vi.stubEnv("AIW_API_BASE_URL", "https://api.test"))
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
it.each(["cannot_disable_self", "last_org_admin"])("preserves disable conflict code %s on both portals", async (errorCode) => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(() => Promise.resolve(Response.json({ error_code: errorCode, detail: "secret upstream detail" }, { status: 409 }))))
  const responses = [
    await disableStaff(new Request("https://acme.test/api/org-portal/staff/member-a/disable", { method: "POST", headers: { host: "acme.test", origin: "https://acme.test", cookie: "aiw-staff-session=stored" } }), { params: Promise.resolve({ membershipId: "member-a" }) }),
    await operatorDisableStaff(new Request("https://localhost/api/operator/organizations/org-a/staff/member-a/disable", { method: "POST", headers: { host: "localhost", origin: "https://localhost", authorization: "Bearer operator" } }), { params: Promise.resolve({ id: "org-a", membershipId: "member-a" }) }),
  ]
  for (const response of responses) {
    expect(response.status).toBe(409)
    const payload = await response.json()
    expect(payload.code).toBe(errorCode)
    expect(payload.detail).not.toContain("secret")
  }
})
it.each(["staff_exists", "user_inactive", "email_domain_mismatch"])("allowlists staff-add conflict code %s on both portals", async (errorCode) => {
  const payload = { email: "member@acme.test", role: "org_staff" }
  const body = JSON.stringify(payload)
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ error_code: errorCode, detail: "secret upstream detail" }, { status: 409 })))
  vi.stubGlobal("fetch", fetcher)
  const responses = [
    await POST(new NextRequest("https://acme.test/api/org-portal/staff", { method: "POST", headers: { host: "acme.test", origin: "https://acme.test", cookie: "aiw-staff-session-backup=forged; unrelated=value; aiw-staff-session=stored; trailing=value" }, body })),
    await operatorAddStaff(new Request("https://localhost/api/operator/organizations/org-a/staff", { method: "POST", headers: { host: "localhost", origin: "https://localhost", authorization: "Bearer operator" }, body }), { params: Promise.resolve({ id: "org-a" }) }),
  ]
  for (const response of responses) {
    expect(response.status).toBe(409)
    const payload = await response.json()
    expect(payload.code).toBe(["staff_exists", "user_inactive"].includes(errorCode) ? errorCode : "conflict")
    expect(payload.detail).not.toContain("secret")
  }
  expect(fetcher.mock.calls.map(([, options]) => JSON.parse(options.body))).toEqual([payload, payload])
  expect(fetcher.mock.calls.map(([, options]) => new Headers(options.headers).get("authorization"))).toEqual(["Bearer stored", "Bearer operator"])
})
it("uses the cookie principal and host assertion and retains feature 404", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ detail: "Not Found" }, { status: 404 })); vi.stubGlobal("fetch", fetcher)
  const response = await GET(new Request("https://acme.test/api/org-portal/staff", { headers: { host: "acme.test", cookie: "aiw-staff-session=stored", authorization: "Bearer forged", "x-aiw-org-slug": "forged" } }))
  expect(response.status).toBe(404)
  const headers = new Headers(fetcher.mock.calls[0][1].headers)
  expect(headers.get("authorization")).toBe("Bearer stored")
  expect(headers.get("x-aiw-org-slug")).toBe("acme")
})
it("does not forward unauthenticated reads or cross-origin writes", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher)
  expect((await GET(new Request("https://acme.test/api/org-portal/staff", { headers: { host: "acme.test" } }))).status).toBe(401)
  expect((await POST(new Request("https://acme.test/api/org-portal/staff", { method: "POST", headers: { host: "acme.test", origin: "https://other.test", cookie: "aiw-staff-session=stored" }, body: "{}" }))).status).toBe(403)
  expect(fetcher).not.toHaveBeenCalled()
})

it("bounds dashboard filters and passes feature suppression errors without data", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ detail: "Not Found", hidden_mean: 4.5 }, { status: 404 }))
  vi.stubGlobal("fetch", fetcher)
  const request = (query: string) => new Request(`https://acme.test/api/org-portal/dashboard?${query}`, { headers: { host: "acme.test", cookie: "aiw-staff-session=stored" } })
  expect((await dashboard(request("range=8"))).status).toBe(422)
  expect((await dashboard(request("range=7&range=30"))).status).toBe(422)
  expect(fetcher).not.toHaveBeenCalled()
  const result = await dashboard(request("range=7&group=all"))
  expect(result.status).toBe(404)
  expect(await result.text()).not.toContain("hidden_mean")
  expect(fetcher.mock.calls[0][0]).toBe("https://api.test/v1/org-portal/dashboard?range=7&group=all")
})

it("preserves scenario groups and leaves the default scenario selection to the API", async () => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ group: "all" })))
  vi.stubGlobal("fetch", fetcher)
  const request = (query: string) => new Request(`https://acme.test/api/org-portal/dashboard?${query}`, { headers: { host: "acme.test", cookie: "aiw-staff-session=stored" } })
  const scenario = "00000000-0000-0000-0000-000000000001"
  expect((await dashboard(request(`group=scn:${scenario}`))).status).toBe(200)
  expect(new URL(fetcher.mock.calls[0][0]).searchParams.get("group")).toBe(`scn:${scenario}`)
  await dashboard(request("range=7"))
  expect(new URL(fetcher.mock.calls[1][0]).searchParams.has("group")).toBe(false)
  expect((await dashboard(request(`group=${scenario}`))).status).toBe(422)
  expect(fetcher).toHaveBeenCalledTimes(2)
})
