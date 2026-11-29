import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { POST as signIn } from "@/app/api/staff-auth/sign-in/route"
import { POST as inspect } from "@/app/api/staff-auth/setup/inspect/route"
import { POST as complete } from "@/app/api/staff-auth/setup/complete/route"
import { GET as session, DELETE as signOut } from "@/app/api/staff-auth/session/route"

const staff = { user_id: "u", email: "a@acme.test", display_name: "A", organization_id: "org-a", org_slug: "acme", organization_name: "Acme", role: "org_admin", session_mode: "password", portal_features: ["dashboard", "team"], permissions: ["team:manage"] }
function request(path: string, method = "POST", origin = "https://acme.test") {
  return new Request(`https://acme.test/api/staff-auth/${path}`, { method, headers: { host: "acme.test", origin, "x-aiw-org-slug": "forged", cookie: "aiw-staff-session=stored", "content-type": "application/json" }, ...(method === "POST" ? { body: JSON.stringify({ email: "a@acme.test", password: "a long password here" }) } : {}) })
}

describe("staff auth BFF", () => {
  beforeEach(() => { vi.stubEnv("AIW_API_BASE_URL", "https://api.test"); vi.stubEnv("NODE_ENV", "production") })
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
  it.each([signIn, complete])("sets host-only expiring cookies and returns only session", async (handler) => {
    const fetcher = vi.fn().mockResolvedValue(Response.json({ access_token: "secret-jwt", expires_at: new Date(Date.now() + 600_000).toISOString(), token_type: "bearer", kid: "v1", session: staff }))
    vi.stubGlobal("fetch", fetcher)
    const response = await handler(request("sign-in"))
    expect(response.status).toBe(200)
    expect(await response.json()).toEqual(staff)
    expect(response.headers.get("cache-control")).toContain("no-store")
    const cookie = response.headers.get("set-cookie")!
    expect(cookie).toContain("HttpOnly")
    expect(cookie).toContain("Secure")
    expect(cookie).toContain("SameSite=lax")
    expect(cookie).not.toContain("Domain=")
    expect(cookie).not.toContain("Max-Age=3600")
    expect(new Headers(fetcher.mock.calls[0][1].headers).get("x-aiw-org-slug")).toBe("acme")
    expect(fetcher.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal)
  })
  it.each([signIn, inspect, complete, signOut])("rejects a sibling origin before upstream", async (handler) => {
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher)
    expect((await handler(request("sign-in", "POST", "https://sibling.test"))).status).toBe(403)
    expect(fetcher).not.toHaveBeenCalled()
  })
  it("revalidates session and clears both cookies on sign-out", async () => {
    const fetcher = vi.fn().mockResolvedValue(Response.json(staff)); vi.stubGlobal("fetch", fetcher)
    expect((await session(request("session", "GET"))).status).toBe(200)
    expect(new Headers(fetcher.mock.calls[0][1].headers).get("authorization")).toBe("Bearer stored")
    const response = await signOut(request("session", "DELETE"))
    expect(response.status).toBe(204)
    expect(response.headers.get("set-cookie")).toContain("aiw-staff-session=;")
    expect(response.headers.get("set-cookie")).toContain("aiw-staff-org-slug=;")
  })
  it("sanitizes upstream errors and preserves retry-after", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail: "password=secret token=secret" }, { status: 429, headers: { "Retry-After": "900" } })))
    const response = await signIn(request("sign-in"))
    expect(response.status).toBe(429)
    expect(response.headers.get("retry-after")).toBe("900")
    expect(await response.text()).not.toContain("secret")
  })
  it.each(["email_domain_mismatch", "untrusted_code"])("allowlists the 422 error code %s", async (errorCode) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: errorCode, detail: "password=secret" }, { status: 422 })))
    const response = await signIn(request("sign-in"))
    expect(response.status).toBe(422)
    const payload = await response.json()
    expect(payload.code).toBe(errorCode === "email_domain_mismatch" ? "email_domain_mismatch" : "validation_error")
    expect(payload.detail).not.toContain("secret")
  })
  it.each([
    ["sign-in", "suspended", signIn], ["setup inspect", "suspended", inspect], ["setup complete", "suspended", complete],
    ["sign-in", "archived", signIn], ["setup inspect", "archived", inspect], ["setup complete", "archived", complete],
  ] as const)("keeps the %s refusal for a %s organization", async (_name, status, handler) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(
      { error_code: `organization_${status}`, detail: "password=secret" }, { status: 403 },
    )))
    const response = await handler(request("sign-in"))
    expect(response.status).toBe(403)
    expect(response.headers.get("set-cookie")).toBeNull()
    expect(await response.json()).toMatchObject({
      code: `organization_${status}`,
      detail: status === "suspended" ? "Organization is suspended" : "Organization is archived",
    })
  })
  it("keeps the organization codes on a 409 refusal too", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: "organization_archived", detail: "x" }, { status: 409 })))
    expect(await (await signIn(request("sign-in"))).json()).toMatchObject({ code: "organization_archived", detail: "Organization is archived" })
  })
  it("keeps other 403 refusals generic", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: "untrusted_code", detail: "secret" }, { status: 403 })))
    expect(await (await signIn(request("sign-in"))).json()).toMatchObject({ code: "forbidden", detail: "Request not allowed" })
  })
  it("refuses unknown hosts and mismatched session organizations", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ access_token: "secret", expires_at: new Date(Date.now()+60000).toISOString(), session: { ...staff, org_slug: "other" } })))
    expect((await signIn(request("sign-in"))).status).toBe(502)
    expect((await signIn(new Request("https://unrelated.invalid/api/staff-auth/sign-in", { method: "POST", headers: { host: "unrelated.invalid", origin: "https://unrelated.invalid" }, body: "{}" }))).status).toBe(404)
  })
})
