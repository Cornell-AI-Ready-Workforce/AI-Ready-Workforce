import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { POST } from "@/app/api/operator/organizations/route"
import { GET as readStaff } from "@/app/api/operator/organizations/[id]/portal-view/staff/route"
import { POST as enter, DELETE as exit } from "@/app/api/operator/organizations/[id]/portal-view/route"
import { PATCH as updateOrganization } from "@/app/api/operator/organizations/[id]/route"
import { GET as readEntry, PUT as replaceEntry } from "@/app/api/operator/organizations/[id]/entry/route"

beforeEach(() => vi.stubEnv("AIW_API_BASE_URL", "https://api.test"))
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
const context = { params: Promise.resolve({ id: "org-a" }) }
function request(method = "POST", host = "localhost") {
  return new Request(`https://${host}/api/operator/organizations`, { method, headers: { host, origin: `https://${host}`, authorization: "Bearer operator", "x-aiw-org-slug": "forged" }, ...(method === "POST" ? { body: "{}" } : {}) })
}
it("forwards explicit operator management paths without tenant assertions or cookies", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ organization_id: "org-a" }, { status: 201 })); vi.stubGlobal("fetch", fetcher)
  const response = await POST(request())
  expect(response.status).toBe(201)
  expect(response.headers.has("set-cookie")).toBe(false)
  expect(fetcher.mock.calls[0][0]).toBe("https://api.test/v1/operator/organizations")
  expect(new Headers(fetcher.mock.calls[0][1].headers).has("x-aiw-org-slug")).toBe(false)
})
it("keeps entered reads and exit on the platform host", async () => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ items: [] }))); vi.stubGlobal("fetch", fetcher)
  expect((await enter(request(), context)).status).toBe(200)
  expect((await readStaff(request("GET"), context)).status).toBe(200)
  expect(fetcher.mock.calls[1][0]).toBe("https://api.test/v1/operator/organizations/org-a/portal-view/staff")
  fetcher.mockResolvedValue(new Response(null, { status: 204 }))
  expect((await exit(request("DELETE"), context)).status).toBe(204)
  expect((await enter(request("POST", "acme.test"), context)).status).toBe(404)
})
function write(method: "PATCH" | "PUT", body: unknown, headers: Record<string, string> = {}) {
  return new Request("https://localhost/api/operator/organizations/org-a", {
    method, body: JSON.stringify(body),
    headers: { host: "localhost", origin: "https://localhost", authorization: "Bearer operator", ...headers },
  })
}
it("forwards the organization edit and the entry read and replace to fixed operator paths", async () => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ ok: true }))); vi.stubGlobal("fetch", fetcher)
  expect((await updateOrganization(write("PATCH", { name: "Acme Health" }), context)).status).toBe(200)
  expect((await readEntry(request("GET"), context)).status).toBe(200)
  const entry = { study_entry_run_id: null, open_entry_run_id: null, study_completion_redirect_url: null, study_completion_code: "C" }
  expect((await replaceEntry(write("PUT", entry), context)).status).toBe(200)
  expect(fetcher.mock.calls.map(([url, init]) => [url, init.method, init.body])).toEqual([
    ["https://api.test/v1/operator/organizations/org-a", "PATCH", JSON.stringify({ name: "Acme Health" })],
    ["https://api.test/v1/operator/organizations/org-a/entry", "GET", undefined],
    ["https://api.test/v1/operator/organizations/org-a/entry", "PUT", JSON.stringify(entry)],
  ])
  expect(new Headers(fetcher.mock.calls[0][1].headers).get("authorization")).toBe("Bearer operator")
})
it("refuses organization edits from another origin, an org host, or without an operator bearer", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher)
  expect((await updateOrganization(write("PATCH", {}, { origin: "https://evil.test" }), context)).status).toBe(403)
  expect((await replaceEntry(write("PUT", {}, { host: "acme.test", origin: "https://acme.test" }), context)).status).toBe(404)
  expect((await updateOrganization(write("PATCH", {}, { authorization: "" }), context)).status).toBe(401)
  expect(fetcher).not.toHaveBeenCalled()
})
